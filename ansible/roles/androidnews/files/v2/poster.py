#!/usr/bin/env python3
"""AndroidNews poster v2 for lemdro.id (!android).

What changed from v1:
  * Polls every 10-15 min (cron) and posts throughout the day instead of
    burning a calendar-day cap right after midnight PT.
  * Clusters the same story across feeds (layered matching), scores impact by
    independent-outlet coverage (owners de-duplicated), official sources and
    keywords, minus penalties for deals, listicles, opinion, rumors, etc.
  * Big stories (3+ independent outlets) post on the next poll, 24/7.
    Ordinary stories with 2+ independent outlets post on this poll too.
    A single-outlet ordinary story waits `ordinary_min_dwell_minutes`,
    then queues and drains at most one per `min_gap_minutes`, best-first,
    outside quiet hours. A story that qualifies for the rolling-cap
    bypass also skips that gap.
  * Rolling 24h cap (not reset at midnight). The last reserved slots are
    high-priority only (score >= high_priority_min_score, or a privacy flag).
    Big stories, ordinary stories with enough independent outlets and
    that score, and privacy-flagged stories with score >=
    privacy_overflow_min_score, may overflow up to cap + big_overflow.
    The multi-outlet overflow stories also skip the min gap. Quiet hours,
    the hard cap, and one ordinary post per poll still apply.
    * 48h dedupe by normalized URL, by story cluster, and by rare headline
    stems (3+ shared, or 2+ with one distinctive stem of 5+ characters), against
    our own state and against recent !android posts (human and bot). Generic
    leftovers (important, missing, part, support) and weak action words
    (upgrade, change, use) are ignored, so 11+important does not match and
    S27+upgrade does not match. A match made only of news boilerplate (leak, reveal,
    rumor, spec, tip, price) and single digits is not a story, so leak+reveal
    does not match; those words still count when a real subject is shared.
    A model number plus a generic hardware word (18+camera) is not enough
    unless the titles share a brand family, and titles that name
    disjoint brands (Xiaomi vs iPhone/Oppo) never rare-stem match. An
    exactly-2-stem match also cannot cross named products (YouTube vs
    Motorola). A component-qualified part (Exynos Modem 2700) is not the
    flagship SoC
    of the same generation (Exynos 2700). Two titles that share a chip
    generation number and a phone model code still match when that
    qualifier agrees. Two launch/release headlines that share a distinctive
    rare stem (a product name such as Antigravity) are the same story even
    when that is the only rare stem they share. A BIG cluster, or one whose headline says rollout,
    launch, or official, is not a similarity-duplicate of an earlier preview,
    leak, teardown, first look, or rumor, nor of a post more than 24h older
    than the cluster's first item, unless the token cosine is at least 0.6.

Posts use the original headline and link only. No generated summaries.
Default is --dry-run. Real posting needs --post and $ANDROIDNEWS_PASSWORD.
Passwords and JWTs are never printed.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from functools import lru_cache
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

import yaml
from dateutil import parser as dateparser

ROOT = Path(__file__).resolve().parent
PT = ZoneInfo("America/Los_Angeles")
BERLIN = ZoneInfo("Europe/Berlin")

# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------


def local_name(tag: str) -> str:
    return tag.split("}")[-1] if tag else tag


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = dateparser.parse(value)
    except (ValueError, OverflowError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "utm_id",
    "fbclid", "gclid", "mc_cid", "mc_eid", "ref", "s", "src", "source",
}


def normalize_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    parsed = urllib.parse.urlparse(url)
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    if host.startswith("m."):
        host = host[2:]
    pairs = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in TRACKING_PARAMS
    ]
    query = urllib.parse.urlencode(sorted(pairs))
    path = parsed.path.rstrip("/") or "/"
    return f"https://{host}{path}" + (f"?{query}" if query else "")


def fmt(dt: datetime | None, tz: ZoneInfo = PT) -> str:
    if dt is None:
        return "?"
    local = dt.astimezone(tz)
    return local.strftime(f"%a %m-%d %H:%M {local.tzname()}")


def fmt2(dt: datetime | None) -> str:
    """PT (bot logic) plus Berlin (Cole)."""
    if dt is None:
        return "?"
    return f"{fmt(dt, PT)} / {dt.astimezone(BERLIN).strftime('%H:%M %Z')}"


# --------------------------------------------------------------------------
# Text: tokens, entities, events
# --------------------------------------------------------------------------

# Headline filler: verbs/adjectives every outlet uses, which should not make
# two different stories look alike.
STOPWORDS = set(
    """
    a an the and or but of to for in on at by with from as is are was were be been being it its
    this that these those you your yours we our they their them he she his her i me my
    here here's heres what whats what's how why when where who which there that's
    now new just finally officially still also even more most less very really big huge
    gets get got getting will would could can may might should must has have had having do does did
    about into over after before than then up down out off all any some every no not only
    first one two three latest next major minor update updates updated report reports reportedly
    says said say confirms confirmed official announces announced launches launched launch
    rolls rolling roll out available arrives arriving comes coming brings bring adds add adding
    lets let make makes making give gives giving takes take finally soon today week weekend
    google's samsung's u gallery video exclusive breaking via vs series lineup right quietly
    """.split()
)

TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9.+]*[a-z0-9+]|[a-z0-9]")  # hyphens split compounds
# "Android 12+" and "as far back as Android 12" name the same OS floor.
ANDROID_12_RE = re.compile(r"\bandroid\s*12\+?(?!\d)", re.I)
QUANTUM_RE = re.compile(r"quantum", re.I)


SYNONYMS: list[tuple[re.Pattern[str], str]] = []


def set_synonyms(mapping: dict[str, list[str]] | None) -> None:
    """config `synonyms`: canonical token -> phrases that mean the same story topic."""
    SYNONYMS.clear()
    for canon, phrases in (mapping or {}).items():
        for ph in phrases:
            SYNONYMS.append((re.compile(r"\b" + ph + r"\b", re.I), f" {canon} "))


def tokens(text: str) -> list[str]:
    text = html.unescape(text or "").lower().replace("\u2019", "'").replace("\u2018", "'")
    for rx, canon in SYNONYMS:
        text = rx.sub(canon, text)
    text = re.sub(r"\[[^\]]*\]|\((?:update|updated|u)[^)]*\)", " ", text)
    text = re.sub(r"'s\b", "", text)
    out = []
    for tok in TOKEN_RE.findall(text):
        tok = tok.strip(".-")
        if not tok or tok in STOPWORDS:
            continue
        # 12+ / 13+ are the same version token as 12 / 13 for matching.
        if tok.endswith("+") and tok[:-1].replace(".", "", 1).isdigit():
            tok = tok[:-1]
        out.append(stem(tok))
    return [t for t in out if t not in STOPWORDS]


def stem(tok: str) -> str:
    """Tiny, consistent suffix stripper (not pretty, just stable):
    leaks/leaked/leaking -> leak, release/released/releasing -> releas."""
    if any(ch.isdigit() for ch in tok) or len(tok) <= 3 or "-" in tok:
        return tok
    for suf in ("ies", "es", "s"):
        if tok.endswith(suf) and not tok.endswith("ss") and len(tok) - len(suf) >= 3:
            tok = tok[: -len(suf)] + ("y" if suf == "ies" else "")
            break
    if tok.endswith("ly") and len(tok) > 6:
        tok = tok[:-2]
    for suf in ("ing", "ed"):
        if tok.endswith(suf) and len(tok) - len(suf) >= 3:
            tok = tok[: -len(suf)]
            if len(tok) > 3 and tok[-1] == tok[-2] and tok[-1] not in "aeiouls":
                tok = tok[:-1]
            break
    if tok.endswith("e") and len(tok) > 3:
        tok = tok[:-1]
    return tok


# Surface forms. stem() is applied so the set matches tokens()
# ("google" -> "googl", "phone" -> "phon", "update" -> "updat").
# Company and product-line words are excluded on purpose: "Galaxy S26 Ultra"
# must not match "Galaxy S27 Ultra" on galaxy+ultra alone. Model codes
# (s26, s27) still count as rare stems.
_GENERIC_HEADLINE_SURFACES = (
    "android", "google", "samsung", "pixel", "galaxy",
    "phone", "phones", "smartphone", "smartphones",
    "app", "apps", "update", "updates",
    "news", "device", "devices", "mobile",
    "feature", "features", "user", "users",
    "version", "versions", "release", "releases", "rollout", "rollouts", "official",
    "global", "worldwide", "model", "models", "series",
    "ultra", "pro", "plus", "max", "mini", "fold", "flip",
    "lite", "fe", "xl", "note", "tab", "watch", "buds", "edge",
    "neo", "tablet", "earbuds", "flex", "duo",
    "oneplus", "xiaomi", "motorola", "moto", "huawei", "oppo", "vivo",
    "honor", "realme", "nothing", "cmf", "sony", "apple", "microsoft", "amazon",
    "meta", "nokia", "lenovo", "asus", "zte", "redmi", "poco", "razr",
    "iphone", "ipad", "qualcomm", "mediatek", "gemini",
    "oneui", "wearos", "chromeos", "hyperos", "coloros", "oxygenos",
    "harmonyos", "snapdragon", "exynos", "dimensity", "tensor",
    "ai", "os", "ui", "tv", "xr", "ios", "chrome", "chromebook",
    "play", "store",
)
GENERIC_STEMS = frozenset(stem(w) for w in _GENERIC_HEADLINE_SURFACES)

# Adjectives/nouns that survive STOPWORDS and GENERIC_STEMS but still
# shouldn't identify a story. "Pixel 11" plus "missing" / "important" /
# "part" must not merge or dedupe unrelated stories about the same phone.
_WEAK_HEADLINE_SURFACES = (
    "important", "importance",
    "missing", "missed", "miss",
    "part", "parts",
    "support", "supports", "supported",
    # Idioms (2026-12-15): "lays the groundwork", "paves the way", "long-awaited"
    # describe any story. After 1+18+beta was fixed, c199 ("Android 18 Beta 1
    # lays the groundwork for rival AI assistants ...") still matched our post
    # 49920038 ("Android 18 Beta 1 is laying the groundwork for AV2 video
    # support") on groundwork+lay plus version noise.
    "lay", "lays", "laying", "groundwork", "pave", "paves", "paving",
    "long", "awaited",
    # Action / noise verbs (2026-12-23). These describe any headline.
    # 2026-12-22/23: "Exynos 2700 ... big upgrades for the Galaxy S27"
    # matched the Exynos Modem 2700 post on 2700+s27+upgrad; "Galaxy S27
    # Ocean Mode Could Be a Big Upgrade" matched the same post on
    # s27+upgrad; "Google Home ... 20+ Changes" matched the Android 18
    # DST post on chang+hom; "Moto AI Pin uses ... the camera" matched
    # the GrapheneOS "use Motorola camera app" post on camera+use.
    "upgrade", "upgrades", "upgraded", "upgrading",
    "change", "changes", "changed", "changing",
    "use", "uses", "using", "used",
)
WEAK_STEMS = frozenset(stem(w) for w in _WEAK_HEADLINE_SURFACES)

# Hardware/spec nouns that survive STOPWORDS, GENERIC_STEMS, and WEAK_STEMS
# but still should not identify a story when paired only with a number.
# Kept out of WEAK_STEMS so same-brand camera coverage can still match on
# 18+camera, and so clustering residual cosine is unchanged.
_HARDWARE_HEADLINE_SURFACES = (
    "camera", "cameras",
    "display", "displays",
    "screen", "screens",
    "battery", "batteries",
    "charge", "charger", "chargers", "charging", "charges", "charged",
    "design", "designs",
    "price", "prices", "pricing",
)
HARDWARE_STEMS = frozenset(stem(w) for w in _HARDWARE_HEADLINE_SURFACES)

# News boilerplate. These words stay in rare_stems so a real subject can still
# match with them ("S27" + prices + leak is one price leak). A match made of
# ONLY these words, plus single digits, is not a story.
# 2026-12-18: "nubia Z90 leak reveals colors" matched the Razr Flex 27 human
# post on leak+reveal, and a Razr Flex 27 US price headline matched
# "Snapdragon 8 Elite Gen 6 prices leak" on 8+leak+pric. update/launch/report
# are already stopwords; beta is version noise. Single digits stay rare stems
# (Nano Banana 3, Android 18 Beta 1) and still count when a real subject is
# shared; they do not complete a boilerplate-only match.
_NEWS_BOILERPLATE_SURFACES = (
    "leak", "leaks", "leaked", "leaking", "leaker", "leakers",
    "reveal", "reveals", "revealed", "revealing",
    "rumor", "rumors", "rumored", "rumour", "rumours", "rumoured",
    "spec", "specs", "specification", "specifications",
    "tip", "tips", "tipped", "tipping", "tipster", "tipsters",
    "price", "prices", "priced", "pricing",
)
NEWS_BOILERPLATE_STEMS = frozenset(stem(w) for w in _NEWS_BOILERPLATE_SURFACES)

# Time and duration words. They survive STOPWORDS (except still/week/today)
# but do not identify a story. 2026-12-31: "Months later, Google still hasn't
# killed Pixel's vanishing Mobile data tile bug" matched "Pixel 11 users are
# still struggling with a scrolling bug that Google acknowledged months ago"
# on month+bug. month is 5+ characters, so the two-stem rule treated the pair
# as the same story. These stems are dropped in rare_stems, so they count
# toward neither the shared-stem total nor the 5+ character rule. still, week,
# today, weekend, and soon are already stopwords.
_TIME_HEADLINE_SURFACES = (
    "month", "months", "monthly",
    "week", "weeks", "weekly",
    "year", "years", "yearly",
    "day", "days", "daily",
    "hour", "hours", "hourly",
    "minute", "minutes",
    "later", "ago", "still",
    "yesterday", "tomorrow", "overnight", "earlier",
)
TIME_STEMS = frozenset(stem(w) for w in _TIME_HEADLINE_SURFACES)

# Release-stage words. With bare numbers and version codes (18, 9.5, qpr3) they
# say which build a headline is about, not which story: "Android 18 Beta 1
# lays the groundwork for rival AI assistants" and "Android 18 Beta 1 makes it
# clearer which apps cannot see your precise location" share only 1, 18 and
# beta (Mistake Not 2026-12-15, cluster c199 vs post 49952552). They may
# support a rare-stem match but never make one on their own.
_VERSION_NOISE_SURFACES = (
    "beta", "betas", "alpha", "alphas", "canary", "canaries", "preview", "previews", "stable",
)
VERSION_NOISE_STEMS = frozenset(stem(w) for w in _VERSION_NOISE_SURFACES)

# Canonical brand families for the rare-stem conflict guard. A headline
# that names Xiaomi is not the same story as one that names iPhone/Oppo,
# even if they share "18" and "camera". Aliases keep "iPhone" and "Apple"
# in the same family so genuine duplicates still match.
_BRAND_ALIASES = {
    "apple": "apple", "iphone": "apple", "ipad": "apple",
    "samsung": "samsung", "galaxy": "samsung",
    "google": "google", "pixel": "pixel",
    "motorola": "motorola", "moto": "motorola", "razr": "motorola",
    "xiaomi": "xiaomi", "redmi": "xiaomi", "poco": "xiaomi",
    "oneplus": "oneplus",
    "huawei": "huawei",
    "oppo": "oppo",
    "vivo": "vivo",
    "honor": "honor",
    "realme": "realme",
    "sony": "sony",
    "microsoft": "microsoft",
    "amazon": "amazon",
    "meta": "meta",
    "nokia": "nokia",
    "lenovo": "lenovo",
    "asus": "asus",
    "zte": "zte",
    "nothing phone": "nothing",
    "nothing ear": "nothing", "nothing os": "nothing", "cmf": "nothing",
    "fairphone": "fairphone",
}
_BRAND_RE = re.compile(
    r"\b(" + "|".join(re.escape(n) for n in sorted(_BRAND_ALIASES, key=len, reverse=True)) + r")\b",
    re.I,
)


def title_brand_families(title: str) -> set[str]:
    """Canonical phone/OEM brand families named in a headline."""
    text = html.unescape(title or "").replace("\u2019", "'").replace("\u2018", "'")
    return {_BRAND_ALIASES[m.group(1).lower()] for m in _BRAND_RE.finditer(text)}


def title_brand_conflict(a: str, b: str) -> bool:
    """True when both titles name brands and those families do not overlap."""
    ba, bb = title_brand_families(a), title_brand_families(b)
    return bool(ba) and bool(bb) and ba.isdisjoint(bb)


# Component qualifiers name a part, not the flagship SoC of the same
# generation. "Exynos Modem 2700" is a modem; "Exynos 2700" is the SoC.
# They share 2700 and often S27, and they are different products.
_COMPONENT_QUALIFIER_SURFACES = (
    "modem", "modems",
)
COMPONENT_QUALIFIER_STEMS = frozenset(stem(w) for w in _COMPONENT_QUALIFIER_SURFACES)


def title_component_qualifiers(title: str) -> set[str]:
    """Component-part words named in a headline (modem, ...)."""
    return {t for t in tokens(title) if t in COMPONENT_QUALIFIER_STEMS}


def _chip_generation_stems(title: str) -> set[str]:
    """Four-digit chip generation numbers (2700, 2600, 5410), not years."""
    return {
        t for t in tokens(title)
        if t.isdigit() and len(t) == 4 and not t.startswith(("19", "20"))
    }


def _model_code_stems(title: str) -> set[str]:
    """Phone model codes such as s27, not bare numbers."""
    return {t for t in tokens(title) if MODEL_CODE_RE.fullmatch(t)}


def title_component_conflict(a: str, b: str) -> bool:
    """True when one headline names a component-qualified part (modem)
    and the other names the same chip generation without that qualifier."""
    if title_component_qualifiers(a) == title_component_qualifiers(b):
        return False
    return bool(_chip_generation_stems(a) & _chip_generation_stems(b))


def shared_chip_model_stems(a: str, b: str) -> set[str]:
    """Shared chip generation + phone model, when the component qualifier agrees.

    Two Exynos 2700 SoC headlines, or two Exynos Modem 2700 headlines, that
    share 2700 and S27 are the same product story even when those are the
    only rare stems they share. A modem headline and a SoC headline are not.
    """
    if title_component_conflict(a, b):
        return set()
    gens = _chip_generation_stems(a) & _chip_generation_stems(b)
    models = _model_code_stems(a) & _model_code_stems(b)
    if gens and models:
        return gens | models
    return set()


def _number_stem(tok: str) -> bool:
    """Bare numbers and numeric specs (18, 11, 9.5, 200mp), not model codes (s26)."""
    return bool(tok) and (tok[0].isdigit() or bool(VERSION_RE.match(tok)))


def is_version_noise(tok: str) -> bool:
    """A number, version code (9.5, qpr3, dp2) or release-stage word (beta,
    alpha, canary, preview, stable). Android and One UI are already generic."""
    return _number_stem(tok) or tok in VERSION_NOISE_STEMS


# Product-line anchors. A strong entity is an anchor plus the model words /
# numbers after it, e.g. "Galaxy Z Fold 8", "Razr Flex", "One UI 9.5",
# "Android 17 QPR2", "Pixel 11 Pro". Model codes like S26, A57, Raptor27 too.
ANCHORS = {
    "pixel", "galaxy", "android", "one ui", "wear os", "chromeos", "oneplus", "redmi", "poco", "razr", "moto",
    "nothing phone", "cmf phone", "coloros", "hyperos", "oxygenos", "magic os", "harmonyos", "xperia", "zenfone",
    "rog phone", "fairphone", "iphone", "ipad", "ios", "gemini", "tensor", "snapdragon", "dimensity", "exynos",
    "googlebook", "chromebook", "xiaomi", "vivo", "oppo", "honor", "realme", "motorola", "edge", "find",
}
MODEL_WORDS = {
    "z", "fold", "flip", "tab", "watch", "buds", "ring", "note", "edge", "ultra", "pro", "plus", "max", "mini",
    "lite", "fe", "xl", "flex", "duo", "neo", "gt", "nano", "flash", "signature", "duet", "studio", "tag", "go",
    "beta", "qpr", "auto", "tv", "xr", "active", "fit", "live", "a", "s", "x", "t",
    "fold8", "flip8", "tablet", "earbuds", "drop", "elite", "gen", "series",
}
MODEL_CODE_RE = re.compile(r"\b([a-z]{1,8}\d{1,4}[a-z]{0,3})\b")
VERSION_RE = re.compile(r"^\d+(\.\d+)?[a-z]?\+?$|^qpr\d$|^dp\d$|^(19|20)\d\d$")


def _ent_key(words: list[str]) -> str:
    # "fold 8" == "fold8", "one ui 9.5" == "oneui9.5": canonical form drops spaces.
    return "".join(words)


def strong_entities(title: str) -> set[str]:
    text = html.unescape(title or "").replace("\u2019", "'").replace("\u2018", "'")
    text = re.sub(r"'s\b", "", text)
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9.+]*", text)
    low = []
    for w in words:
        w = w.lower().rstrip(".")
        # "Android 12+" is the same version entity as "Android 12".
        if w.endswith("+") and w[:-1].replace(".", "", 1).isdigit():
            w = w[:-1]
        low.append(w)
    out: set[str] = set()
    i = 0
    while i < len(low):
        anchor = None
        if i + 1 < len(low) and f"{low[i]} {low[i+1]}" in ANCHORS:
            anchor, j = [low[i], low[i + 1]], i + 2
        elif low[i] in ANCHORS:
            anchor, j = [low[i]], i + 1
        if not anchor:
            i += 1
            continue
        tail: list[str] = []
        while j < len(low) and len(tail) < 4 and (low[j] in MODEL_WORDS or VERSION_RE.match(low[j])
                                                  or MODEL_CODE_RE.fullmatch(low[j])):
            tail.append(low[j])
            j += 1
        # trim trailing generic words ("pixel a" is fine, "galaxy series" is not)
        while tail and tail[-1] in {"series", "a", "s", "x", "t", "go", "live", "drop"} and len(tail) == 1 and \
                not anchor[0] in {"pixel", "galaxy"}:
            tail.pop()
        if tail:
            for k in range(1, len(tail) + 1):
                if k == 1 and tail[0] in {"z", "beta"}:
                    continue
                out.add(_ent_key(anchor + tail[:k]))
        i = max(j, i + 1)
    for m in MODEL_CODE_RE.finditer(" ".join(low)):
        code = m.group(1)
        if not re.fullmatch(r"(19|20)\d\d|\d+(gb|tb|mp|hz|w|mah|k|x|nm|th|nd|rd|st|m|s|h|fps)|q\d|m\d+|h\d+", code) \
                and re.search(r"[a-z]{1,}\d", code):
            out.add(code)
    return out


NAMED = [
    "google messages", "google wallet", "google play", "play store", "google photos", "google maps", "google home",
    "google tv", "google fi", "google voice", "google drive", "gmail", "youtube music", "youtube", "whatsapp",
    "telegram", "signal", "chrome", "gemini", "gemini nano", "circle to search", "find hub", "find my device",
    "android auto", "android tv", "android xr", "wear os", "pixel watch", "pixel buds", "pixel tablet", "pixel tag",
    "pixel drop", "feature drop", "now brief", "galaxy ai", "smartthings", "quick share", "rcs", "app lock",
    "security bulletin", "security patch", "play integrity", "material 3",
    "material you", "magic cue", "grapheneos", "lineageos", "f-droid", "calyxos", "epic", "openai", "chatgpt",
    "qualcomm", "mediatek", "tsmc", "verizon", "t-mobile", "at&t", "fcc", "eu", "dma", "doj", "antitrust",
    "samsung", "google", "apple", "microsoft", "amazon", "meta", "motorola", "oneplus", "xiaomi", "nothing", "honor",
    "oppo", "vivo", "huawei", "sony", "lenovo", "hmd", "fairphone", "garmin", "fitbit", "xreal", "aawireless",
    "googlebook", "chromebook", "one ui", "hyperos", "coloros", "oxygenos",
]
NAMED_RE = re.compile(r"\b(" + "|".join(re.escape(n) for n in sorted(NAMED, key=len, reverse=True)) + r")\b", re.I)
COMPANY_ENTITIES = {
    "samsung", "google", "apple", "microsoft", "amazon", "meta", "motorola", "oneplus", "xiaomi", "nothing", "honor",
    "oppo", "vivo", "huawei", "sony", "lenovo", "hmd", "fairphone", "garmin", "fitbit", "qualcomm", "mediatek", "tsmc",
}
NUMBER_RE = re.compile(r"(\$\s?\d[\d,]*(?:\.\d+)?|\d[\d,]*\s?(?:mah|gb|tb|mp|hz|w|nits|%)|\b(?:19|20)\d\d\b)", re.I)


def norm_entity(text: str) -> str:
    t = re.sub(r"\s+", " ", text.lower()).strip()
    t = t.replace("oneui", "one ui").replace("wearos", "wear os").replace("magicos", "magic os")
    t = re.sub(r"qpr\s+(\d)", r"qpr\1", t)
    t = re.sub(r"[\s,]", "", t) if t.startswith("$") else t
    return t


def entities(title: str) -> tuple[set[str], set[str]]:
    """Return (strong, weak). Strong = product lines/models/versions.
    Weak = named apps/services/companies and notable numbers."""
    text = html.unescape(title or "").replace("\u2019", "'")
    strong = strong_entities(text)
    weak = {norm_entity(m.group(1)) for m in NAMED_RE.finditer(text)}
    for m in NUMBER_RE.finditer(text):
        weak.add(norm_entity(m.group(1)))
    for rx, canon in SYNONYMS:  # "app verification" and "sideloading" -> one topic entity
        if rx.search(text):
            weak.add(canon.strip())
    return strong, weak


# Named apps/companies from NAMED identify a product family the same way
# OEM brands do. Regulators and carriers recur across unrelated stories,
# so a shared "EU" or "FCC" must not make YouTube and Motorola compatible.
_NON_PRODUCT_NAMED = frozenset({
    "fcc", "eu", "dma", "doj", "antitrust",
    "verizon", "t-mobile", "at&t", "tsmc",
})


def title_product_families(title: str) -> set[str]:
    """OEM brand families plus named apps, services, and companies."""
    text = html.unescape(title or "").replace("\u2019", "'").replace("\u2018", "'")
    named = {norm_entity(m.group(1)) for m in NAMED_RE.finditer(text)}
    return title_brand_families(title) | (named - _NON_PRODUCT_NAMED)


def _product_families_compatible(fa: set[str], fb: set[str]) -> bool:
    """True when two family sets overlap, including YouTube / YouTube Music."""
    if fa & fb:
        return True
    for a in fa:
        for b in fb:
            if a.startswith(b + " ") or b.startswith(a + " "):
                return True
    return False


def title_product_conflict(a: str, b: str) -> bool:
    """True when both titles name products and those families do not overlap.

    OEM brands alone miss app stories: "YouTube Music ... cover art ...
    pinning" is not a Motorola headline, but YouTube is not an OEM brand,
    so cover+pin used to rare-stem match the Moto AI Pin post. Named
    products close that gap for 2-stem and launch-stem matches. YouTube
    and YouTube Music stay one family. A 3-stem rare-stem match is left
    alone so Circle to Search and Gemini headlines about the same Android
    18 assistant story can still re-find each other.
    """
    fa, fb = title_product_families(a), title_product_families(b)
    return bool(fa) and bool(fb) and not _product_families_compatible(fa, fb)


EVENT_CLASSES = {
    "release": r"\b(roll(s|ing)? out|rollout|releas(e|es|ed)|available|out now|arriv(es|ing)|lands?|stable|"
               r"begins?|opens?|starts?|is here|now live|goes? live|goes? global|debuts?|launch(es|ed)?)\b",
    "announce": r"\b(announc(es|ed|ing)?|unveil(s|ed)?|introduc(es|ed)|official(ly)?|reveal(s|ed)?)\b",
    "security": r"\b(security|vulnerab|exploit|zero-day|patch|malware|bulletin|cve-)\w*",
    "price": r"\b(price|pricing|costs?|\$\d)",
    "kill": r"\b(discontinu\w*|shut(s|ting)? down|kill(s|ing|ed)?|end of support|sunset\w*|removes?|dropp(ing|ed)|delet\w*)\b",
    "leak": r"\b(leak\w*|renders?|prototype|fcc|certification|live images|hands-on images|spotted)\b",
    "legal": r"\b(antitrust|lawsuit|court|judge|ruling|fine[sd]?|regulat\w*|ban(s|ned)?)\b",
}
EVENT_RES = {k: re.compile(v, re.I) for k, v in EVENT_CLASSES.items()}


def events(title: str) -> set[str]:
    return {k for k, rx in EVENT_RES.items() if rx.search(title or "")}


HREF_RE = re.compile(r"""href\s*=\s*["']([^"']+)["']""", re.I)
IMG_SRC_RE = re.compile(
    r"""<img\b[^>]*?\bsrc\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""",
    re.I | re.S,
)
MRSS_NS = (
    "{http://search.yahoo.com/mrss/}",
    "{https://search.yahoo.com/mrss/}",
)


def absolute_http_url(url: str) -> str:
    """Return url if it is an absolute http(s) URL, else ''."""
    url = html.unescape((url or "").strip())
    if not url:
        return ""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return url
    return ""


# Android Authority image host challenges the OVH server IP, so pict-rs cannot
# fetch AA images directly. Route them through the feed-proxy Worker instead.
AA_IMAGE_HOSTS = frozenset({"www.androidauthority.com", "androidauthority.com"})
AA_IMAGE_PREFIX = "/wp-content/uploads/"
AA_IMAGE_PATH_RE = re.compile(
    r"^\d{4}/\d{2}/[A-Za-z0-9._-]+\.(jpe?g|png|webp|gif|avif)$"
)
AA_IMAGE_WORKER = "https://androidnews-feed-proxy.corvettecole.workers.dev/aa-img/"


def thumbnail_fetch_url(url: str) -> str:
    """URL Lemmy/pict-rs should fetch for a thumbnail.

    Non-AA URLs are returned unchanged. AA upload URLs whose path matches the
    Worker's image route become the Worker URL (query string dropped). Other
    AA URLs return '' so no custom_thumbnail is sent and Lemmy falls back to
    its own handling, instead of a URL pict-rs cannot fetch.
    """
    if not url:
        return ""
    parsed = urllib.parse.urlparse(url)
    if (parsed.hostname or "").lower() not in AA_IMAGE_HOSTS:
        return url
    if not parsed.path.startswith(AA_IMAGE_PREFIX):
        return ""
    rel = parsed.path[len(AA_IMAGE_PREFIX):]
    if not AA_IMAGE_PATH_RE.match(rel):
        return ""
    return AA_IMAGE_WORKER + rel


def _is_mrss(tag: str) -> bool:
    return bool(tag) and tag.startswith(MRSS_NS)


def _media_width(el: ET.Element) -> int:
    try:
        return int(el.get("width") or 0)
    except (TypeError, ValueError):
        return 0


def _element_markup(el: ET.Element) -> str:
    if list(el):
        parts = [el.text or ""]
        for child in el:
            parts.append(ET.tostring(child, encoding="unicode"))
            if child.tail:
                parts.append(child.tail)
        return "".join(parts)
    return el.text or ""


def _first_img_src(blob: str) -> str:
    for text in (blob or "", html.unescape(blob or "")):
        for m in IMG_SRC_RE.finditer(text):
            src = m.group(1) or m.group(2) or m.group(3) or ""
            url = absolute_http_url(src)
            if url:
                return url
    return ""


def _best_media_url(candidates: list[tuple[int, int, str]]) -> str:
    """Largest width wins; ties keep the first candidate."""
    if not candidates:
        return ""
    return max(candidates)[2]


def extract_feed_image(node: ET.Element) -> str:
    """Article image from a feed item/entry, if the feed provides one.

    Order: media:content (image type or medium=image, largest width),
    media:thumbnail, an enclosure with an image MIME type, then the first
    absolute <img src> in content:encoded / Atom content / description.
    Relative and non-http(s) URLs are ignored.
    """
    media_contents: list[tuple[int, int, str]] = []
    thumbnails: list[tuple[int, int, str]] = []
    enclosures: list[str] = []
    encoded_html: list[str] = []
    content_html: list[str] = []
    description_html: list[str] = []
    idx = 0
    for el in node.iter():
        if el is node:
            continue
        name = local_name(el.tag)
        if name == "content" and _is_mrss(el.tag):
            medium = (el.get("medium") or "").lower()
            typ = (el.get("type") or "").lower()
            if medium == "image" or typ.startswith("image/"):
                url = absolute_http_url(el.get("url") or (el.text or "").strip())
                if url:
                    media_contents.append((_media_width(el), -idx, url))
                    idx += 1
        elif name == "thumbnail" and _is_mrss(el.tag):
            url = absolute_http_url(el.get("url") or (el.text or "").strip())
            if url:
                thumbnails.append((_media_width(el), -idx, url))
                idx += 1
        elif name == "enclosure":
            typ = (el.get("type") or "").lower()
            if typ.startswith("image/"):
                url = absolute_http_url(el.get("url") or "")
                if url:
                    enclosures.append(url)
        elif name == "link" and (el.get("rel") or "") == "enclosure":
            typ = (el.get("type") or "").lower()
            if typ.startswith("image/"):
                url = absolute_http_url(el.get("href") or "")
                if url:
                    enclosures.append(url)
        elif name == "encoded":
            encoded_html.append(_element_markup(el))
        elif name == "description":
            description_html.append(_element_markup(el))
        elif name in {"content", "summary"} and not _is_mrss(el.tag):
            content_html.append(_element_markup(el))
    picked = _best_media_url(media_contents) or _best_media_url(thumbnails)
    if picked:
        return picked
    if enclosures:
        return enclosures[0]
    for blob in encoded_html + content_html + description_html:
        url = _first_img_src(blob)
        if url:
            return url
    return ""


# --------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------


@dataclass
class Item:
    source_id: str
    source_name: str
    outlet: str
    title: str
    url: str
    published: datetime | None
    official: bool
    role: str  # "post" or "corroborate"
    priority: int
    links: list[str] = field(default_factory=list)  # outbound links found in the feed body
    norm_url: str = field(init=False)
    toks: list[str] = field(init=False)
    strong: set[str] = field(init=False)
    weak: set[str] = field(init=False)
    evs: set[str] = field(init=False)
    flags: dict[str, str] = field(default_factory=dict)  # penalty category -> matched text
    bonus: dict[str, str] = field(default_factory=dict)
    relevant: bool = True
    apple_only: bool = False  # Apple-product subject; kept for the apple route
    # Empty: may feed !android. Non-empty: only those brand routes (e.g. apple).
    routes_only: tuple[str, ...] = ()
    primary_links: set[str] = field(default_factory=set)
    image: str = ""  # article image URL from the feed, if any

    def __post_init__(self) -> None:
        self.norm_url = normalize_url(self.url)
        self.toks = tokens(self.title)
        self.strong, self.weak = entities(self.title)
        self.evs = events(self.title)


@dataclass
class Cluster:
    items: list[Item]
    cid: str = ""
    score: float = 0.0
    breakdown: list[str] = field(default_factory=list)
    outlets: list[str] = field(default_factory=list)
    official: bool = False
    big: bool = False
    rep: Item | None = None
    post_url: str = ""
    post_title: str = ""
    skip: str | None = None
    decision: str = ""
    flags: dict[str, str] = field(default_factory=dict)
    # Set only when the lead-entity pass unioned several greedy clusters:
    # the item lists of the parts, and a one-line why for poster.log.
    parts: list[list[Item]] = field(default_factory=list)
    merge_why: str = ""
    # topic_fatigue fired on this ordinary cluster in this poll (Sleeper 2026-12-10).
    fatigued: bool = False
    # Set when the postable link is a primary outlet's original that did not join
    # the cluster (see attach_primary_original): a one-line why for poster.log.
    attach_why: str = ""
    # Set when the cited primary page was skipped because only a page-template
    # title could be read (see parse_page_title): appended to a no-link drop.
    title_note: str = ""
    # Set when a major outlet's article was linked instead of the official or
    # cited primary page (pick_representative, 2026-12-15): logged under the post.
    link_why: str = ""
    # Target community. Empty means !android (the default path).
    community: str = ""
    # Brand-route decision for poster.log, set when routes_enabled is true.
    route_decision: str = ""
    route_score: float | None = None
    # Set when a BIG cluster is allowed onto !android after we already posted
    # the same story to a brand community (more important audience).
    brand_repost_why: str = ""

    @property
    def first_published(self) -> datetime:
        return min(i.published for i in self.items if i.published)

    @property
    def last_published(self) -> datetime:
        return max(i.published for i in self.items if i.published)

    @property
    def all_urls(self) -> set[str]:
        out = {i.norm_url for i in self.items}
        if self.post_url:
            out.add(normalize_url(self.post_url))
        return out


# --------------------------------------------------------------------------
# HTTP + feeds
# --------------------------------------------------------------------------


def http_get(url: str, user_agent: str, accept: str | None = None, timeout: int = 25) -> tuple[int, str, str]:
    headers = {"User-Agent": user_agent}
    if accept:
        headers["Accept"] = accept
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.geturl(), resp.read().decode("utf-8", errors="replace")


def parse_feed(raw: str) -> list[dict]:
    raw = raw.lstrip("\ufeff")
    root = ET.fromstring(raw)
    items: list[dict] = []
    tag = local_name(root.tag)
    if tag in {"rss", "RDF"}:
        nodes = [n for n in root.iter() if local_name(n.tag) == "item"]
        for node in nodes:
            d = {"title": "", "link": "", "date": "", "body": ""}
            guid = ""
            for child in list(node):
                name = local_name(child.tag)
                text = (child.text or "").strip()
                if name == "title" and not d["title"]:
                    d["title"] = text
                elif name == "link" and not d["link"]:
                    d["link"] = text or child.get("href") or ""
                elif name == "guid" and not guid:
                    guid = text
                elif name in {"pubDate", "date", "published", "updated"} and not d["date"]:
                    d["date"] = text
                elif name in {"description", "encoded", "content", "summary"}:
                    d["body"] += " " + text
            d["link"] = d["link"] or guid
            d["image"] = extract_feed_image(node)
            items.append(d)
    elif tag == "feed":
        for node in root:
            if local_name(node.tag) != "entry":
                continue
            d = {"title": "", "link": "", "date": "", "body": ""}
            alt = ""
            for child in list(node):
                name = local_name(child.tag)
                if name == "title" and not d["title"]:
                    d["title"] = "".join(child.itertext()).strip()
                elif name == "link":
                    href = child.get("href") or (child.text or "").strip()
                    rel = child.get("rel") or "alternate"
                    if href and rel == "alternate" and not alt:
                        alt = href
                    if href and not d["link"]:
                        d["link"] = href
                elif name == "published":
                    d["date"] = (child.text or "").strip()
                elif name == "updated" and not d["date"]:
                    d["date"] = (child.text or "").strip()
                elif name in {"content", "summary"}:
                    d["body"] += " " + ("".join(child.itertext()) or "")
            d["link"] = alt or d["link"]
            d["image"] = extract_feed_image(node)
            items.append(d)
    else:
        raise ValueError(f"Unrecognized feed root: {tag}")
    return items


def make_item(source: dict, title: str, url: str, published: datetime | None, body: str = "",
              image: str = "") -> Item:
    links = []
    for href in HREF_RE.findall(html.unescape(body or "")):
        if href.startswith("http"):
            links.append(href)
    return Item(
        source_id=source["id"],
        source_name=source.get("name") or source["id"],
        outlet=source.get("outlet") or source["id"],
        title=re.sub(r"\s+", " ", html.unescape(title or "")).strip(),
        url=url,
        published=published,
        official=bool(source.get("official")),
        role=source.get("role") or "post",
        priority=int(source.get("priority") or 1),
        links=links,
        image=absolute_http_url(image),
        routes_only=source_routes_only(source),
    )


def fetch_rss(source: dict, user_agent: str, cache_dir: Path | None, offline: bool) -> list[Item]:
    raw = None
    cache = cache_dir / f"{source['id']}.xml" if cache_dir else None
    if offline and cache and cache.exists():
        raw = cache.read_text(encoding="utf-8", errors="replace")
    else:
        _, _, raw = http_get(source["url"], user_agent,
                             accept="application/rss+xml, application/atom+xml, application/xml, text/xml, */*")
        if cache:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(raw, encoding="utf-8")
    out = []
    for d in parse_feed(raw):
        link = d.get("link") or ""
        if link.startswith("/"):
            link = urllib.parse.urljoin(source["url"], link)
        out.append(make_item(source, d.get("title") or "", link, parse_dt(d.get("date")),
                             d.get("body") or "", d.get("image") or ""))
    return out


PUBLISHED_RE = re.compile(r"Published\s+([A-Z][a-z]+ \d{1,2}, \d{4})", re.IGNORECASE)


def fetch_asb(source: dict, user_agent: str, now: datetime) -> list[Item]:
    items: list[Item] = []
    year, month = now.year, now.month
    for _ in range(int(source.get("months_back") or 2)):
        url = source["url_template"].format(year=year, month=month)
        title = source["title_template"].format(year=year, month=month,
                                                month_name=datetime(year, month, 1).strftime("%B"))
        try:
            status, final, body = http_get(url, user_agent, accept="text/html")
            published = None
            if status == 200:
                text = html.unescape(re.sub(r"<[^>]+>", " ", body))
                m = PUBLISHED_RE.search(text)
                if m:
                    published = parse_dt(m.group(1))
            items.append(make_item(source, title, final or url, published))
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                print(f"! {source['id']}: HTTP {exc.code} for {url}", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001
            print(f"! {source['id']}: {exc}", file=sys.stderr)
        month -= 1
        if month == 0:
            month, year = 12, year - 1
    return items


def collect_items(config: dict, now: datetime, cache_dir: Path | None = None, offline: bool = False
                  ) -> tuple[list[Item], list[dict]]:
    ua = config["user_agent"]
    items: list[Item] = []
    health: list[dict] = []
    for source in config.get("sources") or []:
        if not source.get("enabled"):
            continue
        kind = source.get("type") or "rss"
        try:
            got = fetch_asb(source, ua, now) if kind == "asb_poll" else fetch_rss(source, ua, cache_dir, offline)
            dated = [i.published for i in got if i.published]
            newest = max(dated) if dated else None
            stale_h = float(source.get("stale_hours") or config.get("feed_stale_hours") or 72)
            status = "ok" if got else "empty"
            if newest and (now - newest) > timedelta(hours=stale_h) and kind != "asb_poll":
                status = f"stale (newest {fmt(newest)})"
            health.append({"id": source["id"], "status": status, "items": len(got), "newest": newest})
            items.extend(got)
        except Exception as exc:  # noqa: BLE001
            health.append({"id": source["id"], "status": f"FAILED: {str(exc)[:120]}", "items": 0, "newest": None})
    return items, health


# --------------------------------------------------------------------------
# Classification: relevance, penalties, bonuses, primary links
# --------------------------------------------------------------------------


# Competing assistants mentioned alongside Gemini: the story is platform
# competition, not a Gemini/AI-feature announcement.
AI_FEATURE_COMPETITORS = re.compile(
    r"\b(chatgpt|chat gpt|openai|claude|anthropic|copilot|apple intelligence|"
    r"siri|alexa|grok|meta ai)\b",
    re.I,
)

# Gemini (or another AI product) as the object of a breach/theft is real
# news, not an AI-feature announcement. Bare "hack" is omitted: Android
# headlines use it for tips ("this Gemini hack lets you...").
AI_FEATURE_SECURITY_INCIDENT = re.compile(
    r"\b(?:"
    r"breach(?:ed|es)?|"
    r"hacked|hackers?|"
    r"cyber[- ]?intrusions?|cyber[- ]?attacks?|"
    r"attackers?|"
    r"stole|stolen|steal(?:s|ing)?|"
    r"compromised|"
    r"(?:data|security|source[- ]code)\s+leaks?|"
    r"leaks?\s+(?:of\s+)?(?:the\s+)?(?:source[- ]?)?code"
    r")\b",
    re.I,
)

# "leak" is a hard rumor signal except in software/security "memory/data leak".
RUMOR_LEAK_WORD = re.compile(r"\bleak(?:s|ed|er)?\b", re.I)
RUMOR_LEAK_FALSE_POSITIVE = re.compile(
    r"\b(?:memory|data|security|oil|gas)\s+leak(?:s|ed)?\b",
    re.I,
)
# Soft hedges (could soon, reportedly, is working on) still require every
# title to be rumor-framed. Bare could/may/might are not rumors. Hard leak
# terms, including "tipped", apply if any title matches, so a second outlet
# writing the same leak without that word does not drop the -2.5.
# 2026-12-18: Android Authority's "tipped" Razr Flex headline lost the penalty
# once GSMArena joined with a cleaner title, because "tipped" was only a soft
# hedge. It is the same class of word as "rumored".
HARD_RUMOR_HIT = re.compile(
    r"\b(?:leak(?:s|ed|er)?|rumou?r(?:ed|s)?|tipped|allegedly|unconfirmed|"
    r"(?:apk ?)?teardown|renders?|prototype)\b",
    re.I,
)


# "could debut", "may finally debut", "might also debut". A hedged debut is a
# rumor, not an announcement, so it must not earn the +1 "debut" keyword bonus
# (Sleeper 2026-12-09: "Galaxy S27 series could debut ..." got +1). Up to two
# plain words may sit between the hedge and "debut". Letters only, so "May 20
# debut" (the month) does not match. config.yaml scoring.penalties.rumor
# carries the same pattern; a unit test keeps the two identical.
HEDGED_DEBUT_PATTERN = (
    r"\b(?:could|may|might)(?:\s+(?!(?:will|to|be|not|have|has)\b)[a-z-]+){0,2}\s+debuts?\b"
)
HEDGED_DEBUT_RE = re.compile(HEDGED_DEBUT_PATTERN, re.I)


def _hedged_debut(title: str, match: re.Match) -> bool:
    """True when this "debut" keyword hit is the tail of a could/may/might hedge."""
    if not re.fullmatch(r"debuts?", match.group(0), re.I):
        return False
    return any(h.end() == match.end() for h in HEDGED_DEBUT_RE.finditer(title))


# A title framed as a deal does not earn the +1 "price" keyword (2026-12-14:
# "The Galaxy S26+ is at its cheapest price for months" reached 3.0 that way).
PRICE_KEYWORD_HIT = re.compile(r"^(?:price|pricing|price hike|costs? \$)$", re.I)
# 2026-12-16 (Mistake Not): a bare "deal"/"deals" is also a business deal.
# Android Central's "Samsung could partner with Google to develop its next-gen
# chips, and the deal could bring serious benefits ..." was excluded (deal, -6).
# A bare deal counts only with shopping context in the title (price, $, %,
# off, sale, coupon, discount), and never when the title talks about a
# partnership, agreement, signing or licensing. The explicit deal phrases
# (cheapest, all-time low, new low, $N off, % off, flash sale, ...) are
# unchanged.
BARE_DEAL_RE = re.compile(r"^deals?$", re.I)
DEAL_SHOPPING_CONTEXT_RE = re.compile(
    r"\bpric(?:e|es|ed|ing)\b|\$|%|\boff\b|\bsales?\b|\bcoupons?\b|\bdiscount\w*", re.I)
DEAL_BUSINESS_RE = re.compile(r"\b(?:partner\w*|agree(?:ment|ments)?|sign(?:s|ed|ing)?|licens\w*)\b", re.I)


def bare_deal_is_shopping(title: str) -> bool:
    """True when a bare "deal" in this title is a shopping deal."""
    if DEAL_BUSINESS_RE.search(title or ""):
        return False
    return bool(DEAL_SHOPPING_CONTEXT_RE.search(title or ""))

# Explainers and how-tos are not privacy news (2026-12-14: Engadget's "What's
# the difference between malware, spyware and ransomware?" got the privacy +3
# from "spyware"). Such a title does not contribute a privacy hit.
PRIVACY_EXPLAINER_START = re.compile(
    r"^\s*[\"\u201c\u2018'(]*(?:what(?:['\u2019]s| is| are) the difference|what is|what are|how to|here['\u2019]?s how)\b",
    re.I,
)

# Hardware screen privacy (Samsung Privacy Display / Privacy Mode). When any
# title in a cluster names it, the cluster gets no privacy +3 (2026-12-14:
# "Galaxy S27 Ultra's Privacy Display 2.0 Is 40% Brighter With Privacy Mode On"
# gave post 49934495 the +3 even though #83 excluded the Privacy Display title).
PRIVACY_HARDWARE_CLUSTER = re.compile(r"\bprivacy[ -](?:displays?|screens?|modes?)\b", re.I)


# 2026-12-30: GSMArena "The Elec: The iPhone 20 Pro models will use next-gen
# Samsung displays" posted to !android at 3.0 because include matches Samsung.
# A user reported it as off-topic. When the subject is an Apple product and the
# title names no Android device, OS, OEM product line, or Google service, a
# supplier mention (Samsung displays, Samsung-made, TSMC, Qualcomm modem, BOE)
# is not Android relevance.
APPLE_ONLY_PRODUCT = re.compile(
    r"\b(?:"
    r"iphones?|ipads?|ipados|"
    r"macbooks?|imacs?|macos|mac(?:\s+(?:mini|studio|pro))?s?|"
    r"apple\s+watch(?:es)?|watchos|"
    r"airpods(?:\s+(?:pro|max))?|"
    r"vision\s+pro|"
    r"ios|"
    r"apple\s+intelligence|"
    r"apple\s+accounts?|"
    r"icloud|"
    r"app\s+store|"
    r"apple\s+pay|"
    r"siri|"
    r"safari|"
    r"apple\s+tv|"
    r"homepods?|"
    r"imessage|"
    r"facetime|"
    r"apple"
    r")\b",
    re.I,
)
# Supplier / foundry mentions. Stripped before the Android-subject check so
# "Samsung displays" does not keep an iPhone story relevant.
APPLE_ONLY_SUPPLIER = re.compile(
    r"\b(?:"
    r"samsung[ -]?displays?|"
    r"samsung[ -]made|"
    r"samsung(?:'s)?(?:\s+\S+){0,5}\s+(?:displays?|panels?|oleds?|screens?|sensors?|modems?|chips?)|"
    r"tsmc|"
    r"qualcomm(?:'s)?(?:\s+\S+){0,3}\s+modems?|"
    r"boe|"
    r"lg[ -]?displays?"
    r")\b",
    re.I,
)
# Android device, OS, OEM / product line, or Google service left after the
# supplier strip. Bare Samsung / Google still count here: those are
# competitor mentions, not a panel vendor.
APPLE_ONLY_ANDROID_SUBJECT = re.compile(
    r"\b(?:"
    r"android|aosp|"
    r"pixels?|galaxy|one\s+ui|wear\s*os|"
    r"pixel\s+watch|galaxy\s+watch|"
    r"play\s+store|google\s+play|"
    r"google(?:\s+(?:messages|wallet|pay|phone|contacts|tv|pixel))?|"
    r"grapheneos|lineageos|calyxos|f-?droid|"
    r"samsung|motorola|moto|xiaomi|oneplus|oppo|vivo|realme|honor|"
    r"asus|xperia|poco|fairphone|huawei|zte|nubia|redmi|iqoo|"
    r"tecno|infinix|meizu|hmd|razr|nothing\s+phone|cmf|"
    r"gemini|gboard|youtube\s+music|quick\s+share|nearby\s+share|"
    r"find\s+hub|chromecast|fitbit|rcs|"
    r"googlebook|chrome\s*os|chromebooks?"
    r")\b",
    re.I,
)


def is_apple_only_story(title: str) -> bool:
    """True when the headline is about an Apple product and names no Android
    device, OS, OEM product line, or Google service as a subject."""
    text = html.unescape(title or "").replace("\u2019", "'").replace("\u2018", "'")
    if not APPLE_ONLY_PRODUCT.search(text):
        return False
    stripped = APPLE_ONLY_SUPPLIER.sub(" ", text)
    return not APPLE_ONLY_ANDROID_SUBJECT.search(stripped)


def source_routes_only(source: dict) -> tuple[str, ...]:
    """Brand-route ids this source may feed. Empty means !android as usual."""
    raw = source.get("routes_only") or ()
    if isinstance(raw, str):
        raw = [raw]
    return tuple(str(x).strip() for x in raw if str(x).strip())


def item_feeds_android(item: Item) -> bool:
    """False when the source is limited to brand routes such as apple."""
    return (not item.routes_only) or ("android" in item.routes_only)


def items_share_route_scope(a: Item, b: Item) -> bool:
    return tuple(sorted(a.routes_only)) == tuple(sorted(b.routes_only))


# "X is building / working on / testing Y ... and you can try it now": the thing
# exists and is available, so the soft "in the works" hedge is not a rumor
# (2026-12-14: AA "Google is building a way to run Android apps on a Mac without
# an emulator, and you can try it now" lost 4.5 points as a single-source rumor).
# Only the soft work phrases are cleared, and only when nothing else in the title
# is a rumor term: "leaks", "reportedly", "could soon" etc. still apply.
RUMOR_WORK_PHRASE = re.compile(r"\b(?:is building|is working on|is testing|preparing to)\b", re.I)
AVAILABLE_NOW = re.compile(
    r"\b(?:you can (?:try|download|install|use|test|get)\b.{0,12}\b(?:now|today)"
    r"|available (?:to (?:try|test|download) )?(?:now|today)|now available"
    r"|try it (?:now|today|yourself)|rolling out now)\b",
    re.I,
)


@lru_cache(maxsize=64)
def _compiled(patterns: tuple[str, ...]) -> list[re.Pattern[str]]:
    return [re.compile(p, re.I) for p in patterns]


def _leak_hit_is_false_positive(title: str) -> bool:
    """True when every leak/leaks/leaked in the title is a memory/data leak."""
    leaks = list(RUMOR_LEAK_WORD.finditer(title))
    if not leaks:
        return False
    fps = [m.span() for m in RUMOR_LEAK_FALSE_POSITIVE.finditer(title)]
    return all(any(s <= m.start() and m.end() <= e for s, e in fps) for m in leaks)


class Classifier:
    def __init__(self, config: dict) -> None:
        sc = config["scoring"]
        self.penalty_res = {k: [re.compile(p, re.I) for p in v["patterns"]] for k, v in sc["penalties"].items()}
        self.penalty_pts = {k: float(v["points"]) for k, v in sc["penalties"].items()}
        self.bonus_res = [re.compile(p, re.I) for p in sc["keyword_bonus"]["patterns"]]
        include = (config.get("filters") or {}).get("include_title_or_url") or []
        self.include = [re.compile(p, re.I) for p in include]
        # Second tier: relevant unless an exclude pattern also matches.
        filt = config.get("filters") or {}
        self.include2 = [re.compile(p, re.I) for p in filt.get("include_unless_excluded") or []]
        self.exclude2 = [re.compile(p, re.I) for p in filt.get("exclude_title_or_url") or []]
        oem_pc = filt.get("oem_pc") or {}
        self.oem = [re.compile(p, re.I) for p in oem_pc.get("oems") or []]
        self.pc_terms = [re.compile(p, re.I) for p in oem_pc.get("pc_terms") or []]
        self.pc_keep = [re.compile(p, re.I) for p in oem_pc.get("keep_if") or []]
        self.pc_tablet = re.compile(oem_pc["tablet"], re.I) if oem_pc.get("tablet") else None
        self.pc_model = re.compile(oem_pc["model_codes"], re.I) if oem_pc.get("model_codes") else None
        self.primary_domains = [d.lower() for d in config.get("primary_link_domains") or []]
        self.source_cfg = {s["id"]: s for s in config.get("sources") or []}

    def classify(self, item: Item) -> None:
        hay = item.title
        for cat, pats in self.penalty_res.items():
            for p in pats:
                m = p.search(hay)
                if m:
                    item.flags[cat] = m.group(0)
                    break
        if "privacy" in item.flags and PRIVACY_EXPLAINER_START.search(hay):
            del item.flags["privacy"]
        # A bare "deal" without shopping context, or about a business deal,
        # is not a deal. Another deal pattern in the same title still counts.
        if "deal" in item.flags and BARE_DEAL_RE.match(item.flags["deal"]) and not bare_deal_is_shopping(hay):
            other = None
            for p in self.penalty_res.get("deal", []):
                for m in p.finditer(hay):
                    if not BARE_DEAL_RE.match(m.group(0)):
                        other = m.group(0)
                        break
                if other:
                    break
            if other:
                item.flags["deal"] = other
            else:
                del item.flags["deal"]
        # "memory leak" / "data leak" are not product-rumor leaks.
        if "rumor" in item.flags and RUMOR_LEAK_WORD.search(item.flags["rumor"]) and _leak_hit_is_false_positive(hay):
            del item.flags["rumor"]
        if "rumor" in item.flags and RUMOR_WORK_PHRASE.fullmatch(item.flags["rumor"]) and AVAILABLE_NOW.search(hay):
            rest = RUMOR_WORK_PHRASE.sub(" ", hay)
            if not any(p.search(rest) for p in self.penalty_res.get("rumor", [])):
                del item.flags["rumor"]
        # Bare "Gemini" in a ChatGPT-vs-Gemini (or similar) headline is the
        # competitor being displaced, not an AI-feature announcement.
        # The -2 weight is unchanged; only this misfire is cleared.
        if "ai_feature" in item.flags:
            hit = item.flags["ai_feature"]
            if re.search(r"\bgemini\b", hit, re.I) and AI_FEATURE_COMPETITORS.search(hay):
                del item.flags["ai_feature"]
        # 2026-12-29: 9to5 and Android Headlines covered a Gemini Carbon /
        # Hydrogen code theft. Bare "Gemini" took the -2 and both clusters
        # sat at 0.0. A security-incident headline is not AI-feature fluff.
        if "ai_feature" in item.flags and AI_FEATURE_SECURITY_INCIDENT.search(hay):
            del item.flags["ai_feature"]
        for p in self.bonus_res:
            # First hit that is not a hedged "could debut" (that one earns no +1).
            m = next((m for m in p.finditer(hay) if not _hedged_debut(hay, m)), None)
            if m:
                if "deal" in item.flags and PRICE_KEYWORD_HIT.match(m.group(0)):
                    continue
                item.bonus[m.group(0).lower()] = p.pattern
        src = self.source_cfg.get(item.source_id, {})
        item.routes_only = source_routes_only(src) or item.routes_only
        need = src.get("require_pattern")
        if need and not re.search(need, f"{item.title} {item.url}", re.I):
            item.relevant = False
        elif item.official and not src.get("require_include", False):
            item.relevant = True
        else:
            hay2 = f"{item.title} {item.url}"
            item.relevant = any(p.search(hay2) for p in self.include) or (
                any(p.search(hay2) for p in self.include2) and not any(p.search(hay2) for p in self.exclude2))
        if item.relevant and self.is_oem_pc_story(item.title):
            item.relevant = False
        # 2026-12-30: Apple-only headlines that only name an Android supplier.
        # !android still drops them (relevant stays false). The apple route
        # reads apple_only and can keep the story when routes_enabled is true.
        item.apple_only = is_apple_only_story(item.title)
        if item.relevant and item.apple_only:
            item.relevant = False
        # Apple-only outlets (routes_only: [apple]) never feed !android, even
        # when the headline is generic or names Android. Mixed headlines from
        # those sites stay out of !android; the apple route still sees them
        # only when is_apple_only_story is true.
        if not item_feeds_android(item):
            item.relevant = False
        # Outbound links to primary/official pages (layer-1 matching).
        own = urllib.parse.urlparse(item.norm_url).netloc
        for link in item.links:
            n = normalize_url(link)
            host = urllib.parse.urlparse(n).netloc
            if host == own:
                continue
            if any(host == d or host.endswith("." + d) for d in self.primary_domains):
                path = urllib.parse.urlparse(n).path
                # Skip generic pages (home, category, tag, author).
                if path.count("/") < 2 or len(path) < 12 or re.search(r"/(tag|category|author|topics?)/", path):
                    continue
                item.primary_links.add(n)


    def is_oem_pc_story(self, title: str) -> bool:
        """True when the headline names an OEM and a PC word (laptop, notebook,
        PC, monitor, Windows) and has no Android signal (Android, phone, tablet,
        Chromebook, Wear OS, a phone model name). filters.oem_pc in config.yaml.

        The tablet signal does not count when a laptop or PC is named first:
        "Motorola's Pantone partnership is expanding to Lenovo laptops, tablets,
        and desktop PCs" is a laptop/PC story."""
        if not self.oem:
            return False
        text = html.unescape(title or "").replace("\u2019", "'")
        if not any(p.search(text) for p in self.oem):
            return False
        pc = [m for p in self.pc_terms for m in p.finditer(text)]
        if not pc:
            return False
        if any(p.search(text) for p in self.pc_keep):
            return False
        if self.pc_model and self.pc_model.search(text):
            return False
        if self.pc_tablet:
            first_pc = min(m.start() for m in pc)
            tablets = [m.start() for m in self.pc_tablet.finditer(text)]
            if any(t < first_pc for t in tablets):
                return False
        return True


def drop_boilerplate_links(items: list[Item], max_per_source: int = 2) -> None:
    """A primary link repeated in many items from one source is a sidebar or footer, not a citation."""
    per = Counter()
    for it in items:
        for l in it.primary_links:
            per[(it.source_id, l)] += 1
    for it in items:
        it.primary_links = {l for l in it.primary_links if per[(it.source_id, l)] <= max_per_source}


# --------------------------------------------------------------------------
# Similarity + clustering (layered)
# --------------------------------------------------------------------------


class Similarity:
    def __init__(self, corpus: Iterable[Item], cfg: dict) -> None:
        df = Counter()
        n = 0
        for it in corpus:
            n += 1
            for t in set(it.toks):
                df[t] += 1
        self.n = max(n, 1)
        self.df = df
        self.cfg = cfg

    def idf(self, tok: str) -> float:
        return math.log((self.n + 1) / (self.df.get(tok, 0) + 1)) + 1.0

    def tok_cos(self, a: Iterable[str], b: Iterable[str]) -> float:
        va = Counter(a)
        vb = Counter(b)
        if not va or not vb:
            return 0.0
        dot = sum(self.idf(t) ** 2 * va[t] * vb[t] for t in va if t in vb)
        na = math.sqrt(sum((self.idf(t) * c) ** 2 for t, c in va.items()))
        nb = math.sqrt(sum((self.idf(t) * c) ** 2 for t, c in vb.items()))
        return dot / (na * nb) if na and nb else 0.0

    @staticmethod
    def ent_jaccard(a: Item | dict, b: Item | dict) -> tuple[float, set[str]]:
        sa, wa = (a.strong, a.weak) if isinstance(a, Item) else (set(a["strong"]), set(a["weak"]))
        sb, wb = (b.strong, b.weak) if isinstance(b, Item) else (set(b["strong"]), set(b["weak"]))
        # Company names alone are weak evidence: weight 0.5; strong (versioned) 2; others 1.
        def w(e: str, strong: bool) -> float:
            return 2.0 if strong else (0.5 if e in COMPANY_ENTITIES else 1.0)
        # Company names are excluded: "Google" or "Samsung" alone says nothing
        # about whether two headlines are the same story (they stay in tokens).
        ua = {e: w(e, True) for e in sa} | {e: w(e, False) for e in wa if e not in sa and e not in COMPANY_ENTITIES}
        ub = {e: w(e, True) for e in sb} | {e: w(e, False) for e in wb if e not in sb and e not in COMPANY_ENTITIES}
        keys = set(ua) | set(ub)
        if not keys:
            return 0.0, set()
        inter = set(ua) & set(ub)
        num = sum(max(ua[k], ub[k]) for k in inter)
        den = sum(max(ua.get(k, 0), ub.get(k, 0)) for k in keys)
        shared_strong = inter & (sa | sb)
        j = num / den
        if not shared_strong:
            j *= 0.5  # sharing only "Gemini" or "WhatsApp" is weak evidence
        return j, shared_strong

    def score(self, a: Item | dict, b: Item | dict) -> tuple[float, str]:
        """Return (similarity 0..1+, reason). Item-Item results are memoised."""
        if isinstance(a, Item) and isinstance(b, Item):
            key = (id(a), id(b)) if id(a) < id(b) else (id(b), id(a))
            memo = self.__dict__.setdefault("_memo", {})
            if key not in memo:
                memo[key] = self._score(a, b)
            return memo[key]
        return self._score(a, b)

    def _score(self, a: Item | dict, b: Item | dict) -> tuple[float, str]:
        c = self.cfg
        # A modem-qualified chip and the flagship SoC of the same generation
        # are different products. They share 2700 / S27 / Exynos and would
        # otherwise clear the clustering and dedupe similarity thresholds.
        title_a = a.title if isinstance(a, Item) else (a.get("title") or "")
        title_b = b.title if isinstance(b, Item) else (b.get("title") or "")
        if title_component_conflict(title_a, title_b):
            return 0.0, "guard(component-conflict)"
        la = a.primary_links if isinstance(a, Item) else set(a.get("primary_links") or [])
        lb = b.primary_links if isinstance(b, Item) else set(b.get("primary_links") or [])
        ua = a.norm_url if isinstance(a, Item) else a.get("norm_url", "")
        ub = b.norm_url if isinstance(b, Item) else b.get("norm_url", "")
        # Layer 1: shared primary link, or one item IS the other's primary source.
        ta = a.toks if isinstance(a, Item) else a["toks"]
        tb = b.toks if isinstance(b, Item) else b["toks"]
        tc = self.tok_cos(ta, tb)
        if (la & lb) or (ua and ua in lb) or (ub and ub in la):
            # Articles also cite old background links; demand a little headline overlap.
            if tc >= c["link_tok_min"]:
                return 1.0, f"shared primary link (tok={tc:.2f})"
        ej, shared_strong = self.ent_jaccard(a, b)
        ea = a.evs if isinstance(a, Item) else set(a.get("evs") or [])
        eb = b.evs if isinstance(b, Item) else set(b.get("evs") or [])
        sim = c["w_entity"] * ej + c["w_tokens"] * tc
        why = f"ent={ej:.2f} tok={tc:.2f}"
        if isinstance(a, Item) and isinstance(b, Item) and (("deal" in a.flags) != ("deal" in b.flags)):
            # A deal post and a news post about the same phone are different stories.
            sim -= c["framing_mismatch_penalty"]
            why += " -framing(deal vs news)"
        if tc < c["tok_min"]:
            return min(sim, c["threshold"] - 0.01), why + " (tok below floor)"
        if tc >= c["tok_alone"] and not shared_strong:
            sim = max(sim, c["threshold"])
            why += " (headlines alone match)"
        if shared_strong:
            # Over-merge guard for launch days: a shared product/version alone
            # ("One UI 9.5") is not enough. Need overlap beyond the entity words.
            ent_words = {t for t in set(ta) | set(tb) if any(t and t in e for e in shared_strong)}
            # Weak leftovers ("miss", "important", "part") are not evidence
            # that two same-product headlines are the same story.
            ra = [t for t in ta if t not in ent_words and t not in WEAK_STEMS]
            rb = [t for t in tb if t not in ent_words and t not in WEAK_STEMS]
            rc = self.tok_cos(ra, rb)
            why += f" resid={rc:.2f}"
            if ea & eb and rc >= c["event_resid_min"]:
                sim += c["event_bonus"]
                why += f" +event({','.join(sorted(ea & eb))})"
            elif rc < c["resid_min"] and (tc < c["guard_tok_max"] or not (set(ra) & set(rb))):
                # Always guard when there is no contentful residual overlap,
                # even if product-name tokens alone inflated tok_cos.
                sim = min(sim, c["threshold"] - 0.01)
                why += " guard(same-product,different-story)"
        return sim, why


def cluster_items(items: list[Item], sim: Similarity, cfg: dict) -> list[Cluster]:
    """Greedy, time-ordered clustering. Each item joins the existing cluster
    whose best-matching member (within the time window) is most similar."""
    window = timedelta(hours=float(cfg["window_hours"]))
    link_window = timedelta(hours=float(cfg.get("link_window_hours") or cfg["window_hours"]))
    thr = float(cfg["threshold"])
    clusters: list[Cluster] = []
    for it in sorted(items, key=lambda i: i.published):
        # Exact URL duplicates (same article in two feeds of one outlet) always join.
        best, best_s, best_why = None, 0.0, ""
        for cl in clusters:
            # Apple-only sources stay in their own clusters so they cannot
            # corroborate or supply a link for !android.
            if cl.items and not items_share_route_scope(it, cl.items[0]):
                continue
            if it.norm_url in cl.all_urls:
                best, best_s, best_why = cl, 9.9, "same url"
                break
            for m in cl.items:
                gap = abs(it.published - m.published)
                if gap > window:
                    # Layer 1 (shared primary/official link) may reach further back:
                    # coverage of an official post often lands the next day.
                    if gap > link_window or not (it.primary_links & m.primary_links or it.norm_url in m.primary_links
                                                 or m.norm_url in it.primary_links):
                        continue
                    s, why = sim.score(it, m)
                    if not why.startswith("shared primary"):
                        continue
                else:
                    s, why = sim.score(it, m)
                # Pairwise clustering gate: a component-qualified part never
                # joins the flagship SoC of the same generation, even when
                # headline similarity would otherwise clear the threshold.
                if title_component_conflict(it.title, m.title):
                    continue
                # Same Google PQC-for-Android-12 story: titles and slugs can
                # share almost no headline words (2026-12-30 AA vs 9to5).
                if (s < thr and gap <= window
                        and quantum_android12_same_story(it.title, it.url, m.title, m.url)):
                    s, why = thr, "quantum android-12 story"
                if s > best_s:
                    best, best_s, best_why = cl, s, why
        if best is not None and best_s >= thr:
            best.items.append(it)
            it.flags.setdefault("_joined", f"{best_s:.2f} {best_why}")
        else:
            clusters.append(Cluster(items=[it]))
    for n, cl in enumerate(clusters):
        cl.cid = f"c{n:03d}"
    if clu_enabled(cfg):
        return merge_lead_noun_clusters(clusters, window, sim)
    return clusters


def clu_enabled(cfg: dict) -> bool:
    return bool(cfg.get("lead_merge", True))


# Lead-entity merge ------------------------------------------------------
#
# Pairwise similarity can split one story when some outlets describe a
# capability ("calls and texts") and others the competitor ("Gemini"). This
# pass re-joins greedy clusters, but only on strong evidence. It is
# deliberately conservative: a wrong merge turns unrelated stories into a
# BIG post, which is worse than a split story that misses the floor.

# A lead must be a specific app/product. Companies, product lines, OS skins,
# regulators and umbrella terms are never leads (Samsung, Apple, Google,
# Android Auto, Galaxy*, Pixel*, One UI, ...).
LEAD_PRODUCT_LINE_RE = re.compile(
    r"^(galaxy|pixel|android|wear os|one ui|coloros|hyperos|oxygenos|magic os|chromeos|chromebook|googlebook|"
    r"gemini|feature drop|material|security|eu$|dma$|doj$|antitrust$|fcc$)"
)
# Filler words that never identify a story, even though they are not in
# GENERIC_STEMS. "android" and "gemini" are deliberately NOT excluded from
# key nouns: "ChatGPT for Android" and "ChatGPT vs Gemini" share exactly those.
_NOUN_FILLER = (
    "work", "works", "working", "used", "using", "this", "that", "with", "from", "have", "make", "makes",
    "more", "most", "into", "your", "yours", "will", "just", "than", "then", "they", "them", "what",
    "about", "after", "before", "could", "would", "should", "still", "every", "other", "another",
    "report", "reports", "reportedly", "says", "said", "get", "gets", "adds", "added", "bring", "brings",
    "support", "supports", "app", "apps", "update", "updates", "feature", "features", "user", "users",
    "phone", "phones", "device", "devices", "mobile", "version", "release", "released", "news",
    "price", "prices", "deal", "deals", "black", "friday", "best", "better", "good", "great",
)
NOUN_STOP = (GENERIC_STEMS - {stem("android"), stem("gemini")}) | frozenset(stem(w) for w in _NOUN_FILLER)
MERGE_BLOCK_FLAGS = frozenset({"deal", "opinion", "listicle", "sponsored", "howto", "roundup"})
MIN_SHARED_NOUNS = 2
MIN_NOUN_LEN = 4


def lead_allowed(ent: str) -> bool:
    return bool(ent) and ent not in COMPANY_ENTITIES and not LEAD_PRODUCT_LINE_RE.match(ent)


def title_lead_entity(title: str) -> str | None:
    """The headline's specific lead product/app, or None.

    The lead is the first named non-company entity. If that entity is a
    product line / OS skin / umbrella term (Android Auto, One UI, Galaxy AI,
    Gemini, ...), there is no lead and the headline never takes part in the
    merge: a title that starts with a product line is too generic to anchor on.
    """
    text = html.unescape(title or "").replace("\u2019", "'").replace("\u2018", "'")
    for m in NAMED_RE.finditer(text):
        ent = norm_entity(m.group(1))
        if ent in COMPANY_ENTITIES:
            continue
        return ent if lead_allowed(ent) else None
    return None


def _lead_forms(lead: str) -> set[str]:
    compact = re.sub(r"[^a-z0-9]", "", lead.lower())
    forms = {lead, compact, stem(compact)}
    for tok in re.findall(r"[a-z0-9]+", lead.lower()):
        forms.add(tok)
        forms.add(stem(tok))
    return forms


def item_key_nouns(item: Item, lead: str | None) -> set[str]:
    """Stemmed nouns that can identify a story, for the merge pass.

    Never counts the lead or its compacted/stemmed form, filler and generic
    Android-news words, versions/numbers, or anything shorter than
    MIN_NOUN_LEN characters.
    """
    forms = _lead_forms(lead) if lead else set()
    out = set()
    for tok in item.toks:
        if tok in NOUN_STOP or tok in forms or len(tok) < MIN_NOUN_LEN:
            continue
        if any(ch.isdigit() for ch in tok) or VERSION_RE.match(tok):
            continue
        if lead and (tok.startswith(re.sub(r"[^a-z0-9]", "", lead)) and len(tok) <= len(lead) + 3):
            continue
        out.add(tok)
    return out


def _model_codes(item: Item) -> set[str]:
    """Model/version identities (galaxyzfold8, s25, pixel10, coloros17)."""
    return {e for e in item.strong if any(ch.isdigit() for ch in e)}


def _median_blocked(items: list[Item]) -> bool:
    """True when the cluster's median framing is deal/opinion/listicle/etc.

    Mirrors score_cluster: sort by how many blocking flags each item has and
    take the median (lower median on ties).
    """
    def n_block(i: Item) -> int:
        return sum(1 for k in i.flags if k in MERGE_BLOCK_FLAGS)
    ordered = sorted(items, key=n_block, reverse=True)
    return n_block(ordered[(len(ordered) - 1) // 2]) > 0


def _pair_merge_why(a: Item, b: Item, window: timedelta, sim: Any) -> str | None:
    if not a.published or not b.published or abs(a.published - b.published) > window:
        return None
    la, lb = title_lead_entity(a.title), title_lead_entity(b.title)
    if not la or la != lb:
        return None
    shared = item_key_nouns(a, la) & item_key_nouns(b, lb)
    if len(shared) < MIN_SHARED_NOUNS:
        return None
    ma, mb = _model_codes(a), _model_codes(b)
    if ma and mb and not (ma & mb):
        return None  # different model numbers (Fold 6 vs Fold 8)
    if title_component_conflict(a.title, b.title):
        return None  # modem-qualified chip vs flagship SoC of the same generation
    if sim is not None:
        _, why = sim.score(a, b)
        if "guard(" in why:
            return None  # same-product, different-story guard
    return f"lead={la}; shared={','.join(sorted(shared))}"


def merge_lead_noun_clusters(clusters: list[Cluster], window: timedelta, sim: Any = None) -> list[Cluster]:
    """Union greedy clusters that are the same story by lead + key nouns.

    A pair of headlines (one per cluster) must share a specific lead
    product/app and 2+ key nouns of 4+ characters, sit inside the clustering
    window, not span different model numbers, and respect the same-product
    guard. Neither cluster may have a deal/opinion/listicle/... median
    framing. Merged clusters keep `parts` so score_cluster can refuse BIG on
    merge-derived outlets alone.
    """
    if len(clusters) < 2:
        return clusters
    blocked = [_median_blocked(cl.items) for cl in clusters]
    parent = list(range(len(clusters)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    whys: dict[int, list[str]] = {}
    for i in range(len(clusters)):
        if blocked[i]:
            continue
        for j in range(i + 1, len(clusters)):
            if blocked[j]:
                continue
            if (clusters[i].items and clusters[j].items
                    and not items_share_route_scope(clusters[i].items[0], clusters[j].items[0])):
                continue
            why = None
            for ia in clusters[i].items:
                for ib in clusters[j].items:
                    why = _pair_merge_why(ia, ib, window, sim)
                    if why:
                        break
                if why:
                    break
            if not why:
                continue
            a, b = find(i), find(j)
            if a != b:
                parent[b] = a
            whys.setdefault(find(i), []).append(why)

    groups: dict[int, list[int]] = {}
    for i in range(len(clusters)):
        groups.setdefault(find(i), []).append(i)
    # whys were keyed by an intermediate root; gather per final root
    final_whys: dict[int, list[str]] = {}
    for root_key, ws in whys.items():
        final_whys.setdefault(find(root_key), []).extend(ws)
    out: list[Cluster] = []
    for root, idxs in groups.items():
        if len(idxs) == 1:
            out.append(clusters[idxs[0]])
            continue
        items = [it for i in idxs for it in clusters[i].items]
        items.sort(key=lambda it: it.published or datetime.min.replace(tzinfo=timezone.utc))
        cl = Cluster(items=items)
        cl.parts = [list(clusters[i].items) for i in idxs]
        cl.merge_why = f"merged {len(idxs)} clusters: " + " | ".join(dict.fromkeys(final_whys.get(root, [])))
        out.append(cl)
    out.sort(key=lambda cl: cl.first_published)
    for n, cl in enumerate(out):
        cl.cid = f"c{n:03d}"
    return out


# --------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------


def google_platform_hit(cl: Cluster, cfg: dict) -> str | None:
    """+1 for a primary outlet's single-outlet Google-platform story.

    Mistake Not 2026-12-14. Primary = scoring-independent config
    primary_outlets.sources (Android Authority, 9to5Google, blog.google; AP has
    no feed). Google-platform = scoring.google_platform_bonus.patterns: Android
    apps on other platforms, Play policy, new Android OS features, Gemini app
    features. The cluster must have at most one independent news outlet (two or
    more are already corroborated), the matching headline must come from a
    primary source, and it must not be a deal, sponsored, how-to, listicle,
    roundup or opinion headline, nor name an accessory. Returns the matched
    text or None."""
    gp = (cfg.get("scoring") or {}).get("google_platform_bonus") or {}
    if not gp or len(cl.outlets) > 1:
        return None
    primary = set((cfg.get("primary_outlets") or {}).get("sources") or [])
    pats = _compiled(tuple(gp.get("patterns") or ()))
    skip_title = _compiled(tuple(gp.get("exclude_title") or ()))
    skip_flags = set(gp.get("exclude_flags") or ())
    for i in sorted(cl.items, key=lambda x: x.published or datetime.max.replace(tzinfo=timezone.utc)):
        if i.source_id not in primary or not i.relevant or skip_flags & set(i.flags):
            continue
        if any(p.search(i.title) for p in skip_title):
            continue
        for p in pats:
            m = p.search(i.title)
            if m:
                return m.group(0)[:40]
    return None


def score_cluster(cl: Cluster, cfg: dict, now: datetime, *, apply_solo: bool = True) -> None:
    sc = cfg["scoring"]
    pen_pts = {k: float(v["points"]) for k, v in sc["penalties"].items()}
    # routes_only sources never corroborate !android. A cluster of only those
    # items still scores its own outlets so the apple route can use the score.
    scored = [i for i in cl.items if item_feeds_android(i)] or list(cl.items)
    outlets = sorted({i.outlet for i in scored if not i.official})
    cl.outlets = outlets
    cl.official = any(i.official for i in scored)
    parts: list[str] = []
    s = float(sc["per_outlet"]) * len(outlets)
    parts.append(f"{len(outlets)} outlet(s) x{sc['per_outlet']}")
    if cl.official:
        s += float(sc["official_bonus"])
        parts.append(f"official +{sc['official_bonus']}")
    kws = {}
    for i in scored:
        kws.update(i.bonus)
    if kws:
        kb = min(len(kws) * float(sc["keyword_bonus"]["points_each"]), float(sc["keyword_bonus"]["max"]))
        s += kb
        parts.append(f"keywords {sorted(kws)[:3]} +{kb:g}")
    gp_hit = google_platform_hit(cl, cfg)
    if gp_hit:
        gp_pts = float(sc["google_platform_bonus"]["points"])
        s += gp_pts
        parts.append(f"google_platform +{gp_pts:g} ('{gp_hit}')")
    # Deal, listicle, opinion, and the other framing flags come from the median
    # item. One outlet calling a story a deal does not make it a deal.
    def item_pen(i: Item) -> float:
        return sum(pen_pts[k] for k in i.flags if not k.startswith("_"))
    # Use the MEDIAN item's framing (lower median on ties, i.e. the kinder
    # one): one outlet calling a story a "deal" does not make it a deal, and
    # one news item wrongly merged into a deals cluster does not clean it.
    # Privacy applies when ANY title matches (a "Privacy" headline counts).
    # Rumor applies only when EVERY title is rumor-framed. One outlet reporting
    # the story as fact drops the -2.5 even if another says "Could Soon".
    eligible = sorted([i for i in cl.items if i.relevant] or cl.items, key=item_pen, reverse=True)
    best = eligible[(len(eligible) - 1) // 2]
    flags = {k: v for k, v in best.flags.items() if not k.startswith("_") and k in pen_pts}
    all_rumor = bool(cl.items) and all("rumor" in i.flags for i in cl.items)
    hard_rumor_item = next(
        (i for i in cl.items if "rumor" in i.flags and HARD_RUMOR_HIT.search(i.flags["rumor"])),
        None,
    )
    # Soft hedges (could soon, reportedly, is working on) still need every
    # title. Bare could/may/might are unchanged. A hard leak term, including
    # "tipped", on any title keeps the penalty even if a secondary outlet
    # writes the same story without that word.
    if hard_rumor_item:
        if "rumor" not in flags:
            flags["rumor"] = hard_rumor_item.flags["rumor"]
    elif not all_rumor:
        flags.pop("rumor", None)
    elif "rumor" not in flags:
        for i in cl.items:
            if "rumor" in i.flags:
                flags["rumor"] = i.flags["rumor"]
                break
    if "privacy" not in flags:
        for i in cl.items:
            if "privacy" in i.flags:
                flags["privacy"] = i.flags["privacy"]
                break
    if "privacy" in flags and any(PRIVACY_HARDWARE_CLUSTER.search(i.title or "") for i in cl.items):
        del flags["privacy"]
    # AI-feature fluff: any title, after the ChatGPT-vs-Gemini item-level skip.
    if "ai_feature" not in flags:
        for i in cl.items:
            if "ai_feature" in i.flags:
                flags["ai_feature"] = i.flags["ai_feature"]
                break
    pen = sum(pen_pts[k] for k in flags)
    rumor = "rumor" in flags
    if rumor:
        # Single-source rumor is penalised harder than a widely reported one.
        extra = float(sc["rumor_single_source_extra"]) if len(outlets) <= 1 else 0.0
        pen += extra
    if pen:
        s += pen
        parts.append("penalties " + ", ".join(f"{k}('{v}')" for k, v in flags.items()) + f" {pen:+g}")
    cl.score = round(s, 2)
    cl.breakdown = parts
    cl.flags = flags
    # A cluster built by the lead-entity merge cannot be BIG on merge-derived
    # outlets alone: one of its parts must already have 2+ outlets, or reach
    # the BIG score without the merge.
    merge_ok = True
    if cl.parts:
        merge_ok = False
        for part in cl.parts:
            sub = Cluster(items=list(part))
            score_cluster(sub, cfg, now, apply_solo=False)
            if len(sub.outlets) >= 2 or sub.score >= float(sc["big_score"]):
                merge_ok = True
                break
    cl.big = (
        merge_ok
        and len(outlets) + (1 if cl.official and sc.get("official_counts_as_outlet") else 0) >= int(sc["big_min_outlets"])
        and cl.score >= float(sc["big_score"])
        and not (rumor and not sc.get("rumor_can_be_big", False))
        and not any(k in flags for k in sc.get("never_big", []))
    )
    if apply_solo:
        apply_solo_outlet_penalty(cl, cfg)


def apply_solo_outlet_penalty(cl: Cluster, cfg: dict) -> None:
    """Ordinary (non-BIG) clusters whose only news outlet is in
    scoring.solo_outlet_penalty.outlets lose those points. A second
    independent outlet, or a BIG cluster, is exempt. Official sources are
    not outlets (official_counts_as_outlet is false), so official + GSMArena
    still counts as gsmarena-only. Applied after cl.big is set, and not
    during the lead-merge recursion, so merge_ok still sees the unpenalized
    part scores."""
    if cl.big:
        return
    rule = (cfg.get("scoring") or {}).get("solo_outlet_penalty") or {}
    pts = float(rule.get("points") or 0)
    named = {str(o) for o in (rule.get("outlets") or [])}
    if not pts or not named:
        return
    if len(cl.outlets) == 1 and cl.outlets[0] in named:
        cl.score = round(cl.score + pts, 2)
        cl.breakdown.append(f"solo_{cl.outlets[0]} {pts:+g}")


def url_slug_tokens(url: str) -> set[str]:
    """Stemmed words of the last URL path segment ("android-18-sbc-dual-channel-
    bluetooth-audio.html" -> android, 18, sbc, dual, channel, bluetooth, audio).
    Numeric article ids (3745931, _id185561) are dropped."""
    seg = urllib.parse.urlparse(url or "").path.rstrip("/").rsplit("/", 1)[-1]
    seg = re.sub(r"\.html?$", "", seg.lower())
    out: set[str] = set()
    for t in re.split(r"[^a-z0-9]+", seg):
        if not t or t in STOPWORDS or (t.isdigit() and len(t) >= 4) or re.fullmatch(r"id\d+", t):
            continue
        out.add(stem(t))
    return out - STOPWORDS


def _attach_tokens(item: Item, sim: Similarity, df_cap: int) -> set[str]:
    """Headline + URL-slug tokens that are distinctive in this poll's corpus:
    not a bare number, and in at most df_cap items (android, pixel, galaxy,
    samsung are too common to count; model codes like av2/s27 count)."""
    toks = set(item.toks) | url_slug_tokens(item.url)
    return {t for t in toks if not t.isdigit() and t not in STOPWORDS and sim.df.get(t, 0) <= df_cap}


def attach_primary_original(cl: Cluster, cfg: dict, pool: list[Item]) -> bool:
    """A corroborated cluster with no postable item (every outlet is
    role: corroborate) may link a primary outlet's original that did not join
    the cluster (2026-12-14: Android 18 Bluetooth audio from PhoneArena +
    Android Headlines was dropped as "no postable link" while Android
    Authority's original sat in its own cluster).

    Matching rule (all must hold, config primary_attach):
      * the candidate is an item from primary_outlets.sources with role post,
        relevant, not a deal/sponsored/how-to/listicle/roundup/opinion/review headline
        and not already a member of the cluster;
      * it was published between first-item minus before_hours (36) and
        last-item plus after_hours (6);
      * it shares at least min_shared (4) distinctive tokens with ONE
        single cluster item, counting headline words and URL-slug words.
        Distinctive = not a bare number, and in at most
        max(df_min_cap, df_frac * corpus) items of the corpus (generic words
        like android/pixel/galaxy/beta never count). Tokens are not pooled
        across cluster items, so two different stories in one cluster cannot
        add up to a match.
    The candidate with the most shared tokens wins (earliest on ties). Only
    the link and headline change: the score, the outlet count and the BIG
    decision are untouched."""
    pa = cfg.get("primary_attach") or {}
    if not pa or not pool or len(cl.outlets) < 2 or not SIM_REF:
        return False
    sim = SIM_REF[0]
    primary = set((cfg.get("primary_outlets") or {}).get("sources") or [])
    min_shared = int(pa.get("min_shared") or 4)
    df_cap = max(int(pa.get("df_min_cap") or 20), int(float(pa.get("df_frac") or 0.04) * sim.n))
    before = timedelta(hours=float(pa.get("before_hours") or 36))
    after = timedelta(hours=float(pa.get("after_hours") or 6))
    bad = set(pa.get("exclude_flags") or ())
    members = {id(i) for i in cl.items}
    first, last = cl.first_published, cl.last_published
    member_toks = [(m, _attach_tokens(m, sim, df_cap)) for m in cl.items if m.published]
    best: tuple[int, Item, set[str], Item] | None = None
    for c in pool:
        if (id(c) in members or c.source_id not in primary or c.role != "post" or not c.relevant
                or not c.published or not c.title or not c.url or bad & set(c.flags)):
            continue
        if not (first - before <= c.published <= last + after):
            continue
        ctoks = _attach_tokens(c, sim, df_cap)
        for m, mtoks in member_toks:
            shared = ctoks & mtoks
            # 2026-12-15: an outlet original beats an official one (blog.google is
            # a primary_outlets source); the official page only when no outlet matches.
            if len(shared) >= min_shared and (
                    best is None or (not c.official, len(shared), -c.published.timestamp())
                    > (not best[1].official, len(best[2]), -best[1].published.timestamp())):
                best = (len(shared), c, shared, m)
    if not best:
        return False
    _, cand, shared, member = best
    cl.rep = cand
    cl.post_url, cl.post_title = cand.url, cand.title
    cl.attach_why = (f"primary original {cand.source_id} {fmt(cand.published)} attached; shares "
                     f"{', '.join(sorted(shared))} with {member.source_id}")
    return True


def refind_primary_original(cl: Cluster, cfg: dict, pool: list[Item]) -> bool:
    """2026-12-16 (Mistake Not): a cluster whose only articles are role:
    corroborate may link a primary outlet's original that is still in the
    candidate pool but too far away in time to have clustered, when the two
    are the same story by rare headline stems.

    c168 "Android 18 Could Open Circle to Search and App Control to Rival AI
    Assistants" (Android Headlines, score 3, 06:38 PST 12-16) was dropped as
    "no postable link (only corroborating sources)". Android Authority's
    original "Android 18 Beta 1 lays the groundwork for rival AI assistants
    ..." (07:00 PST 12-15) was 23.6 h earlier, outside the 6 h clustering
    window, and #86's attach needs 4 shared distinctive words (they share 3).
    They share the rare stems rival + assistant (+18).

    Candidates: role post, not official, relevant, priority >= 2 (Android
    Authority, 9to5Google, Android Police, The Verge, Ars Technica), none of
    primary_attach.exclude_flags, published from refind_hours (48) before the
    cluster's first article to primary_attach.after_hours after its last.
    Same story = rare_stem_overlap (the #88 rules: version noise alone never
    matches, brand conflicts never match) between the candidate and ONE
    cluster article. Most shared stems wins, then earliest. The link then
    goes through the same checks as an attached original."""
    lc = cfg.get("link_choice") or {}
    if not lc.get("refind_primary_original", False) or not pool:
        return False
    pa = cfg.get("primary_attach") or {}
    hours = float(lc.get("refind_hours") or 48)
    after = timedelta(hours=float(pa.get("after_hours") or 6))
    bad = set(pa.get("exclude_flags") or ())
    members = {id(i) for i in cl.items}
    first, last = cl.first_published, cl.last_published
    best: tuple[int, float, Item, set[str]] | None = None
    for c in pool:
        if (id(c) in members or c.role != "post" or c.official or not c.relevant or not c.published
                or not c.title or not c.url or c.priority < 2 or bad & set(c.flags)):
            continue
        if not (first - timedelta(hours=hours) <= c.published <= last + after):
            continue
        for m in cl.items:
            shared = rare_stem_overlap(c.title, m.title)
            if shared and (best is None or (len(shared), -c.published.timestamp()) > (best[0], -best[1])):
                best = (len(shared), -c.published.timestamp(), c, shared)
    if not best:
        return False
    c = best[2]
    cl.rep = c
    cl.post_url, cl.post_title = c.url, c.title
    cl.attach_why = (f"primary original {c.source_id} {fmt(c.published)} re-found outside the clustering "
                     f"window; rare stems {', '.join(sorted(best[3]))}")
    return True


def no_link_reason(cl: Cluster) -> str:
    note = f"; {cl.title_note}" if cl.title_note else ""
    return f"no postable link (only corroborating sources{note})"


def pick_representative(cl: Cluster, cfg: dict, resolve_primary: bool, ua: str,
                        pool: list[Item] | None = None, route_link: bool = False) -> None:
    """Choose the link to post: a clean major-outlet article over the official
    or cited page, else the official item, else a cited primary page, else a
    major outlet over a secondary one (a penalty does not flip that), else
    the cleanest, most central, earliest headline.

    route_link is for brand routing: Apple-only items stay relevant=false so
    !android never posts them, but the apple route still needs their URL."""
    sc = cfg["scoring"]
    pen_pts = {k: float(v["points"]) for k, v in sc["penalties"].items()}
    postable = [i for i in cl.items if i.role == "post" and (i.relevant or route_link)
                and (route_link or item_feeds_android(i))]
    cited = Counter(l for i in cl.items for l in i.primary_links)
    # 2026-12-15 (Mistake Not): a major outlet's article beats the official or
    # cited primary page. blog.google posts have an all-time median score of 3.5
    # (n=6); the LineageOS wiki link scored 7 vs 29 for 9to5Google's article on
    # the same story. Major = a role: post, non-official source with priority
    # >= link_choice.outlet_min_priority (9to5Google, Android Authority, Android
    # Police, The Verge, Ars Technica) and no penalty. The official page is used
    # only when no such article is in the cluster.
    lc = cfg.get("link_choice") or {}
    if lc.get("prefer_outlet_over_official"):
        min_pri = int(lc.get("outlet_min_priority") or 2)
        major = [i for i in postable if not i.official and i.priority >= min_pri
                 and not any(pen_pts.get(k, 0) < 0 for k in i.flags if not k.startswith("_"))]
        offi_any = any(i.official for i in postable) or any(l in OFFICIAL_INDEX for l in cited)
        cited_any = bool(cited) and cited.most_common(1)[0][1] >= int(cfg.get("primary_min_citations") or 2)
        if major and (offi_any or cited_any):
            sim = SIM_REF[0] if SIM_REF else None
            def central_m(i: Item) -> float:
                if not sim or len(cl.items) < 3:
                    return 0.0
                return round(sum(sim.score(i, o)[0] for o in cl.items if o is not i) / (len(cl.items) - 1), 1)
            cl.rep = min(major, key=lambda i: (-min(i.priority, 2), -central_m(i), i.published))
            cl.post_url, cl.post_title = cl.rep.url, cl.rep.title
            skipped = "official page" if offi_any else "cited primary page"
            cl.link_why = f"outlet article {cl.rep.source_id} preferred over the {skipped}"
            return
    min_cites = int(cfg.get("primary_min_citations") or 2)
    # Official candidates: official items in the cluster, plus official-feed
    # posts that cluster members link to. Most-cited wins, then earliest.
    offi = {i.norm_url: i for i in postable if i.official}
    for l in cited:
        if l in OFFICIAL_INDEX:
            offi.setdefault(l, OFFICIAL_INDEX[l])
    if offi:
        cl.rep = min(offi.values(), key=lambda i: (-cited.get(i.norm_url, 0), i.published))
        cl.post_url, cl.post_title = cl.rep.url, cl.rep.title
        return
    if resolve_primary and cited:
        link, n = cited.most_common(1)[0]
        if n >= min_cites:
            title = fetch_page_title(link, ua)
            if title:
                cl.rep = None
                cl.post_url, cl.post_title = link, title
                return
            cl.title_note = f"cited page {link} has no usable title"
    if not postable:
        cl.rep = None
        if pool and attach_primary_original(cl, cfg, pool):
            return
        if pool:
            refind_primary_original(cl, cfg, pool)
        return
    # A major outlet (priority >= outlet_min_priority) beats a secondary
    # outlet even when the major headline carries a penalty. 2026-12-18:
    # GSMArena's clean Razr Flex write-up replaced Android Authority because
    # a penalty sorted ahead of priority. Within a tier, a clean headline
    # still wins, then the most "central" one (most similar to the rest of
    # the cluster: the typical framing, not a preview or a side-angle), then
    # the earliest.
    sim = SIM_REF[0] if SIM_REF else None
    major_floor = int(lc.get("outlet_min_priority") or 2)

    def central(i: Item) -> float:
        if not sim or len(cl.items) < 3:
            return 0.0
        return round(sum(sim.score(i, o)[0] for o in cl.items if o is not i) / (len(cl.items) - 1), 1)

    def key(i: Item) -> tuple:
        pen = sum(pen_pts[k] for k in i.flags if not k.startswith("_"))
        secondary = i.priority < major_floor
        return (secondary, pen < 0, -min(i.priority, major_floor), -central(i), i.published)
    cl.rep = min(postable, key=key)
    cl.post_url, cl.post_title = cl.rep.url, cl.rep.title


def cluster_thumbnail(cl: Cluster) -> str:
    """Image belonging to the chosen link's article, never another outlet's.

    The posted URL is cl.post_url, which can differ from cl.rep (major-outlet
    preference, official links). Match that URL first; use cl.rep.image only
    when rep is the same article.
    """
    key = normalize_url(cl.post_url)
    if not key:
        return ""
    for item in cl.items:
        if item.norm_url == key:
            return item.image or ""
    official = OFFICIAL_INDEX.get(key)
    if official is not None:
        return official.image or ""
    if cl.rep is not None and cl.rep.norm_url == key:
        return cl.rep.image or ""
    return ""


_TITLE_CACHE: dict[str, str | None] = {}
OFFICIAL_INDEX: dict[str, Item] = {}  # norm_url -> item from an official feed (any age)
SIM_REF: list = []  # the current Similarity, for representative choice


TEMPLATE_TITLE_RES = [
    re.compile(r"^\s*Info about\b", re.I),             # LineageOS wiki: "Info about RPDuo | LineageOS Wiki"
    re.compile(r"\|\s*(?:[\w.\-]+\s+){0,3}Wiki\s*$", re.I),  # any "... | Something Wiki" page template
]


def is_template_title(title: str) -> bool:
    """A scraped page title that is the site's page template, not a headline:
    "Info about X", "... | Wiki", or a bare codename (one word)."""
    t = (title or "").strip()
    if not t or len(t.split()) < 2:
        return True
    return any(r.search(t) for r in TEMPLATE_TITLE_RES)


def lineageos_device_title(url: str, body: str) -> str | None:
    """LineageOS wiki device pages (wiki.lineageos.org/devices/<codename>) have
    only a template <title>. Build a headline from the page's h1 (the device
    name) and its "Current version" row, or None if either is missing."""
    u = urllib.parse.urlparse(url)
    if (u.hostname or "").lower() != "wiki.lineageos.org" or not re.fullmatch(r"/devices/[^/]+/?", u.path or ""):
        return None
    h1 = re.search(r"<h1[^>]*>(.*?)</h1>", body, re.I | re.S)
    ver = re.search(r"Current version</th>\s*<td>\s*<ul>\s*<li>\s*([^<]+?)\s*</li>", body, re.I | re.S)
    if not h1 or not ver:
        return None
    device = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", h1.group(1)))).strip()
    version = re.sub(r"\s+", " ", html.unescape(ver.group(1))).strip()
    if not device or not re.fullmatch(r"\d+(?:\.\d+)?(?: \(Android [\w.]+\))?", version):
        return None
    return f"LineageOS {version} now officially supports the {device}"


def parse_page_title(url: str, body: str) -> str | None:
    """The headline to post for a cited primary page, or None when only a page
    template can be read (the caller then falls back to a clean article)."""
    title = lineageos_device_title(url, body)
    if title:
        return title
    m = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)', body, re.I) or \
        re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:title', body, re.I) or \
        re.search(r"<title[^>]*>([^<]+)</title>", body, re.I)
    if not m:
        return None
    title = re.sub(r"\s+", " ", html.unescape(m.group(1))).strip()
    title = re.sub(r"\s+[|\-–]\s+(Google|Samsung|Android Developers|The Keyword|Samsung Global Newsroom).*$", "", title)
    return None if is_template_title(title) else title


def fetch_page_title(url: str, ua: str) -> str | None:
    if url in _TITLE_CACHE:
        return _TITLE_CACHE[url]
    title = None
    try:
        _, _, body = http_get(url, ua, accept="text/html", timeout=8)
        title = parse_page_title(url, body)
    except Exception:  # noqa: BLE001
        title = None
    _TITLE_CACHE[url] = title
    return title


# --------------------------------------------------------------------------
# Lemmy
# --------------------------------------------------------------------------


class Lemmy:
    def __init__(self, api_base: str, user_agent: str) -> None:
        self.api_base = api_base.rstrip("/")
        self.user_agent = user_agent
        self._jwt: str | None = None

    def _request(self, method: str, path: str, params: dict | None = None, body: dict | None = None) -> Any:
        url = self.api_base + path
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        headers = {"User-Agent": self.user_agent, "Accept": "application/json"}
        if self._jwt:
            headers["Authorization"] = f"Bearer {self._jwt}"
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:200]
            raise RuntimeError(f"Lemmy {method} {path} failed: HTTP {exc.code} {detail}") from exc

    def login(self, username: str, password: str) -> None:
        data = self._request("POST", "/user/login", body={"username_or_email": username, "password": password})
        if not data.get("jwt"):
            raise RuntimeError("Login did not return a token")
        self._jwt = data["jwt"]

    def community_id(self, name: str) -> int:
        return int(self._request("GET", "/community", params={"name": name})["community_view"]["community"]["id"])

    def recent_posts(self, community: str, hours: float, max_pages: int = 4) -> list[dict]:
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
        out: list[dict] = []
        for page in range(1, max_pages + 1):
            data = self._request("GET", "/post/list", params={
                "community_name": community, "sort": "New", "type_": "All", "limit": 50, "page": page})
            posts = data.get("posts") or []
            for e in posts:
                p = e.get("post") or {}
                pub = parse_dt(p.get("published"))
                if p.get("featured_community") or p.get("featured_local"):
                    continue  # pinned posts are old; ignore for time cutoff
                if pub and pub < cutoff:
                    return out
                out.append(e)
            if len(posts) < 50:
                break
        return out

    def create_post(self, community_id: int, title: str, url: str,
                    custom_thumbnail: str | None = None) -> dict:
        body = {"name": title[:200], "url": url, "community_id": community_id, "nsfw": False}
        thumb = thumbnail_fetch_url(absolute_http_url(custom_thumbnail or ""))
        if thumb:
            body["custom_thumbnail"] = thumb
        return self._request("POST", "/post", body=body)


def lemmy_post_records(posts: list[dict]) -> list[dict]:
    recs = []
    for e in posts:
        p = e.get("post") or {}
        if p.get("removed") or p.get("deleted"):
            continue
        title = p.get("name") or ""
        it_strong, it_weak = entities(title)
        recs.append({
            "id": p.get("id"),
            "title": title,
            "norm_url": normalize_url(p.get("url") or ""),
            "toks": tokens(title),
            "strong": sorted(it_strong),
            "weak": sorted(it_weak),
            "evs": sorted(events(title)),
            "primary_links": [],
            "when": (parse_dt(p.get("published")) or datetime.now(timezone.utc)).isoformat(),
            "by": (e.get("creator") or {}).get("name") or "?",
        })
    return recs


# --------------------------------------------------------------------------
# State
# --------------------------------------------------------------------------


def load_state(path: Path) -> dict:
    if path.exists():
        return json.loads(path.read_text())
    return {"version": 2, "posted": [], "first_seen": {}}


def save_state(path: Path, state: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n")
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def prune_state(state: dict, now: datetime, hours: float) -> None:
    cutoff = now - timedelta(hours=hours)
    state["posted"] = [p for p in state.get("posted", []) if parse_dt(p["posted_at"]) >= cutoff]
    fs = state.get("first_seen", {})
    state["first_seen"] = {k: v for k, v in fs.items() if parse_dt(v) >= now - timedelta(hours=72)}


def record_from_cluster(cl: Cluster, now: datetime) -> dict:
    rep_strong, rep_weak = entities(cl.post_title)
    return {
        "title": cl.post_title,
        "url": cl.post_url,
        "norm_url": normalize_url(cl.post_url),
        "cluster_urls": sorted(cl.all_urls),
        "toks": tokens(cl.post_title),
        "strong": sorted(rep_strong | set().union(*(i.strong for i in cl.items))),
        "weak": sorted(rep_weak),
        "evs": sorted(events(cl.post_title)),
        "primary_links": sorted(set().union(*(i.primary_links for i in cl.items))),
        "score": cl.score,
        "big": cl.big,
        "outlets": cl.outlets,
        "posted_at": now.isoformat(),
        "when": now.isoformat(),
        "by": "AndroidNews(v2)",
        "source": "v2",
        "community": cl.community or "android",
    }


def post_community(record: dict, default: str = "android") -> str:
    """Community a stored post belongs to. Untagged records are !android."""
    return str(record.get("community") or default)


def counts_for_cap(p: dict) -> bool:
    """Only posts made by v2 count toward the rolling cap. v1-era posts stay in
    state for URL/story dedupe. Untagged records: v2 wrote by='AndroidNews(v2)'."""
    src = p.get("source") or ("v2" if p.get("by") == "AndroidNews(v2)" else "v1")
    return src == "v2"


# --------------------------------------------------------------------------
# The decision engine (one poll)
# --------------------------------------------------------------------------


# Event classes that say *what happened*, grouped so wording variants of one
# event match ("announces" and "launches" are the same launch day). "leak" is
# deliberately absent: it is how outlets frame any pre-launch rumour, so two
# leaks about one phone (Privacy Display vs. prices) share it without being
# the same story.
FOLLOWUP_EVENT_FAMILIES = {
    "price": "price",
    "release": "launch",
    "announce": "launch",
    "kill": "kill",
    "legal": "legal",
    "security": "security",
}


def event_families(title: str) -> set[str]:
    return {FOLLOWUP_EVENT_FAMILIES[e] for e in events(title) if e in FOLLOWUP_EVENT_FAMILIES}


def cluster_event_families(cl: Cluster) -> set[str]:
    """Event families carried by at least a third of the cluster's headlines
    (and at least one), plus the chosen post title's. One stray "price" word
    in a big cluster does not count; a price-leak cluster does."""
    titles = [i.title for i in cl.items]
    if not titles:
        return set()
    need = max(1, math.ceil(len(titles) / 3))
    counts = Counter(f for t in titles for f in event_families(t))
    fams = {f for f, n in counts.items() if n >= need}
    if cl.post_title:
        fams |= event_families(cl.post_title)
    return fams


def is_event_followup(cl_fams: set[str], record: dict) -> bool:
    """True when the cluster reports a new event (price, launch, kill, legal,
    security) that the earlier post did not, they share no event family, and
    the earlier post was itself an event or a leak. A plain earlier headline
    ("Introducing Gemini 4 Live") stays a duplicate of its "rolls out"
    coverage. Only the similarity layer honours this: same URL, title
    Jaccard and rare stems still dedupe a follow-up that repeats the old
    story's own words. A preview, teardown, or first look that never uses an
    event word is not this case; is_rollout_followup covers it."""
    rec_title = record.get("title") or ""
    rec_evs = events(rec_title) | set(record.get("evs") or [])
    rec_fams = {FOLLOWUP_EVENT_FAMILIES[e] for e in rec_evs if e in FOLLOWUP_EVENT_FAMILIES}
    if not rec_fams and "leak" not in rec_evs:
        return False
    return bool(cl_fams - rec_fams) and not (cl_fams & rec_fams)


# A later rollout is not a duplicate of an earlier preview. "preview" and
# "first look" are not rumor penalties (a developer preview can be the news);
# they still are not the rollout. The other words are HARD_RUMOR_HIT.
# "memory leak" / "data leak" are not product previews: see is_preview_framing.
PREVIEW_FRAMING_RE = re.compile(
    r"\b(?:previews?|previewed|first looks?|leak(?:s|ed|er)?|rumou?rs?|rumou?red|"
    r"allegedly|unconfirmed|(?:apk ?)?teardowns?|renders?|prototypes?)\b",
    re.I,
)
# Headline words that mark a ship, not another write-up. Same surfaces as the
# launch and rollout keyword bonuses, plus "official" / "officially".
# "release" and "available" are deliberately absent: they are too common to
# open the follow-up gate on their own.
ROLLOUT_LAUNCH_OFFICIAL_RE = re.compile(
    r"\b(?:roll(?:s|ing)? out|rollouts?|launch(?:es|ed|ing)?|official(?:ly)?)\b",
    re.I,
)
# At or above this token cosine the headlines are a re-post, not a follow-up.
# Live c160 was tok 0.33; a copied headline sits around 0.6 or higher.
ROLLOUT_FOLLOWUP_TOK_MAX = 0.6
ROLLOUT_FOLLOWUP_MIN_AGE = timedelta(hours=24)


def is_preview_framing(title: str) -> bool:
    """True when an existing post is a preview, leak, teardown, first look, or rumor.

    A memory/data/security leak is not that framing unless the title also
    has another preview word ("first look at the memory leak fix")."""
    if not title or not PREVIEW_FRAMING_RE.search(title):
        return False
    if not _leak_hit_is_false_positive(title):
        return True
    stripped = RUMOR_LEAK_FALSE_POSITIVE.sub(" ", title)
    return bool(PREVIEW_FRAMING_RE.search(stripped))


def cluster_has_rollout_keywords(cl: Cluster) -> bool:
    """True when a cluster headline says rollout, launch, or official."""
    return any(ROLLOUT_LAUNCH_OFFICIAL_RE.search(t or "") for t in _cluster_titles(cl))


def _record_when(record: dict) -> datetime | None:
    return parse_dt(record.get("when") or record.get("posted_at") or "")


def _stored_toks(obj: Item | dict) -> list[str]:
    if isinstance(obj, Item):
        return list(obj.toks)
    stored = obj.get("toks")
    if stored:
        return list(stored)
    return tokens(obj.get("title") or "")


def token_similarity(sim: Any, item: Item | dict, record: dict, why: str = "") -> float | None:
    """Headline token cosine for a similarity hit.

    A real Similarity reports it via tok_cos. Test doubles that only return a
    reason string ("tok=0.91") are read from that string. Unknown cosine
    stays a duplicate: the caller treats None as "do not exempt"."""
    tok_cos = getattr(sim, "tok_cos", None)
    if callable(tok_cos):
        ta, tb = _stored_toks(item), _stored_toks(record)
        if ta and tb:
            return float(tok_cos(ta, tb))
    match = re.search(r"\btok=([0-9]+(?:\.[0-9]+)?)", why or "")
    if match:
        return float(match.group(1))
    return None


def is_rollout_followup(cl: Cluster, record: dict, sim: Any, item: Item | dict, why: str = "") -> bool:
    """True when this similarity hit is a later rollout, not a re-post.

    Both must hold, or the hit stands:
      (a) the cluster is BIG, or a headline says rollout / launch / official;
      (b) the existing post is a preview, leak, teardown, first look, or
          rumor, or it is more than 24h older than the cluster's first item.
    Token cosine >= 0.6 is a near-identical headline and stays a duplicate.
    Same URL, title Jaccard, and rare stems are not consulted here; those
    checks run first. 2026-12-11: Android Auto redesign rollout (c160) was
    skipped against the Dec 9 APK-teardown first look (post 49704306,
    sim 0.63, ent 1.00, tok 0.33, ~36h earlier)."""
    if not (cl.big or cluster_has_rollout_keywords(cl)):
        return False
    tc = token_similarity(sim, item, record, why)
    if tc is None or tc >= ROLLOUT_FOLLOWUP_TOK_MAX:
        return False
    if is_preview_framing(record.get("title") or ""):
        return True
    when = _record_when(record)
    published = [i.published for i in cl.items if i.published]
    if not when or not published:
        return False
    return when < min(published) - ROLLOUT_FOLLOWUP_MIN_AGE


def _first_similarity_hit(
    cl: Cluster, records: list[dict], sim: Any, thr: float,
) -> tuple[dict, float, str] | None:
    """First similarity match that is not an event or rollout follow-up."""
    cl_fams = cluster_event_families(cl)
    for r in records:
        if is_event_followup(cl_fams, r):
            continue
        rec_title = r.get("title") or ""
        for it in cl.items:
            # Similarity must not glue a modem post to an SoC cluster (or the
            # reverse) after rare stems already refused the match.
            if title_component_conflict(it.title, rec_title):
                continue
            s, why = sim.score(it, r)
            if s >= thr and not is_rollout_followup(cl, r, sim, it, why):
                return r, s, why
    return None


def dedupe_hit(cl: Cluster, records: list[dict], sim: Similarity, thr: float, label: str) -> str | None:
    urls = cl.all_urls
    for r in records:
        rurls = set(r.get("cluster_urls") or []) | {r.get("norm_url")}
        if urls & rurls:
            return f"duplicate url ({label}: '{r['title'][:70]}' by {r['by']} {fmt(parse_dt(r['when']))})"
    for r in records:
        if _quantum_story_hit(cl, r):
            return (f"same story ({label}: '{r['title'][:70]}' by {r['by']}, "
                    f"quantum android-12)")
    titles = _cluster_titles(cl)
    for r in records:
        shared = _rare_stem_hit(titles, r.get("title") or "")
        if shared:
            shown = ", ".join(sorted(shared))
            return (f"same story ({label}: '{r['title'][:70]}' by {r['by']}, "
                    f"rare stems {shown})")
    for r in records:
        shared = _launch_stem_hit(titles, r.get("title") or "")
        if shared:
            shown = ", ".join(sorted(shared))
            return (f"same story ({label}: '{r['title'][:70]}' by {r['by']}, "
                    f"launch stems {shown})")
    hit = _first_similarity_hit(cl, records, sim, thr)
    if hit:
        r, s, why = hit
        return f"same story ({label}: '{r['title'][:70]}' by {r['by']}, sim {s:.2f} {why})"
    return None


def url_key(url: str) -> str:
    """host+path only (www./m. dropped, host lowercased, trailing slash dropped,
    query and fragment ignored), for the !android already-posted check."""
    n = urllib.parse.urlparse(normalize_url(url or ""))
    return f"{n.netloc}{n.path}" if n.netloc else ""


def norm_title(title: str) -> set[str]:
    t = html.unescape(title or "").lower()
    t = re.sub(r"\s+[-|–—]\s+[^-|–—]{2,40}$", "", t)  # trailing " - Outlet"
    return set(re.findall(r"[a-z0-9]+", t.replace("’", "").replace("'", "")))


def title_jaccard(a: str, b: str) -> float:
    sa, sb = norm_title(a), norm_title(b)
    return len(sa & sb) / len(sa | sb) if sa and sb else 0.0


def mentions_android_12(title: str) -> bool:
    """True when the headline names Android 12 or Android 12+."""
    return bool(ANDROID_12_RE.search(html.unescape(title or "")))


def mentions_quantum_topic(title: str, url: str = "") -> bool:
    """Quantum / PQC wording in the headline or the URL slug.

    9to5Google's 2026-12-30 headline never said quantum; the slug
    `android-quantum-era-security-updates` did."""
    if QUANTUM_RE.search(title or ""):
        return True
    path = urllib.parse.urlparse(url or "").path
    return bool(QUANTUM_RE.search(path))


def quantum_android12_same_story(title_a: str, url_a: str, title_b: str, url_b: str) -> bool:
    """Same Android 12 post-quantum story when headlines and slugs diverge.

    Both sides must name Android 12 (or 12+) and the quantum topic in the
    title or URL. An unrelated Android 12 security headline has no quantum
    token, so it does not match. Brand/component conflicts still block.
    """
    if not (title_a and title_b):
        return False
    if title_brand_conflict(title_a, title_b) or title_component_conflict(title_a, title_b):
        return False
    return (
        mentions_android_12(title_a) and mentions_android_12(title_b)
        and mentions_quantum_topic(title_a, url_a)
        and mentions_quantum_topic(title_b, url_b)
    )


def _record_url(record: dict) -> str:
    return str(record.get("url") or record.get("norm_url") or "")


def _quantum_story_hit(cl: Cluster, record: dict) -> bool:
    other_title = record.get("title") or ""
    other_url = _record_url(record)
    for it in cl.items:
        if quantum_android12_same_story(it.title, it.url, other_title, other_url):
            return True
    if cl.post_title and quantum_android12_same_story(
            cl.post_title, cl.post_url, other_title, other_url):
        return True
    return False


def rare_stems(title: str) -> set[str]:
    """Stemmed headline words that can identify a story.

    Stopwords are already gone (tokens()). Generic Android-news words,
    company / product-line words, weak leftovers (important, missing,
    part, support), weak action words (upgrade, change, use), and
    time/duration words (month, year, later, ago) are removed too, so
    two Galaxy Ultra headlines do not match on galaxy+ultra alone, two
    Pixel 11 headlines do not match on 11+important or 11+support, and
    two different Pixel bug stories do not match on month+bug. Hardware
    nouns (camera, display, screen, price) stay in this set. News
    boilerplate (leak, reveal, rumor, spec, tip, price) stays too;
    rare_stem_overlap rejects a match made of only those words and
    single digits. A distinctive word plus a number (11+hilight) can
    still match.
    """
    return {t for t in tokens(title)
            if t not in GENERIC_STEMS and t not in WEAK_STEMS and t not in TIME_STEMS}


LEAD_WINDOW = 3          # rare stems that count as a headline's lead subject
MIN_STEM_MATCH = 3       # a match on exactly this many shared stems needs a shared lead
VERSION_ONLY_OWN_MAX = 0  # a version-noise-only match needs one headline with no rare stem of its own (a bare release headline)


def lead_stems(title: str) -> list[str]:
    """The first few rare stems of a headline, in order: its lead subject
    ("Nano Banana 3" in "Google launches Nano Banana 3 with ...",
    "Notebook" in "Gemini Notebook can now ... with Nano Banana 3")."""
    out: list[str] = []
    for t in tokens(title):
        if t in GENERIC_STEMS or t in WEAK_STEMS or t in TIME_STEMS:
            continue
        out.append(t)
        if len(out) == LEAD_WINDOW:
            break
    return out


def rare_stem_overlap(a: str, b: str) -> set[str]:
    """Shared rare stems when the titles are the same story, else empty.

    Match on 3+ rare stems, or on 2+ when at least one distinctive
    (non-hardware, non-numeric) stem is 5+ characters (developer+address,
    privat+cloud, trad+secret, 11+hilight). Weak leftovers and weak action
    words (upgrade, change, use) have already been stripped, so 11+important
    and s27+upgrade do not match. News boilerplate (leak,
    reveal, rumor, spec, tip, price) plus single digits is not a match on
    its own; those words still count beside a real subject. A number plus a
    generic hardware word (18+camera) is not enough on its own, but is
    allowed when the titles share a brand family, so two Xiaomi 18 camera
    stories still match. Disjoint OEM brand families (Xiaomi vs
    iPhone/Oppo) never match. An exactly-2-stem match also cannot cross
    named-product families (YouTube vs Motorola): cover+pin is not a
    story when one headline is YouTube Music cover art and the other is
    a Moto AI Pin lens cover. A 3-stem match can still join headlines
    that name different features of the same Android story. A
    modem-qualified chip and the flagship SoC of the same generation
    never match. Two headlines that share a chip generation number and a
    phone model code still match when that qualifier agrees.
    """
    if title_brand_conflict(a, b):
        return set()
    # A component-qualified part is a different product from the flagship
    # SoC of the same generation: Exynos Modem 2700 vs Exynos 2700.
    if title_component_conflict(a, b):
        return set()
    shared = rare_stems(a) & rare_stems(b)
    if not shared:
        # 2700+s27 is still the same chip story when both headlines agree
        # on the modem qualifier (both SoC, or both modem).
        return shared_chip_model_stems(a, b)
    # News boilerplate (leak, reveal, rumor, spec, tip, price) and single
    # digits do not identify a story. 2026-12-18: nubia "leak reveals" matched
    # the Razr Flex human post on leak+reveal, and a Razr US price headline
    # matched a Snapdragon price leak on 8+leak+pric. A real subject still
    # matches with those words alongside it (S27 + prices + leak).
    if not any(s not in NEWS_BOILERPLATE_STEMS and not (s.isdigit() and len(s) == 1) for s in shared):
        return set()
    # Version noise (numbers, version codes, beta/alpha/canary/preview/stable)
    # is not a subject. A match on version noise alone holds only when one
    # headline is a bare release headline with no rare stem of its own
    # (VERSION_ONLY_OWN_MAX): "Google rolling out Android 18 Beta 1 for Pixel"
    # is the same story as "Android 18 Beta 1 is available for Pixel phones
    # months early". When both headlines carry a subject of their own they are
    # different stories: 2026-12-15, "Android 18 Beta 1 lays the groundwork for
    # rival AI assistants ..." (c199) was dropped against "Android 18 Beta 1
    # makes it clearer which apps cannot see your precise location" (post
    # 49952552) on 1+18+beta, and would next have hit "... groundwork for AV2
    # video support" (49920038). 18+location (same story) still matches.
    if not {s for s in shared if not is_version_noise(s)}:
        own_a = {s for s in rare_stems(a) - shared if not is_version_noise(s)}
        own_b = {s for s in rare_stems(b) - shared if not is_version_noise(s)}
        if len(own_a) > VERSION_ONLY_OWN_MAX and len(own_b) > VERSION_ONLY_OWN_MAX:
            return set()
    # The bare 3-stem match is the weakest evidence: no 5+ character word is
    # required. It holds only when the shared words lead BOTH headlines. A
    # product name leading one headline and tacked on as a feature in the
    # other ("Google launches Nano Banana 3" vs "Gemini Notebook can now turn
    # notes into comics with Nano Banana 3") is a different story, because
    # the lead subjects differ. Sleeper 2026-12-09. Two-stem matches (which
    # already need a 5+ character word) and 4+ stem matches are unchanged.
    if len(shared) == MIN_STEM_MATCH and not (
            shared & set(lead_stems(a)) and shared & set(lead_stems(b))):
        return shared_chip_model_stems(a, b)
    distinctive = {s for s in shared if s not in HARDWARE_STEMS and not _number_stem(s)}
    # Two shared stems are weak evidence. If the headlines name disjoint
    # products (YouTube Music vs Motorola), common words such as cover+pin
    # are not a story. Three or more shared stems can still match: c168
    # "Circle to Search ... Rival AI Assistants" and the AA "rival AI
    # assistants ... Gemini-like" original share rival+assistant+18.
    two_stem_product_conflict = len(shared) == 2 and title_product_conflict(a, b)
    if (len(shared) >= 3 or (len(shared) >= 2 and any(len(s) >= 5 for s in distinctive))
            ) and not two_stem_product_conflict:
        return shared
    # Number + hardware (or two hardware words) with a 5+ character stem
    # is only a match when both headlines name the same brand family.
    if (len(shared) >= 2 and any(len(s) >= 5 for s in shared)
            and title_brand_families(a) & title_brand_families(b)
            and not two_stem_product_conflict):
        return shared
    # Same generation + same phone model, qualifier agreeing: two Exynos
    # 2700 SoC headlines that share only 2700 and S27 are still one story.
    chip_model = shared_chip_model_stems(a, b)
    if chip_model:
        return shared | chip_model
    return set()


def _cluster_titles(cl: Cluster) -> list[str]:
    titles = [i.title for i in cl.items]
    if cl.post_title:
        titles.append(cl.post_title)
    return titles


def _rare_stem_hit(titles: list[str], other: str) -> set[str]:
    if not other:
        return set()
    for title in titles:
        shared = rare_stem_overlap(title, other)
        if shared:
            return shared
    return set()


def distinctive_story_stems(title: str) -> set[str]:
    """Rare stems that can name a product on their own.

    Alphabetic, 5+ characters, and not hardware, news boilerplate, or
    version noise. "antigravity" qualifies; "camera", "leak", and "beta"
    do not."""
    return {
        s for s in rare_stems(title)
        if s.isalpha() and len(s) >= 5
        and s not in HARDWARE_STEMS
        and s not in NEWS_BOILERPLATE_STEMS
        and not is_version_noise(s)
    }


def launch_stem_overlap(cluster_title: str, record_title: str) -> set[str]:
    """Shared product stem when both headlines are launch/release coverage.

    Rare-stem dedupe needs 2+ stems, so "Google releases Antigravity app on
    Android and iPhone" and "Google rolls out Antigravity mobile app for
    Android and iOS" share only "antigravity" and do not match. Similarity
    also misses them: Antigravity is not a named entity, Google is a
    company, and the token cosine sits near 0.46 (sim ~0.25). A later
    launch/rollout of a product we already posted as released is a
    duplicate. An earlier preview, leak, teardown, first look, or rumor is
    not this case; is_rollout_followup still lets the actual ship post."""
    if not cluster_title or not record_title:
        return set()
    if title_brand_conflict(cluster_title, record_title) or title_product_conflict(
            cluster_title, record_title):
        return set()
    if is_preview_framing(record_title):
        return set()
    if "launch" not in event_families(cluster_title) or "launch" not in event_families(record_title):
        return set()
    return distinctive_story_stems(cluster_title) & distinctive_story_stems(record_title)


def _launch_stem_hit(titles: list[str], other: str) -> set[str]:
    if not other:
        return set()
    for title in titles:
        shared = launch_stem_overlap(title, other)
        if shared:
            return shared
    return set()


def community_hit(cl: Cluster, records: list[dict], sim: Similarity, thr: float, title_thr: float,
                  community: str = "android") -> str | None:
    """Skip if any post in the target community (by anyone, last 48h, human
    or bot) links to one of the cluster's URLs, or its headline matches
    (normalized-title Jaccard, shared rare stems, shared launch stems, or
    the clustering similarity at the stricter dedupe threshold). The
    similarity layer lets a rollout follow-up through (is_rollout_followup);
    the other checks still block."""
    bang = f"!{community}"
    keys = {url_key(u) for u in cl.all_urls} - {""}
    for r in records:
        if url_key(r.get("norm_url") or "") in keys:
            return f"already in {bang} (post {r.get('id')}): same link, '{r['title'][:70]}' by {r['by']}"
    titles = _cluster_titles(cl)
    for r in records:
        for t in titles:
            j = title_jaccard(t, r["title"])
            if j >= title_thr:
                return f"already in {bang} (post {r.get('id')}): title match J={j:.2f}, '{r['title'][:70]}' by {r['by']}"
    for r in records:
        if _quantum_story_hit(cl, r):
            return (f"already in {bang} (post {r.get('id')}): quantum android-12, "
                    f"'{r['title'][:70]}' by {r['by']}")
    for r in records:
        shared = _rare_stem_hit(titles, r.get("title") or "")
        if shared:
            shown = ", ".join(sorted(shared))
            return (f"already in {bang} (post {r.get('id')}): rare stems {shown}, "
                    f"'{r['title'][:70]}' by {r['by']}")
    for r in records:
        shared = _launch_stem_hit(titles, r.get("title") or "")
        if shared:
            shown = ", ".join(sorted(shared))
            return (f"already in {bang} (post {r.get('id')}): launch stems {shown}, "
                    f"'{r['title'][:70]}' by {r['by']}")
    hit = _first_similarity_hit(cl, records, sim, thr)
    if hit:
        r, s, why = hit
        return (f"already in {bang} (post {r.get('id')}): same story sim {s:.2f} {why}, "
                f"'{r['title'][:70]}' by {r['by']}")
    return None


# Product anchors for human_entity_hit: a new product is often named as anchor +
# one word ("Gemini agent"). Company names are not anchors ("Samsung expands",
# "Google built" are verbs, not products).
_ENTITY_ANCHOR_SURFACES = ("gemini", "pixel", "galaxy", "android", "youtube", "whatsapp", "fitbit")
ENTITY_ANCHOR_STEMS = frozenset(stem(w) for w in _ENTITY_ANCHOR_SURFACES)
# Established product names that recur across unrelated stories, and filler
# that follows a brand without naming a product ("Pixel owners", "Pixel-style").
_ENTITY_ESTABLISHED = (
    "android auto", "android studio", "android developer", "android developers", "android security",
    "android earthquake", "android tv", "android xr", "pixel launcher", "pixel screenshots", "pixel weather",
    "pixel recorder", "pixel drop", "pixel bulletin", "galaxy ring", "galaxy unpacked", "galaxy smarttag",
    "gemini live", "gemini nano", "gemini advanced", "gemini intelligence", "youtube music", "youtube premium",
    "youtube shorts", "youtube kids",
)
_ENTITY_FILLER = (
    "owner", "owners", "fan", "fans", "style", "like", "lineup", "family", "ecosystem", "team",
    "maker", "makers", "sale", "deal", "deals", "leak", "leaks", "rumor", "rumors", "review",
    "problem", "problems", "issue", "issues", "bug", "bugs", "fix", "fixes", "december", "january",
)
ENTITY_ESTABLISHED = frozenset(tuple(tokens(n)[:2]) for n in _ENTITY_ESTABLISHED if len(tokens(n)) >= 2)
ENTITY_FILLER_STEMS = frozenset(stem(w) for w in _ENTITY_FILLER)


def anchored_entities(title: str, df: dict | None = None, df_cap: int = 0) -> set[str]:
    """Product names written as anchor + one rare word ("Gemini agent",
    "Gemini's new Agent" after stopwords). The word must be a rare stem
    (not generic, weak, hardware, version noise, filler or another anchor),
    alphabetic, 4+ characters, and in at most df_cap articles of the poll's
    corpus when df is given. Established names that recur in unrelated
    stories (Android Auto, Gemini Live, ...) and model codes do not count."""
    toks = tokens(title)
    out: set[str] = set()
    for a, b in zip(toks, toks[1:]):
        if a not in ENTITY_ANCHOR_STEMS or b in ENTITY_ANCHOR_STEMS:
            continue
        if (b in GENERIC_STEMS or b in WEAK_STEMS or b in TIME_STEMS or b in HARDWARE_STEMS
                or b in ENTITY_FILLER_STEMS
                or is_version_noise(b) or not b.isalpha() or len(b) < 4 or (a, b) in ENTITY_ESTABLISHED):
            continue
        if df is not None and df_cap and df.get(b, 0) > df_cap:
            continue
        out.add(f"{a} {b}")
    return out


def human_entity_hit(cl: Cluster, records: list[dict], sim: Any, now: datetime, bot: str,
                     hours: float, window: timedelta | None = None,
                     df_frac: float = 0.04, df_min_cap: int = 20) -> str | None:
    """Skip a cluster when a HUMAN !android post names the same new product
    (anchored_entities) and was made no more than 'hours' before the story's
    first article, or any time since (also limited to 'window', the dedupe
    window).

    2026-12-14: bot post 49955994 "Meet the new Gemini agent" (blog.google,
    13:45 PST) went up 89 min after human post 49952605 "'Gemini agent' in the
    Gemini app is a new continuous chat..." (9to5Google). The headlines shared
    only "agent" as a rare stem (gemini is generic) and token cosine was
    0.2-0.4, so URL, Jaccard, rare stems and similarity all missed.

    Anchoring on the story start, not the poll time, keeps a late outlet
    article from reposting the story once the human post is 12 h old (in the
    168 h replay AA's "Google takes on ChatGPT Dots and Claude Duet with its
    free Gemini Agent" would otherwise have posted at 00:30 PST 12-15).
    Version noise never counts (Android 18, One UI 9.5 are not product names)."""
    if not hours or not records:
        return None
    df = getattr(sim, "df", None)
    n = int(getattr(sim, "n", 0) or 0)
    df_cap = max(df_min_cap, int(df_frac * n)) if df is not None else 0
    titles = _cluster_titles(cl)
    ents: set[str] = set()
    for t in titles:
        ents |= anchored_entities(t, df, df_cap)
    if not ents:
        return None
    me = (bot or "").lower()
    since = cl.first_published - timedelta(hours=hours)
    if window is not None:
        since = max(since, now - window)
    for r in records:
        by = (r.get("by") or "").lower()
        if not by or by == me or by.startswith(me + "("):
            continue
        when = _record_when(r)
        if not when or when < since or when > now:
            continue
        shared = ents & anchored_entities(r.get("title") or "", df, df_cap)
        if shared:
            return (f"already in !android (post {r.get('id')}): human post on {', '.join(sorted(shared))} "
                    f"({fmt(when)}), '{(r.get('title') or '')[:70]}' by {r.get('by')}")
    return None


def stale_source_hit(cl: Cluster, records: list[dict], now: datetime, window: timedelta) -> str | None:
    """Skip when the link we are about to post is a source one of our own posts
    already covered, but that post has left the dedupe window.

    The normal checks only see the last `dedupe_hours`. A cluster can still be
    published today yet point at an official page from days ago: the chosen
    link comes from OFFICIAL_INDEX or a cited primary page (any age), not from
    the cluster's own items. 2026-12-07: AndroidHeadlines + Android Central
    articles about Android 18 Beta 1 cited the developer.android.com post, the
    link was picked, and we reposted the story our 12-04 post (67 h earlier)
    had already covered. The retained record knows that link in its
    cluster_urls / norm_url / primary_links, so match the link against records
    older than the window. URL equality only: no fuzzy matching past 48 h.
    """
    if not cl.post_url:
        return None
    key = normalize_url(cl.post_url)
    if not key:
        return None
    cutoff = now - window
    for r in records:
        when = parse_dt(r.get("posted_at") or r.get("when") or "")
        if not when or when >= cutoff:
            continue  # inside the window: the normal checks already ran
        seen = {normalize_url(u) for u in (r.get("cluster_urls") or [])}
        seen |= {normalize_url(u) for u in (r.get("primary_links") or [])}
        seen.add(normalize_url(r.get("norm_url") or ""))
        seen.discard("")
        if key in seen:
            age_h = (now - when).total_seconds() / 3600
            return (f"duplicate source (this link was covered {age_h:.0f}h ago, outside the "
                    f"{window.total_seconds() / 3600:g}h window: '{(r.get('title') or '')[:70]}' "
                    f"by {r.get('by')} {fmt(when)})")
    return None


def in_quiet_hours(now: datetime, cfg: dict) -> bool:
    q = cfg["schedule"]["quiet_hours_pt"]
    h = now.astimezone(PT).hour
    start, end = int(q[0]), int(q[1])
    return start <= h < end if start < end else (h >= start or h < end)


# --------------------------------------------------------------------------
# Brand-community routing (flagged off by routes_enabled)
# --------------------------------------------------------------------------

COMPARISON_RE = re.compile(
    r"\b(?:vs\.?|versus|compared (?:to|with)|comparison)\b",
    re.I,
)


def routes_enabled(cfg: dict) -> bool:
    return bool(cfg.get("routes_enabled"))


def configured_routes(cfg: dict) -> list[dict]:
    """Enabled routes with defaults filled in. Disabled routes stay listed
    in config but are ignored here."""
    defaults = cfg.get("route_defaults") or {}
    out: list[dict] = []
    for raw in cfg.get("routes") or []:
        if not raw.get("enabled", defaults.get("enabled", True)):
            continue
        route = dict(defaults)
        route.update(raw)
        route["community"] = str(route.get("community") or route.get("id") or "")
        route["id"] = str(route.get("id") or route["community"])
        if route["community"]:
            out.append(route)
    return out


def _compile_route_patterns(route: dict, key: str) -> list[re.Pattern[str]]:
    return [re.compile(p, re.I) for p in (route.get(key) or [])]


def cluster_route_text(cl: Cluster) -> str:
    return " ".join(i.title or "" for i in cl.items)


def cluster_is_apple_only(cl: Cluster) -> bool:
    """True only when every item is Apple-only. A mixed Android/iOS headline
    is not enough, even if another item in the cluster is Apple-only."""
    return bool(cl.items) and all(is_apple_only_story(i.title) for i in cl.items)


def cluster_allowed_route_ids(cl: Cluster) -> set[str] | None:
    """None: any enabled route. A set: routes_only sources restrict the cluster."""
    restricted = [set(i.routes_only) for i in cl.items if i.routes_only]
    if not restricted:
        return None
    allowed = set.intersection(*restricted)
    return allowed


def route_matches_cluster(cl: Cluster, route: dict) -> bool:
    text = cluster_route_text(cl)
    # Apple is Apple-only stories only. Matching "iOS" or "macOS" is not
    # enough: "Claude's Android and iOS apps" must not land in !apple.
    if route.get("apple_only") or route.get("id") == "apple":
        return cluster_is_apple_only(cl)
    matchers = _compile_route_patterns(route, "match")
    if not matchers or not any(p.search(text) for p in matchers):
        return False
    excludes = _compile_route_patterns(route, "exclude")
    if any(p.search(text) for p in excludes):
        return False
    return True


def pick_route(cl: Cluster, routes: list[dict]) -> tuple[dict | None, str]:
    """Most specific matching route, or (None, why) when none or ambiguous."""
    if COMPARISON_RE.search(cluster_route_text(cl)):
        return None, "ambiguous comparison"
    if cluster_is_apple_only(cl):
        apple = next((r for r in routes if r.get("apple_only") or r["id"] == "apple"), None)
        if apple:
            return apple, "apple-only"
        return None, "apple-only but apple route disabled"
    matched = [r for r in routes if route_matches_cluster(cl, r)]
    if not matched:
        return None, "no matching route"
    pixel = [r for r in matched if r["id"] == "googlepixel"]
    if pixel:
        matched = [r for r in matched if r["id"] != "google"]
    best = max(int(r.get("specificity") or 0) for r in matched)
    top = [r for r in matched if int(r.get("specificity") or 0) == best]
    if len(top) > 1:
        names = ", ".join(sorted(r["id"] for r in top))
        return None, f"ambiguous routes ({names})"
    return top[0], f"matched {top[0]['id']}"


def route_adjusted_score(cl: Cluster, cfg: dict, route: dict) -> float:
    """Cluster score with the route's softer rumor penalty, if configured."""
    score = float(cl.score)
    if "rumor" not in cl.flags:
        return score
    sc = cfg["scoring"]
    default_pen = float(sc["penalties"]["rumor"]["points"])
    default_extra = float(sc.get("rumor_single_source_extra") or 0) if len(cl.outlets) <= 1 else 0.0
    route_pen = float(route["rumor_penalty"]) if route.get("rumor_penalty") is not None else default_pen
    if route.get("rumor_single_source_extra") is not None:
        route_extra = float(route["rumor_single_source_extra"]) if len(cl.outlets) <= 1 else 0.0
    else:
        route_extra = default_extra
    return round(score - default_pen - default_extra + route_pen + route_extra, 2)


def android_eligible(cl: Cluster, cfg: dict, fill_mode: bool) -> bool:
    """True when !android would consider posting this cluster (floor, relevance,
    hard exclude). Queued, dwelling, stale, and duplicate !android stories
    still count: they belong to !android and are never brand-routed."""
    if not any(i.relevant for i in cl.items):
        return False
    hard = [k for k in cl.flags if k in cfg["scoring"].get("hard_exclude", [])]
    if hard:
        return False
    min_score = float(cfg["scoring"]["post_min_score"])
    fill_min = float(cfg["scoring"].get("fill_min_score") or min_score)
    if cl.score < min_score and not (fill_mode and cl.score >= fill_min and not cl.flags):
        return False
    return True


def global_story_hit(cl: Cluster, records: list[dict], sim: Similarity, thr: float,
                     title_thr: float) -> str | None:
    """Skip a brand post when we already posted this story to any community."""
    hit = community_hit(cl, records, sim, thr, title_thr, community="*")
    if hit:
        return hit.replace("already in !* ", "already posted ")
    return dedupe_hit(cl, records, sim, thr, "we posted")


def apply_brand_routes(
    clusters: list[Cluster],
    to_post: list[Cluster],
    cfg: dict,
    state: dict,
    route_records: dict[str, list[dict]],
    now: datetime,
    sim: Similarity,
    visible: list[Item],
    resolve_primary: bool,
    fill_mode: bool,
) -> None:
    """Post sub-!android clusters to one brand community each. Mutates clusters
    and to_post. No-op when routes_enabled is false."""
    android_name = cfg.get("community") or "android"
    if not routes_enabled(cfg):
        return
    routes = configured_routes(cfg)
    if not routes:
        for cl in clusters:
            cl.route_decision = "no enabled routes"
        return
    sched = cfg["schedule"]
    clu = cfg["clustering"]
    dedupe_window = timedelta(hours=float(sched["dedupe_hours"]))
    dedupe_thr = float(clu.get("dedupe_threshold") or clu["threshold"])
    title_thr = float(clu.get("community_title_jaccard") or 0.8)
    retained = state.get("posted", [])
    our_recent = [p for p in retained if parse_dt(p["posted_at"]) >= now - dedupe_window]
    ua = cfg["user_agent"]
    posted_ids = {id(c) for c in to_post}
    cap_used: dict[str, int] = {}
    last_comm_post: dict[str, datetime] = {}
    posted_comm_this_poll: set[str] = set()
    default_max_age_h = float(sched.get("ordinary_max_age_hours") or 12)
    default_gap_min = float(sched.get("min_gap_minutes") or 90)
    for route in routes:
        comm = route["community"]
        cap_used[comm] = sum(
            1 for p in retained
            if counts_for_cap(p)
            and post_community(p, android_name) == comm
            and parse_dt(p["posted_at"]) > now - timedelta(hours=24)
        )
        times = [parse_dt(p["posted_at"]) for p in retained
                 if post_community(p, android_name) == comm and parse_dt(p.get("posted_at") or "")]
        if times:
            last_comm_post[comm] = max(times)

    candidates = sorted(clusters, key=lambda c: -c.score)
    for cl in candidates:
        if id(cl) in posted_ids or (cl.decision or "").startswith("POST"):
            cl.community = cl.community or android_name
            cl.route_decision = f"!{android_name} only (qualified)"
            continue
        if android_eligible(cl, cfg, fill_mode):
            cl.route_decision = f"!{android_name} only (qualified, not posted this poll)"
            continue
        hard = [k for k in cl.flags if k in cfg["scoring"].get("hard_exclude", [])]
        if hard:
            cl.route_decision = f"skip route: excluded ({', '.join(hard)})"
            continue
        allowed = cluster_allowed_route_ids(cl)
        routes_here = routes if allowed is None else [r for r in routes if r["id"] in allowed]
        if allowed is not None and not routes_here:
            cl.route_decision = "no brand route: source is limited to disabled routes"
            continue
        route, why = pick_route(cl, routes_here)
        if route is None:
            cl.route_decision = f"no brand route: {why}"
            continue
        comm = route["community"]
        rscore = route_adjusted_score(cl, cfg, route)
        cl.route_score = rscore
        floor = float(route.get("min_score") if route.get("min_score") is not None else 2.0)
        cap = int(route.get("daily_cap") if route.get("daily_cap") is not None else 3)
        max_age_h = float(route["max_age_hours"]) if route.get("max_age_hours") is not None else default_max_age_h
        gap_min = float(route["min_gap_minutes"]) if route.get("min_gap_minutes") is not None else default_gap_min
        fresh = now - cl.last_published
        if fresh > timedelta(hours=max_age_h):
            cl.route_decision = (f"!{comm}: stale (newest item {fresh.total_seconds()/3600:.1f}h "
                                 f"> {max_age_h:g}h)")
            continue
        if rscore < floor:
            cl.route_decision = f"!{comm}: score {rscore:g} < {floor:g} ({why})"
            continue
        if cap_used.get(comm, 0) >= cap:
            cl.route_decision = f"!{comm}: daily cap {cap}/24h reached"
            continue
        if comm in posted_comm_this_poll:
            cl.route_decision = f"!{comm}: one brand post per community per poll"
            continue
        last = last_comm_post.get(comm)
        if last and now - last < timedelta(minutes=gap_min):
            waited = int((now - last).total_seconds() // 60)
            cl.route_decision = f"!{comm}: min gap ({waited}m < {int(gap_min)}m)"
            continue
        pick_representative(cl, cfg, resolve_primary, ua, visible, route_link=True)
        if not cl.post_url:
            cl.route_decision = f"!{comm}: {no_link_reason(cl)}"
            continue
        comm_recs = route_records.get(comm) or []
        our_comm = [p for p in our_recent if post_community(p, android_name) == comm]
        retained_comm = [p for p in retained if post_community(p, android_name) == comm]
        hit = (community_hit(cl, comm_recs, sim, dedupe_thr, title_thr, community=comm)
               or dedupe_hit(cl, our_comm, sim, dedupe_thr, "we posted")
               or stale_source_hit(cl, retained_comm, now, dedupe_window)
               or global_story_hit(cl, our_recent, sim, dedupe_thr, title_thr))
        if hit:
            cl.route_decision = f"!{comm}: {hit}"
            continue
        cl.community = comm
        cl.skip = None
        cl.decision = f"POST !{comm} (route {route['id']}, score {rscore:g})"
        cl.route_decision = f"route {route['id']} -> !{comm} (score {rscore:g}, {why})"
        to_post.append(cl)
        posted_ids.add(id(cl))
        cap_used[comm] = cap_used.get(comm, 0) + 1
        posted_comm_this_poll.add(comm)
        last_comm_post[comm] = now
        our_recent.append(record_from_cluster(cl, now))


def decide(
    items: list[Item],
    cfg: dict,
    state: dict,
    lemmy_records: list[dict],
    now: datetime,
    sim: Similarity,
    resolve_primary: bool = True,
    route_records: dict[str, list[dict]] | None = None,
) -> tuple[list[Cluster], list[Cluster]]:
    """Return (to_post, all_clusters_considered). Mutates nothing."""
    sched = cfg["schedule"]
    clu = cfg["clustering"]
    lookback = timedelta(hours=float(sched["candidate_window_hours"]))
    visible = [i for i in items if i.published and now - lookback <= i.published <= now and i.title and i.norm_url]
    clusters = cluster_items(visible, sim, clu)
    for cl in clusters:
        score_cluster(cl, cfg, now)
    # state keeps own posts longer than dedupe_hours (state_retain_hours), but
    # every check except stale_source_hit only sees the dedupe window.
    # !android cap, gap, and topic fatigue only see !android posts, so a brand
    # post cannot change !android scheduling. URL/story dedupe also checks our
    # own posts in any community: a story already on a brand community does
    # not later go to !android unless it is BIG (then it is allowed and logged).
    dedupe_window = timedelta(hours=float(sched["dedupe_hours"]))
    android_name = cfg.get("community") or "android"
    all_retained = state.get("posted", [])
    retained = [p for p in all_retained if post_community(p, android_name) == android_name]
    posted = [p for p in retained if parse_dt(p["posted_at"]) >= now - dedupe_window]
    posted24 = [p for p in posted if counts_for_cap(p) and parse_dt(p["posted_at"]) > now - timedelta(hours=24)]
    last_post = max((parse_dt(p["posted_at"]) for p in posted), default=None)
    own_recent = [p for p in all_retained if parse_dt(p.get("posted_at") or "") >= now - dedupe_window]
    own_brand_recent = [p for p in own_recent if post_community(p, android_name) != android_name]
    own_brand_retained = [p for p in all_retained if post_community(p, android_name) != android_name]
    cap = int(sched["rolling_cap_24h"])
    hard_cap = cap + int(sched["big_overflow"])
    min_gap = timedelta(minutes=float(sched["min_gap_minutes"]))
    dwell = timedelta(minutes=float(sched["ordinary_min_dwell_minutes"]))
    dedupe_thr = float(clu.get("dedupe_threshold") or clu["threshold"])
    max_age_ord = timedelta(hours=float(sched["ordinary_max_age_hours"]))
    max_age_big = timedelta(hours=float(sched["big_max_age_hours"]))
    min_score = float(cfg["scoring"]["post_min_score"])
    title_thr = float(clu.get("community_title_jaccard") or 0.8)
    # 2026-12-15: human !android posts naming the same new product (human_entity_hit).
    human_ent_h = float(clu.get("human_entity_hours") or 0)
    bot_name = cfg.get("username") or "AndroidNews"

    def comm_hit(c: Cluster) -> str | None:
        return (community_hit(c, lemmy_records, sim, dedupe_thr, title_thr)
                or human_entity_hit(c, lemmy_records, sim, now, bot_name, human_ent_h, dedupe_window))

    # Topic fatigue: an ordinary story about a product we already posted about
    # in the last N hours loses points (keeps One UI beta day from becoming
    # five One UI posts). Big stories are exempt.
    fat_h = float(cfg["scoring"].get("topic_fatigue_hours") or 0)
    fat_pts = float(cfg["scoring"].get("topic_fatigue_points") or 0)
    if fat_h and fat_pts:
        recent_ents = [set(p.get("strong") or []) for p in posted
                       if parse_dt(p["posted_at"]) > now - timedelta(hours=fat_h)]
        for cl in clusters:
            if cl.big:
                continue
            ents = set().union(*(i.strong for i in cl.items))
            hits = sum(1 for r in recent_ents if ents & r)
            if hits:
                cl.score = round(cl.score + fat_pts * min(hits, 2), 2)
                cl.breakdown.append(f"topic_fatigue x{min(hits, 2)} {fat_pts * min(hits, 2):+g}")
                cl.fatigued = True
    # Fill mode: on a slow day, after `fill_after_hours` without any post,
    # clean single-source stories (score >= fill_min_score, no penalties) may post.
    fill_after = float(sched.get("fill_after_hours") or 0)
    fill_min = float(cfg["scoring"].get("fill_min_score") or min_score)
    fill_mode = bool(fill_after) and not in_quiet_hours(now, cfg) and (
        last_post is None or now - last_post >= timedelta(hours=fill_after))
    big_c, ord_c = [], []
    for cl in clusters:
        age = now - cl.first_published        # for the dwell time
        fresh = now - cl.last_published       # a story still being picked up stays fresh
        if not any(i.relevant for i in cl.items):
            cl.skip = "not Android-related"
            continue
        hit = comm_hit(cl) or \
            dedupe_hit(cl, posted, sim, dedupe_thr, "we posted")
        if hit:
            cl.skip = hit
            continue
        brand_hit = dedupe_hit(cl, own_brand_recent, sim, dedupe_thr, "we posted")
        if brand_hit:
            if cl.big:
                comm = next((post_community(p, android_name) for p in own_brand_recent
                             if dedupe_hit(cl, [p], sim, dedupe_thr, "we posted")), "")
                cl.brand_repost_why = (
                    f"already posted to !{comm or 'brand'}; allowed on !{android_name} because big"
                )
            else:
                cl.skip = brand_hit
                continue
        hard = [k for k in cl.flags if k in cfg["scoring"].get("hard_exclude", [])]
        if hard:
            cl.skip = f"excluded ({', '.join(hard)})"
            continue
        if cl.score < min_score and not (fill_mode and cl.score >= fill_min and not cl.flags):
            cl.skip = f"score {cl.score} < {min_score}" + (f" (fill mode needs {fill_min} and no penalties)" if fill_mode else "")
            continue
        if cl.big:
            if fresh > max_age_big:
                cl.skip = f"big but stale (newest item {fresh.total_seconds()/3600:.1f}h old)"
                continue
            big_c.append(cl)
        else:
            if fresh > max_age_ord:
                cl.skip = f"stale (newest item {fresh.total_seconds()/3600:.1f}h > {max_age_ord.total_seconds()/3600:g}h)"
                continue
            # 2+ independent outlets (owner-deduped, same count as scoring)
            # are already corroborated, so they post on this poll. A single
            # outlet still waits so another one can pick the story up.
            if len(cl.outlets) < 2 and age < dwell:
                cl.skip = f"dwell: waiting for corroboration ({int(age.total_seconds()//60)}m < {int(dwell.total_seconds()//60)}m)"
                continue
            ord_c.append(cl)

    to_post: list[Cluster] = []
    count = len(posted24)
    ua = cfg["user_agent"]
    def attached_link_hit(c: Cluster, records: list[dict] | None = None) -> str | None:
        """An attached primary original was not part of the cluster when the
        duplicate checks ran, so check its URL against our own recent posts."""
        if not c.attach_why:
            return None
        key = normalize_url(c.post_url)
        for r in (posted if records is None else records):
            if key in ({normalize_url(u) for u in (r.get("cluster_urls") or [])} | {normalize_url(r.get("norm_url") or "")}):
                return (f"duplicate url (we posted: '{(r.get('title') or '')[:70]}' by {r.get('by')} "
                        f"{fmt(parse_dt(r['when']))})")
        return None

    def brand_attached_or_stale(c: Cluster) -> str | None:
        """Brand-community URL hits for attached links and stale sources.
        BIG stories may still go to !android; ordinary ones may not."""
        hit = (attached_link_hit(c, own_brand_recent)
               or stale_source_hit(c, own_brand_retained, now, dedupe_window))
        if not hit:
            return None
        if c.big:
            if not c.brand_repost_why:
                comm = next((post_community(p, android_name) for p in own_brand_retained
                             if (c.attach_why and attached_link_hit(c, [p]))
                             or stale_source_hit(c, [p], now, dedupe_window)), "")
                c.brand_repost_why = (
                    f"already posted to !{comm or 'brand'}; allowed on !{android_name} because big"
                )
            return None
        return hit

    for cl in sorted(big_c, key=lambda c: -c.score):
        pick_representative(cl, cfg, resolve_primary, ua, visible)
        if not cl.post_url:
            cl.skip = no_link_reason(cl)
            continue
        hit = attached_link_hit(cl) or stale_source_hit(cl, retained, now, dedupe_window) or \
            comm_hit(cl) or brand_attached_or_stale(cl)
        if hit:
            cl.skip = hit
            continue
        if count >= hard_cap:
            cl.skip = f"BIG but hard cap {hard_cap}/24h reached"
            continue
        cl.decision = "POST (big)"
        if cl.brand_repost_why:
            cl.decision += f"; {cl.brand_repost_why}"
        cl.community = android_name
        to_post.append(cl)
        count += 1

    # Ordinary: one per poll at most, best ranked, gap + quiet hours + cap.
    # The last `reserved_high_priority_slots` of the rolling cap are held for
    # score >= high_priority_min_score or a privacy flag. Once that cap is
    # full, a story with cap_bypass_min_outlets independent outlets and that
    # same score may still post, up to the hard cap. A privacy-flagged story
    # with score >= privacy_overflow_min_score may also overflow, even from a
    # single outlet (2026-12-31: Meta Muse / Signal, score 6, sat at the cap
    # until it went stale). Multi-outlet bypass stories also skip min_gap.
    # Quiet hours, the hard cap, and one ordinary post per poll still apply
    # (and a big story posted this poll still blocks ordinary).
    # A story that does not qualify is skipped and the next queued story is
    # considered, so a lower-ranked bypass or high-priority story can still
    # take the open slot.
    # A bypass never posts past a higher-ranked queued story: see uses_bypass
    # below (Sleeper 2026-12-09). A higher-ranked story blocked only by the
    # cap takes that overflow slot when it can use reserved/overflow itself.
    def rank(c: Cluster) -> float:
        hours = (now - c.first_published).total_seconds() / 3600
        return c.score - float(sched["age_decay_per_hour"]) * hours

    reserved = int(sched.get("reserved_high_priority_slots") or 0)
    high_min = float(cfg["scoring"].get("high_priority_min_score") or 4)
    bypass_outlets = int(cfg["scoring"].get("cap_bypass_min_outlets") or 2)
    privacy_overflow_min = float(cfg["scoring"].get("privacy_overflow_min_score") or 5)
    open_general = max(cap - reserved, 0)

    # (c) Sleeper 2026-12-10: once topic_fatigue fired, a story needs
    # topic_fatigue_slot_min_score to take a reserved slot or an overflow
    # (rolling-cap bypass) slot.
    fat_slot_min = float(cfg["scoring"].get("topic_fatigue_slot_min_score") or 0)

    def fatigue_blocks_slot(c: Cluster) -> bool:
        return bool(fat_slot_min) and c.fatigued and c.score < fat_slot_min

    def high_priority(c: Cluster) -> bool:
        return (c.score >= high_min or "privacy" in c.flags) and not fatigue_blocks_slot(c)

    def cap_bypass(c: Cluster) -> bool:
        # The min-gap bypass is not an overflow slot: (c) only applies once the
        # rolling cap is full (see overflow_ok).
        return len(c.outlets) >= bypass_outlets and c.score >= high_min

    def privacy_overflow(c: Cluster) -> bool:
        # Reserved slots already accept any privacy flag. Overflow used to
        # require two outlets, so a single-outlet privacy story scoring 5+
        # could not take a slot once the rolling cap was full.
        return ("privacy" in c.flags and c.score >= privacy_overflow_min
                and not fatigue_blocks_slot(c))

    def overflow_ok(c: Cluster) -> bool:
        return (cap_bypass(c) or privacy_overflow(c)) and not fatigue_blocks_slot(c)

    def can_take_overflow_slot(c: Cluster) -> bool:
        # Once the cap is full, a bypass may yield to a higher-ranked story
        # that is high priority (score >= 4 or privacy) or that can overflow
        # on its own. Cap allocation for ordinary overflow stays overflow_ok.
        return high_priority(c) or overflow_ok(c)

    ord_c.sort(key=rank, reverse=True)
    quiet = in_quiet_hours(now, cfg)
    gap_block = bool(last_post and now - last_post < min_gap and not to_post)
    big_block = bool(to_post)
    posted_one = False

    def slot_notes(c: Cluster) -> list[str]:
        notes: list[str] = []
        if count >= cap:
            notes.append("cap bypass")
        elif count >= open_general and reserved:
            notes.append("reserved slot")
        if gap_block:
            notes.append("min gap bypass")
        return notes

    def postable(c: Cluster) -> bool:
        """The link and duplicate checks that run just before a post. Sets
        c.skip when they fail."""
        pick_representative(c, cfg, resolve_primary, ua, visible)
        if not c.post_url:
            c.skip = no_link_reason(c)
            return False
        hit = attached_link_hit(c) or stale_source_hit(c, retained, now, dedupe_window) or \
            comm_hit(c) or brand_attached_or_stale(c)
        if hit:
            c.skip = hit
            return False
        return True

    for idx, cl in enumerate(ord_c):
        rk = rank(cl)
        if posted_one:
            cl.skip = f"queued (rank {rk:.2f}): one ordinary post per poll"
            continue
        if quiet:
            cl.skip = f"queued (rank {rk:.2f}): quiet hours (PT)"
            continue
        if gap_block and not cap_bypass(cl):
            waited = int((now - last_post).total_seconds() // 60)
            need = int(min_gap.total_seconds() // 60)
            cl.skip = f"queued (rank {rk:.2f}): min gap ({waited}m < {need}m)"
            continue
        if big_block:
            cl.skip = f"queued (rank {rk:.2f}): a big story posted this poll"
            continue
        if count >= hard_cap:
            cl.skip = f"queued (rank {rk:.2f}): hard cap {hard_cap}/24h reached"
            continue
        if count >= cap:
            if not overflow_ok(cl):
                note = f"; topic_fatigue needs {fat_slot_min:g}" if fatigue_blocks_slot(cl) else ""
                cl.skip = f"queued (rank {rk:.2f}): rolling cap {cap}/24h reached{note}"
                continue
        elif count >= open_general:
            if not high_priority(cl):
                note = f"; topic_fatigue needs {fat_slot_min:g}" if fatigue_blocks_slot(cl) else ""
                cl.skip = (f"queued (rank {rk:.2f}): reserved high-priority slots "
                           f"({reserved} of {cap}){note}")
                continue
        # A bypass (min gap or the rolling cap) must never post past a
        # higher-ranked queued story. If cl only gets through on a bypass,
        # the best-ranked story that was held back by the gap or the cap
        # (and could take that slot: high priority or overflow-eligible once
        # the cap is full) takes the slot instead. Sorted order, so the first
        # hit is the top. Sleeper 2026-12-09: GrapheneOS Messaging (score 6,
        # rank 5.2) sat queued while two lower-ranked stories bypassed the
        # cap and gap. 2026-12-31: a single-outlet privacy 6.0 story blocked
        # only by the cap must take the slot ahead of a lower-ranked bypass.
        uses_bypass = (cap_bypass(cl) or privacy_overflow(cl)) and (count >= cap or gap_block)
        if uses_bypass:
            took = False
            for earlier in ord_c[:idx]:
                if not (earlier.skip or "").startswith("queued (rank"):
                    continue
                if count >= cap:
                    if not can_take_overflow_slot(earlier):
                        continue
                elif count >= open_general and not high_priority(earlier):
                    continue
                earlier.skip = None
                if postable(earlier):
                    notes = slot_notes(earlier) + [f"bypass slot over {cl.cid}"]
                    earlier.decision = f"POST (ordinary, rank {rank(earlier):.2f}, {', '.join(notes)})"
                    earlier.community = android_name
                    to_post.append(earlier)
                    cl.skip = (f"queued (rank {rk:.2f}): bypass slot went to higher-ranked "
                               f"{earlier.cid} (rank {rank(earlier):.2f})")
                    posted_one = took = True
                    break
                # Its link or duplicate check failed (skip now says why).
                # Try the next-best held-back story.
            if took:
                continue
        if not postable(cl):
            continue
        notes = slot_notes(cl)
        note = (", " + ", ".join(notes)) if notes else ""
        cl.decision = f"POST (ordinary, rank {rk:.2f}{note})"
        cl.community = android_name
        to_post.append(cl)
        posted_one = True
    for cl in to_post:
        if not cl.community:
            cl.community = android_name
    apply_brand_routes(
        clusters, to_post, cfg, {"posted": all_retained}, route_records or {},
        now, sim, visible, resolve_primary, fill_mode,
    )
    return to_post, clusters


# --------------------------------------------------------------------------
# Reporting
# --------------------------------------------------------------------------


def describe(cl: Cluster) -> str:
    lines = [f"[{cl.cid}] score {cl.score:g}{' BIG' if cl.big else ''}  outlets={','.join(cl.outlets) or '-'}"
             f"{' +official' if cl.official else ''}  first={fmt(cl.first_published)}",
             f"    why: {'; '.join(cl.breakdown)}"]
    if cl.merge_why:
        lines.insert(2, f"    {cl.merge_why}")
    if cl.decision:
        lines.append(f"    -> {cl.decision}: {cl.post_title}")
        lines.append(f"       {cl.post_url}")
        if cl.attach_why:
            lines.append(f"       link: {cl.attach_why}")
        if cl.link_why:
            lines.append(f"       link: {cl.link_why}")
        if cl.brand_repost_why:
            lines.append(f"       {cl.brand_repost_why}")
    else:
        lines.append(f"    skip: {cl.skip}")
    if cl.route_decision:
        lines.append(f"    route: {cl.route_decision}")
    for i in sorted(cl.items, key=lambda x: x.published):
        lines.append(f"    - {fmt(i.published)} [{i.source_id}] {i.title[:110]}")
    return "\n".join(lines)


DROP_TITLE_CHARS = 100
DROP_REASON_CHARS = 120


def _dedupe_skip(skip: str) -> bool:
    """True when the skip came from community_hit, dedupe_hit, or stale_source_hit."""
    return (
        skip.startswith("already in")
        or skip.startswith("duplicate")
        or skip.startswith("same story")
    )


def is_drop(cl: Cluster) -> bool:
    """A cluster that was considered and will not post, for a reason that is
    final for this poll. "queued ..." and "dwell ..." are holds (the story may
    still post), so they are not drops; the considered: list shows them."""
    skip = cl.skip or ""
    return bool(skip) and not cl.decision and not skip.startswith(("queued", "dwell"))


def drop_key(cl: Cluster) -> str:
    """Stable id of one drop: the cluster's article URLs plus the kind of
    reason (digits stripped, so "stale (13.2h > 12h)" stays one key). A new
    article joining the cluster, or a new reason, logs the cluster again."""
    kind = re.sub(r"-?[\d.]+", "#", (cl.skip or "").split("(")[0].split(":")[0])[:40]
    urls = "|".join(sorted(i.norm_url for i in cl.items))
    return hashlib.sha1(f"{urls}#{kind}".encode()).hexdigest()[:16]


def describe_drop(cl: Cluster) -> str:
    """One line: [cluster] score outlets | reason | headline (+N more).
    Score-floor drops also carry the score breakdown, so an audit can see
    which penalty took the story under the floor."""
    outlets = ",".join(cl.outlets)
    if cl.official:
        outlets = f"{outlets}+official" if outlets else "official"
    outlets = outlets or "-"
    first = min(cl.items, key=lambda i: i.published or datetime.max.replace(tzinfo=timezone.utc))
    title = first.title.replace("\n", " ")[:DROP_TITLE_CHARS]
    more = f" (+{len(cl.items) - 1} more)" if len(cl.items) > 1 else ""
    reason = (cl.skip or "").replace("\n", " ")
    if reason.startswith("score ") and cl.breakdown:
        reason += " [" + "; ".join(cl.breakdown) + "]"
    if cl.route_decision:
        reason = f"{reason} | {cl.route_decision}" if reason else cl.route_decision
    return f"  [{cl.cid}] {cl.score:g} {outlets} | {reason[:DROP_REASON_CHARS]} | {title}{more}"


def load_drop_seen(path: Path, now: datetime, keep_hours: float) -> dict[str, str]:
    """drops-seen.json: drop key -> ISO time first logged. Missing or unreadable
    means empty (the worst case is one repeated batch of drop lines)."""
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    cutoff = now - timedelta(hours=keep_hours)
    return {k: v for k, v in (raw if isinstance(raw, dict) else {}).items()
            if isinstance(v, str) and (parse_dt(v) or now) >= cutoff}


def save_drop_seen(path: Path, seen: dict[str, str]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(seen, sort_keys=True))
    tmp.replace(path)


def print_poll(now: datetime, health: list[dict], clusters: list[Cluster], to_post: list[Cluster],
               state: dict, dry: bool, verbose: bool, min_score: float = 3.0,
               drop_seen: dict[str, str] | None = None) -> int:
    """Print the poll report. Returns the number of drop lines printed.

    Every considered cluster that is neither posted nor held appears once, as
    one line under dropped: (or, for BIG clusters and in -v mode, in
    considered: with its full breakdown). With drop_seen (live runs) a drop
    is logged only the first time: the same cluster is skipped on every poll
    for up to 30 h and would otherwise repeat. Without it (dry runs) every
    drop is printed. min_score is kept for call compatibility."""
    print(f"AndroidNews v2 — {'DRY RUN' if dry else 'POST'}  now={fmt2(now)}")
    bad = [h for h in health if h["status"] != "ok"]
    print(f"feeds: {len(health)} ({len(health) - len(bad)} ok)" + "".join(f"\n  ! {h['id']}: {h['status']}" for h in bad))
    p24 = [p for p in state.get("posted", []) if parse_dt(p["posted_at"]) > now - timedelta(hours=24)]
    android_24 = [p for p in p24 if post_community(p) == "android"]
    v2_24 = [p for p in android_24 if counts_for_cap(p)]
    print(f"rolling 24h posts: {len(v2_24)}" + (f" (+{len(android_24) - len(v2_24)} v1, not counted toward cap)" if len(android_24) > len(v2_24) else ""))
    brand_24 = [p for p in p24 if counts_for_cap(p) and post_community(p) != "android"]
    if brand_24:
        by_c = Counter(post_community(p) for p in brand_24)
        print("rolling 24h brand posts: " + ", ".join(f"!{c} {n}" for c, n in sorted(by_c.items())))
    print(f"clusters: {len(clusters)}  to post: {len(to_post)}")
    for cl in to_post:
        print(describe(cl))
    shown = [c for c in clusters if c not in to_post and (verbose or (c.skip and (
        c.skip.startswith("queued") or c.skip.startswith("dwell") or "BIG" in c.skip or c.big)))]
    printed = sorted(shown, key=lambda c: -c.score)[: (999 if verbose else 15)]
    if printed:
        print("considered:")
        for cl in printed:
            print(describe(cl))
    drops = [c for c in clusters if c not in to_post and c not in printed and is_drop(c)]
    fresh: list[Cluster] = []
    for cl in sorted(drops, key=lambda c: -c.score):
        if drop_seen is not None:
            key = drop_key(cl)
            if key in drop_seen:
                continue
            drop_seen[key] = now.isoformat()
        fresh.append(cl)
    if fresh:
        print(f"dropped ({len(fresh)} new):" if drop_seen is not None else f"dropped ({len(fresh)}):")
        for cl in fresh:
            print(describe_drop(cl))
    return len(fresh)


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------


def prepare(items: list[Item], cfg: dict) -> Similarity:
    set_synonyms(cfg.get("synonyms"))
    for it in items:  # recompute tokens/entities with synonyms applied
        it.toks = tokens(it.title)
        it.strong, it.weak = entities(it.title)
    OFFICIAL_INDEX.clear()
    OFFICIAL_INDEX.update({it.norm_url: it for it in items if it.official})
    clf = Classifier(cfg)
    for it in items:
        clf.classify(it)
    drop_boilerplate_links(items)
    sim = Similarity(items, cfg["clustering"])
    SIM_REF[:] = [sim]
    return sim


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="AndroidNews v2 poster for lemdro.id")
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    ap.add_argument("--state", default=None)
    ap.add_argument("--post", action="store_true", help="Actually post (needs $ANDROIDNEWS_PASSWORD)")
    ap.add_argument("--verbose", "-v", action="store_true", help="Show every cluster and why")
    ap.add_argument("--feed-cache", default=None, help="Save raw feeds here (and read them with --offline)")
    ap.add_argument("--offline", action="store_true", help="Read feeds from --feed-cache instead of fetching")
    ap.add_argument("--lemmy-ua", default=None, help="Override User-Agent for Lemmy reads")
    ap.add_argument("--no-resolve-primary", action="store_true", help="Do not fetch cited primary pages for titles")
    args = ap.parse_args(argv)

    dry = not args.post
    cfg_path = Path(args.config).expanduser()
    cfg = yaml.safe_load(cfg_path.read_text())
    state_path = Path(args.state) if args.state else cfg_path.parent / (cfg.get("state_file") or "state-v2.json")
    now = datetime.now(timezone.utc)

    items, health = collect_items(cfg, now, Path(args.feed_cache) if args.feed_cache else None, args.offline)
    sim = prepare(items, cfg)
    state = load_state(state_path)
    prune_state(state, now, max(float(cfg["schedule"]["dedupe_hours"]),
                                float(cfg["schedule"].get("state_retain_hours") or 0)))

    community = cfg.get("community") or "android"
    lemmy = Lemmy(cfg["api_base"], args.lemmy_ua or cfg["user_agent"])
    try:
        recs = lemmy_post_records(lemmy.recent_posts(community, float(cfg["schedule"]["dedupe_hours"])))
    except Exception as exc:  # noqa: BLE001
        # Without the community check we could repost a human's link. Fail closed.
        print(f"Cannot read !{community} for dedupe ({exc}); not posting this poll.", file=sys.stderr)
        return 1

    route_records: dict[str, list[dict]] = {}
    blocked_routes: set[str] = set()
    if routes_enabled(cfg):
        for route in configured_routes(cfg):
            comm = route["community"]
            if comm == community or comm in route_records or comm in blocked_routes:
                continue
            try:
                route_records[comm] = lemmy_post_records(
                    lemmy.recent_posts(comm, float(cfg["schedule"]["dedupe_hours"])))
            except Exception as exc:  # noqa: BLE001
                # Fail closed for this community only; !android still posts.
                print(f"Cannot read !{comm} for dedupe ({exc}); skipping that route this poll.",
                      file=sys.stderr)
                blocked_routes.add(comm)

    # Our own account's posts on !android are added to state even if missing
    # from it (v1 cutover, lost state file): always for dedupe and the gap, and
    # for the rolling cap only if made after v2 went live (schedule.v2_live_at).
    me = (cfg.get("username") or "AndroidNews").lower()
    known = {p.get("norm_url") for p in state.get("posted", [])}
    v2_live = parse_dt(str(cfg["schedule"].get("v2_live_at") or "")) or datetime.min.replace(tzinfo=timezone.utc)
    for r in recs:
        if r["by"].lower() == me and r["norm_url"] not in known:
            src = "v2" if parse_dt(r["when"]) >= v2_live else "v1"
            state.setdefault("posted", []).append(dict(r, posted_at=r["when"], cluster_urls=[r["norm_url"]], source=src))
    to_post, clusters = decide(items, cfg, state, recs, now, sim,
                               resolve_primary=not args.no_resolve_primary,
                               route_records=route_records)
    if blocked_routes:
        kept: list[Cluster] = []
        for cl in to_post:
            if (cl.community or community) in blocked_routes:
                cl.decision = ""
                cl.skip = f"cannot read !{cl.community} for dedupe"
                cl.route_decision = cl.skip
                continue
            kept.append(cl)
        to_post = kept
    # Live runs log each drop once (drops-seen.json beside the state file);
    # dry runs have no memory and print every drop.
    dl = cfg.get("drop_log") or {}
    seen_path = state_path.parent / (dl.get("seen_file") or "drops-seen.json")
    seen = None if dry else load_drop_seen(seen_path, now, float(dl.get("keep_hours") or 72))
    n_drops = print_poll(now, health, clusters, to_post, state, dry, args.verbose,
                         min_score=float(cfg["scoring"]["post_min_score"]), drop_seen=seen)
    if seen is not None and n_drops:
        try:
            save_drop_seen(seen_path, seen)
        except OSError as exc:  # never block a post over the log's memory
            print(f"! could not save {seen_path.name}: {exc}", file=sys.stderr)
    if dry or not to_post:
        return 0

    pw = os.environ.get(cfg.get("password_env") or "ANDROIDNEWS_PASSWORD")
    if not pw:
        print("Refusing to post: password env var is not set", file=sys.stderr)
        return 2
    lemmy.user_agent = cfg["user_agent"]
    lemmy.login(cfg.get("username") or "AndroidNews", pw)
    cid_for: dict[str, int] = {}
    errors = 0
    for cl in to_post:
        target = cl.community or community
        try:
            if target not in cid_for:
                cid_for[target] = lemmy.community_id(target)
            lemmy.create_post(cid_for[target], cl.post_title, cl.post_url,
                              custom_thumbnail=cluster_thumbnail(cl) or None)
        except Exception as exc:  # noqa: BLE001
            print(f"Failed to post {cl.post_url}: {exc}", file=sys.stderr)
            errors += 1
            continue
        score_note = cl.route_score if cl.route_score is not None else cl.score
        print(f"Posted to !{target}: {cl.post_title}  (score {score_note}{', big' if cl.big else ''})")
        state.setdefault("posted", []).append(record_from_cluster(cl, now))
        save_state(state_path, state)
    save_state(state_path, state)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
