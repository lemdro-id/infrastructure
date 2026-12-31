#!/usr/bin/env python3
"""Unit tests for AndroidNews v2. Not installed by the Ansible role."""

from __future__ import annotations

import io
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

import poster

ROOT = Path(__file__).resolve().parent
CFG_PATH = ROOT / "config.yaml"
TASKS_PATH = ROOT.parents[1] / "tasks" / "main.yml"

HUMAN_ADDRESS = (
    "Google Play Will Force Solo App Developers to Publish Their Home "
    "Addresses Worldwide in 2027"
)
ENGADGET_ADDRESS = "Google will soon share Android developers' addresses publicly"
NINE_TO_FIVE_ADDRESS = (
    "Android app developers will have to publicly post address, phone number in 2027"
)
HUAWEI_A = "Jury reaches a trade-secrets verdict against Huawei"
HUAWEI_B = "Huawei trade secrets verdict orders the company to pay"
SAMSUNG_A = "Samsung is building a private AI cloud"
SAMSUNG_B = "Samsung private cloud will power Galaxy AI features"
S26_DEAL = "Samsung Galaxy S26 Ultra deal cuts the price"
S27_NEWS = "Galaxy S27 Ultra leak shows a new camera"
S26_HERE = "Samsung Galaxy S26 Ultra is here"
S27_HERE = "Samsung Galaxy S27 Ultra is here"


class ZeroSim:
    def score(self, a, b):
        return 0.0, "tok=0.00"


class HighSim:
    def score(self, a, b):
        return 0.91, "tok=0.91"


class PosterTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = yaml.safe_load(CFG_PATH.read_text())
        # Baseline tests cover !android alone; BrandRouteTests enables routing.
        self.cfg["routes_enabled"] = False
        poster.set_synonyms(self.cfg.get("synonyms"))
        self.now = datetime(2026, 11, 27, 10, 0, tzinfo=poster.PT).astimezone(timezone.utc)
        self.quiet = datetime(2026, 11, 27, 2, 0, tzinfo=poster.PT).astimezone(timezone.utc)
        self.clf = poster.Classifier(self.cfg)
        self._n = 0

    def item(self, title: str, outlet: str = "9to5", published: datetime | None = None,
             url: str | None = None) -> poster.Item:
        self._n += 1
        src = {
            "id": f"{outlet}-{self._n}",
            "name": outlet,
            "outlet": outlet,
            "official": False,
            "role": "post",
            "priority": 2,
        }
        it = poster.make_item(
            src, title, url or f"https://example.com/{outlet}/{self._n}",
            published or (self.now - timedelta(hours=4)),
        )
        self.clf.classify(it)
        return it

    def cluster(self, items: list[poster.Item]) -> poster.Cluster:
        cl = poster.Cluster(items=items)
        poster.score_cluster(cl, self.cfg, self.now)
        return cl

    def record(self, title: str, by: str = "Mustachius_Grumpius", post_id: int = 1,
               url: str = "https://discuss.example/post/1") -> dict:
        return {
            "id": post_id,
            "title": title,
            "norm_url": url,
            "cluster_urls": [url],
            "toks": poster.tokens(title),
            "strong": [],
            "weak": [],
            "evs": [],
            "primary_links": [],
            "when": self.now.isoformat(),
            "by": by,
        }

    def v2_posts(self, n: int, hours_ago: float = 3, now: datetime | None = None) -> list[dict]:
        when = (now or self.now) - timedelta(hours=hours_ago)
        posts = []
        for i in range(n):
            url = f"https://example.com/posted/{hours_ago}-{i}"
            posts.append({
                "title": f"Ocean bulletin {i}",
                "url": url,
                "norm_url": url,
                "cluster_urls": [url],
                "toks": ["ocean", "bulletin", str(i)],
                "strong": [],
                "weak": [],
                "evs": [],
                "primary_links": [],
                "posted_at": when.isoformat(),
                "when": when.isoformat(),
                "by": "AndroidNews(v2)",
                "source": "v2",
            })
        return posts

    def poll(self, items: list[poster.Item], posted: list[dict] | None = None,
             now: datetime | None = None, lemmy: list[dict] | None = None):
        now = now or self.now
        sim = poster.prepare(items, self.cfg)
        state = {"version": 2, "posted": posted or [], "first_seen": {}}
        return poster.decide(items, self.cfg, state, lemmy or [], now, sim, resolve_primary=False)

    def explain(self, clusters, to_post) -> str:
        lines = [f"to_post={len(to_post)}"]
        for cl in clusters:
            title = cl.items[0].title[:70]
            lines.append(
                f"  score={cl.score} outlets={cl.outlets} flags={sorted(cl.flags)} "
                f"decision={cl.decision!r} skip={cl.skip!r} community={cl.community!r} "
                f"route={cl.route_decision!r} :: {title}"
            )
        return "\n".join(lines)


class RareStemTests(PosterTestCase):
    def test_generic_product_words_are_not_rare(self) -> None:
        for word in ("galaxy", "ultra", "pixel", "android", "google", "samsung",
                     "phone", "app", "update"):
            self.assertEqual(poster.rare_stems(word), set(), word)

    def test_c116_developer_address_vs_post_49105683(self) -> None:
        # Old URL/Jaccard/sim checks missed this human post. Rare stems catch it.
        self.assertLess(poster.title_jaccard(HUMAN_ADDRESS, ENGADGET_ADDRESS), 0.4)
        self.assertLess(poster.title_jaccard(HUMAN_ADDRESS, NINE_TO_FIVE_ADDRESS), 0.4)
        self.assertAlmostEqual(poster.title_jaccard(HUMAN_ADDRESS, ENGADGET_ADDRESS), 0.21, places=2)
        self.assertAlmostEqual(poster.title_jaccard(HUMAN_ADDRESS, NINE_TO_FIVE_ADDRESS), 0.27, places=2)

        for other in (ENGADGET_ADDRESS, NINE_TO_FIVE_ADDRESS):
            shared = poster.rare_stem_overlap(HUMAN_ADDRESS, other)
            self.assertIn("developer", shared)
            self.assertIn("address", shared)

        cl = poster.Cluster(items=[
            self.item(ENGADGET_ADDRESS, "yahoo", url="https://engadget.example/devs"),
            self.item(NINE_TO_FIVE_ADDRESS, "9to5", url="https://9to5.example/devs"),
        ])
        human = self.record(HUMAN_ADDRESS, by="Mustachius_Grumpius", post_id=49105683,
                            url="https://lemdro.example/post/49105683")
        hit = poster.community_hit(cl, [human], ZeroSim(), 0.5, 0.8)
        self.assertIn("49105683", hit)
        self.assertIn("rare stems", hit)
        self.assertIn("developer", hit)
        self.assertIn("address", hit)
        self.assertIn("Mustachius_Grumpius", hit)
        self.assertNotIn("same link", hit)

        bot = self.record(HUMAN_ADDRESS, by="AndroidNews", post_id=49109999,
                          url="https://lemdro.example/post/49109999")
        bot_hit = poster.community_hit(cl, [bot], ZeroSim(), 0.5, 0.8)
        self.assertIn("rare stems", bot_hit)
        self.assertIn("AndroidNews", bot_hit)

        to_post, clusters = self.poll(
            cl.items, lemmy=[human],
        )
        self.assertEqual(to_post, [])
        self.assertTrue(any(c.skip and "49105683" in c.skip for c in clusters),
                        self.explain(clusters, to_post))

    def test_huawei_trade_secrets_and_samsung_private_cloud_self_dups(self) -> None:
        huawei = poster.rare_stem_overlap(HUAWEI_A, HUAWEI_B)
        self.assertIn("trad", huawei)
        self.assertIn("secret", huawei)
        samsung = poster.rare_stem_overlap(SAMSUNG_A, SAMSUNG_B)
        self.assertIn("privat", samsung)
        self.assertIn("cloud", samsung)

        posted = self.record(HUAWEI_A, by="AndroidNews(v2)",
                             url="https://news.example/huawei-a")
        incoming = poster.Cluster(items=[
            self.item(HUAWEI_B, "authority-media", url="https://news.example/huawei-b"),
        ])
        hit = poster.dedupe_hit(incoming, [posted], ZeroSim(), 0.5, "we posted")
        self.assertIn("rare stems", hit)
        self.assertIn("trad", hit)
        self.assertIn("secret", hit)

        posted = self.record(SAMSUNG_A, by="AndroidNews(v2)",
                             url="https://news.example/samsung-a")
        incoming = poster.Cluster(items=[
            self.item(SAMSUNG_B, "yahoo", url="https://news.example/samsung-b"),
        ])
        hit = poster.dedupe_hit(incoming, [posted], ZeroSim(), 0.5, "we posted")
        self.assertIn("rare stems", hit)
        self.assertIn("privat", hit)
        self.assertIn("cloud", hit)

    def test_s26_ultra_does_not_collapse_into_s27_ultra(self) -> None:
        self.assertEqual(poster.rare_stem_overlap(S26_DEAL, S27_NEWS), set())
        self.assertEqual(poster.rare_stem_overlap(S26_HERE, S27_HERE), set())
        cl = poster.Cluster(items=[self.item(S26_DEAL, "9to5", url="https://news.example/s26")])
        rec = self.record(S27_NEWS, url="https://news.example/s27")
        self.assertIsNone(poster.community_hit(cl, [rec], ZeroSim(), 0.5, 0.8))
        self.assertIsNone(poster.dedupe_hit(cl, [rec], ZeroSim(), 0.5, "we posted"))

    def test_rare_stem_count_rules(self) -> None:
        # 2 stems shorter than 5 do not match. 3 short stems do. 2 with one
        # stem of 5+ do. A single long stem does not.
        self.assertEqual(poster.rare_stem_overlap("Zinc neon wafer", "Zinc neon board"), set())
        self.assertEqual(
            poster.rare_stem_overlap("Zinc neon mica wafer", "Zinc neon mica board"),
            {"zinc", "neon", "mica"},
        )
        self.assertEqual(
            poster.rare_stem_overlap("Quark meson result", "Quark meson finding"),
            {"quark", "meson"},
        )
        self.assertEqual(
            poster.rare_stem_overlap("Quark result today", "Quark finding today"),
            set(),
        )

    def test_older_url_and_jaccard_checks_still_win(self) -> None:
        cl = poster.Cluster(items=[
            self.item("Zinc wafer spotted", "9to5", url="https://news.example/same"),
        ])
        same_link = self.record("Totally different headline about quark",
                                url="https://news.example/same")
        hit = poster.community_hit(cl, [same_link], ZeroSim(), 0.5, 0.8)
        self.assertIn("same link", hit)

        near = "Samsung launches Android 17 support for foldable phones today"
        cl = poster.Cluster(items=[self.item(near, "9to5", url="https://news.example/a")])
        copied = self.record(near + " extra", url="https://news.example/b")
        self.assertGreaterEqual(poster.title_jaccard(near, copied["title"]), 0.8)
        hit = poster.community_hit(cl, [copied], ZeroSim(), 0.5, 0.8)
        self.assertIn("title match", hit)

        cl = poster.Cluster(items=[self.item("Zinc wafer spotted", "9to5",
                                             url="https://news.example/c")])
        other = self.record("Opal board spotted", url="https://news.example/d")
        self.assertEqual(poster.rare_stem_overlap(cl.items[0].title, other["title"]), set())
        hit = poster.community_hit(cl, [other], HighSim(), 0.5, 0.8)
        self.assertIn("same story sim", hit)


# Live titles from the 2026-12-03 false-dedupe: the GrapheneOS Pixel 11
# security story clustered with an unrelated delivery story, then the
# combined cluster was skipped as already in !android against the HiLight
# LED post on rare stems "11, important".
GRAPHENEOS_PIXEL11 = (
    "Pixel 11 gains the missing security feature that held back GrapheneOS support"
)
PIXEL11_DELIVERY = "Your Pixel 11 delivery might be missing its most important part"
HILIGHT_LED = (
    "Google Pixel 11 Pro's HiLight HiLight LED can now light up for important messages"
)
HILIGHT_AA = (
    "Pixel 11 Pro owners get Priority notifications with HiLight support in latest Android 17 beta"
)
HILIGHT_DL = "Pixel 11 Pro HiLight is Getting This New Feature Soon"
GRAPHENEOS_PIXEL11_OTHER = (
    "GrapheneOS support is coming to Pixel 11 after it gains a key security feature"
)
HILIGHT_POST_ID = 49352894


class Pixel11FalseDedupeTests(PosterTestCase):
    """c124 / post 49352894, 2026-12-03: number + generic-word false dedupe."""

    def _pixel_corpus(self) -> list[poster.Item]:
        # Includes the S27 "miss out" headline that bumped residual cosine
        # for "miss" over resid_min in the live 03:30 PT run.
        now = self.now
        rows = [
            (GRAPHENEOS_PIXEL11, "authority-media", 8.4),
            (PIXEL11_DELIVERY, "valnet", 4.0),
            (HILIGHT_LED, "valnet", 28.0),
            (HILIGHT_AA, "authority-media", 33.0),
            (HILIGHT_DL, "droidlife", 23.0),
            ("Samsung rolls out One UI 9.5 Beta 2 for Galaxy S26 series", "authority-media", 30.0),
            ("Google announces Gemini 4 Live to power Gemini Live, Android XR, & more", "9to5", 21.0),
            ("OpenAI expands ChatGPT Dots to Europe as new capabilities arrive", "9to5", 24.0),
            ("Google Calculator 10.0 starts rolling out currency & unit conversions on Android", "9to5", 20.0),
            ("Samsung's Galaxy S27 might miss out on the Ultra's bold new feature", "valnet", 8.0),
            ("Carrier-locked Galaxy A25 5G models are now getting Android 17-based One UI 9 in the US", "authority-media", 7.0),
            ("nubia S3 unveiled with a 120Hz screen and 50MP camera", "gsmarena", 5.0),
        ]
        items = []
        for title, outlet, hours in rows:
            items.append(self.item(title, outlet, published=now - timedelta(hours=hours),
                                   url=f"https://news.example/{outlet}/{hours}"))
        return items

    def test_rare_stems_do_not_match_on_eleven_plus_generic_words(self) -> None:
        self.assertEqual(poster.rare_stem_overlap(GRAPHENEOS_PIXEL11, PIXEL11_DELIVERY), set())
        self.assertEqual(poster.rare_stem_overlap(GRAPHENEOS_PIXEL11, HILIGHT_LED), set())
        self.assertEqual(poster.rare_stem_overlap(PIXEL11_DELIVERY, HILIGHT_LED), set())
        # "support"+"11" against the other HiLight headline is the same class of miss.
        self.assertEqual(poster.rare_stem_overlap(GRAPHENEOS_PIXEL11, HILIGHT_AA), set())
        self.assertNotIn("important", poster.rare_stems(PIXEL11_DELIVERY))
        self.assertNotIn("miss", poster.rare_stems(GRAPHENEOS_PIXEL11))
        self.assertNotIn("part", poster.rare_stems(PIXEL11_DELIVERY))

    def test_number_plus_distinctive_word_still_matches(self) -> None:
        # A bare number plus a generic leftover does not match.
        self.assertEqual(
            poster.rare_stem_overlap(
                "Your Pixel 11 delivery might be missing its most important part",
                "Pixel 11 update adds an important missing part",
            ),
            set(),
        )
        # A distinctive word plus a number still matches (same HiLight story).
        self.assertEqual(
            poster.rare_stem_overlap(HILIGHT_LED, HILIGHT_DL),
            {"11", "hilight"},
        )
        # 3 rare stems may still include a version number (One UI 9.5 / S26).
        self.assertEqual(
            poster.rare_stem_overlap(
                "Samsung rolls out One UI 9.5 Beta 2 for Galaxy S26 series",
                "Galaxy S26 series receives second One UI 9.5 beta update",
            ),
            {"9.5", "beta", "s26"},
        )

    def test_grapheneos_does_not_cluster_with_delivery(self) -> None:
        items = self._pixel_corpus()
        sim = poster.prepare(items, self.cfg)
        g = next(it for it in items if it.title == GRAPHENEOS_PIXEL11)
        d = next(it for it in items if it.title == PIXEL11_DELIVERY)
        s, why = sim.score(g, d)
        self.assertIn("guard(same-product,different-story)", why, why)
        self.assertLess(s, self.cfg["clustering"]["threshold"], f"{s:.3f} {why}")
        self.assertIsNone(poster._pair_merge_why(
            g, d, timedelta(hours=float(self.cfg["clustering"]["window_hours"])), sim))

        clusters = poster.cluster_items(items, sim, self.cfg["clustering"])
        g_cl = [cl for cl in clusters if any(it.title == GRAPHENEOS_PIXEL11 for it in cl.items)]
        d_cl = [cl for cl in clusters if any(it.title == PIXEL11_DELIVERY for it in cl.items)]
        self.assertEqual(len(g_cl), 1)
        self.assertEqual(len(d_cl), 1)
        self.assertIsNot(g_cl[0], d_cl[0], "GrapheneOS clustered with the delivery story")
        self.assertEqual([it.title for it in g_cl[0].items], [GRAPHENEOS_PIXEL11])
        self.assertEqual([it.title for it in d_cl[0].items], [PIXEL11_DELIVERY])
        self.assertEqual(g_cl[0].parts, [])
        self.assertEqual(d_cl[0].parts, [])

    def test_neither_is_already_in_android_against_hilight(self) -> None:
        items = self._pixel_corpus()
        sim = poster.prepare(items, self.cfg)
        hilight = self.record(
            HILIGHT_LED, by="AndroidNews", post_id=HILIGHT_POST_ID,
            url="https://lemdro.id/post/49352894",
        )
        hilight["toks"] = poster.tokens(HILIGHT_LED)
        hilight["strong"] = sorted(poster.entities(HILIGHT_LED)[0])
        hilight["weak"] = sorted(poster.entities(HILIGHT_LED)[1])

        for title, outlet in (
            (GRAPHENEOS_PIXEL11, "authority-media"),
            (PIXEL11_DELIVERY, "valnet"),
        ):
            it = next(i for i in items if i.title == title)
            cl = poster.Cluster(items=[it])
            self.assertIsNone(
                poster.community_hit(cl, [hilight], sim, 0.5, 0.8),
                f"{title!r} skipped against HiLight",
            )
            self.assertIsNone(
                poster.dedupe_hit(cl, [hilight], sim, 0.5, "we posted"),
                f"{title!r} state-deduped against HiLight",
            )

        to_post, clusters = self.poll(
            items, lemmy=[hilight], now=self.now,
        )
        g_cl = next(c for c in clusters if any(it.title == GRAPHENEOS_PIXEL11 for it in c.items))
        d_cl = next(c for c in clusters if any(it.title == PIXEL11_DELIVERY for it in c.items))
        self.assertIsNot(g_cl, d_cl)
        for cl, label in ((g_cl, "GrapheneOS"), (d_cl, "delivery")):
            if cl.skip:
                self.assertNotIn("49352894", cl.skip, f"{label} skip={cl.skip!r}")
                self.assertNotIn("rare stems", cl.skip, f"{label} skip={cl.skip!r}")

    def test_genuine_same_story_duplicates_still_dedupe(self) -> None:
        # Same GrapheneOS story under a second headline still rare-stem matches.
        shared = poster.rare_stem_overlap(GRAPHENEOS_PIXEL11, GRAPHENEOS_PIXEL11_OTHER)
        self.assertIn("grapheneo", shared)
        self.assertIn("security", shared)
        incoming = poster.Cluster(items=[
            self.item(GRAPHENEOS_PIXEL11_OTHER, "valnet", url="https://news.example/g2"),
        ])
        posted = self.record(
            GRAPHENEOS_PIXEL11, by="AndroidNews", post_id=49900001,
            url="https://news.example/g1",
        )
        hit = poster.dedupe_hit(incoming, [posted], ZeroSim(), 0.5, "we posted")
        self.assertIn("rare stems", hit)
        self.assertIn("grapheneo", hit)
        community = poster.community_hit(incoming, [posted], ZeroSim(), 0.5, 0.8)
        self.assertIn("rare stems", community)
        self.assertIn("49900001", community)

        # Same HiLight story across outlets still clusters, and a later
        # outlet is recognized as already in !android (rare stems 11+hilight).
        items = [
            self.item(HILIGHT_LED, "valnet", published=self.now - timedelta(hours=5),
                      url="https://news.example/hilight-ap"),
            self.item(HILIGHT_DL, "droidlife", published=self.now - timedelta(hours=4),
                      url="https://news.example/hilight-dl"),
            self.item(HILIGHT_AA, "authority-media", published=self.now - timedelta(hours=6),
                      url="https://news.example/hilight-aa"),
        ]
        sim = poster.prepare(items, self.cfg)
        clusters = poster.cluster_items(items, sim, self.cfg["clustering"])
        hilight_cls = [
            cl for cl in clusters if any("HiLight" in it.title or "Hilight" in it.title for it in cl.items)
        ]
        members = {it.title for cl in hilight_cls for it in cl.items}
        self.assertIn(HILIGHT_LED, members)
        self.assertIn(HILIGHT_DL, members)
        self.assertTrue(any(len(cl.items) >= 2 for cl in hilight_cls), members)

        posted = self.record(HILIGHT_LED, by="AndroidNews", post_id=HILIGHT_POST_ID,
                             url="https://lemdro.id/post/49352894")
        later = poster.Cluster(items=[
            self.item(HILIGHT_DL, "droidlife", url="https://news.example/hilight-dl-2"),
        ])
        hit = poster.community_hit(later, [posted], ZeroSim(), 0.5, 0.8)
        self.assertIn("rare stems", hit)
        self.assertIn("hilight", hit)
        self.assertIn(str(HILIGHT_POST_ID), hit)


# Live titles from the 2026-12-03 hardware-stem false-dedupe: the Xiaomi 18
# official-launch cluster (AA/AC/AH, score 7 BIG) was skipped as already in
# !android against Mustachius_Grumpius's iPhone 18 Pro Max vs Oppo Find X10
# Pro Max camera-comparison video on rare stems "18, camera".
XIAOMI_18_AA = (
    "It’s official: Xiaomi 18 launches later this month with two 200MP cameras"
)
XIAOMI_18_AC = (
    "Xiaomi 18 revealed with camera specs to match the Pro, minus the rear screen"
)
XIAOMI_18_AH = (
    "Xiaomi 18 Brings Two 200MP Leica Cameras to Xiaomi's Standard Flagship"
)
IPHONE_OPPO_CAMERA = (
    "TechTablets - iPhone 18 Pro Max Vs Oppo Find X10 Pro Max (New Camera U"
)
IPHONE_OPPO_POST_ID = 49321806


class Xiaomi18FalseDedupeTests(PosterTestCase):
    """post 49321806, 2026-12-03: number + hardware-word false dedupe."""

    def test_xiaomi_18_does_not_match_iphone_oppo_camera_video(self) -> None:
        self.assertEqual(poster.title_brand_families(XIAOMI_18_AA), {"xiaomi"})
        self.assertEqual(poster.title_brand_families(XIAOMI_18_AC), {"xiaomi"})
        self.assertEqual(poster.title_brand_families(XIAOMI_18_AH), {"xiaomi"})
        self.assertEqual(poster.title_brand_families(IPHONE_OPPO_CAMERA), {"apple", "oppo"})
        for title in (XIAOMI_18_AA, XIAOMI_18_AC, XIAOMI_18_AH):
            self.assertTrue(poster.title_brand_conflict(title, IPHONE_OPPO_CAMERA), title)
            self.assertEqual(poster.rare_stem_overlap(title, IPHONE_OPPO_CAMERA), set(), title)
            self.assertLess(poster.title_jaccard(title, IPHONE_OPPO_CAMERA), 0.4, title)

    def test_genuine_xiaomi_18_camera_stories_still_dedupe(self) -> None:
        # Same official launch, different outlets: 18+camera is enough when
        # both headlines are Xiaomi, and 18+200mp+camera still matches too.
        self.assertEqual(
            poster.rare_stem_overlap(XIAOMI_18_AA, XIAOMI_18_AC),
            {"18", "camera"},
        )
        shared = poster.rare_stem_overlap(XIAOMI_18_AA, XIAOMI_18_AH)
        self.assertIn("18", shared)
        self.assertIn("200mp", shared)
        self.assertIn("camera", shared)

        incoming = poster.Cluster(items=[
            self.item(XIAOMI_18_AH, "androidheadlines", url="https://news.example/xiaomi-ah"),
        ])
        posted = self.record(
            XIAOMI_18_AA, by="AndroidNews", post_id=49918001,
            url="https://news.example/xiaomi-aa",
        )
        hit = poster.dedupe_hit(incoming, [posted], ZeroSim(), 0.5, "we posted")
        self.assertIn("rare stems", hit)
        self.assertIn("18", hit)
        community = poster.community_hit(incoming, [posted], ZeroSim(), 0.5, 0.8)
        self.assertIn("rare stems", community)
        self.assertIn("49918001", community)

    def test_xiaomi_18_cluster_is_not_already_in_android_against_iphone_video(self) -> None:
        items = [
            self.item(XIAOMI_18_AA, "authority-media", url="https://news.example/xiaomi-aa"),
            self.item(XIAOMI_18_AC, "valnet", url="https://news.example/xiaomi-ac"),
            self.item(XIAOMI_18_AH, "androidheadlines", url="https://news.example/xiaomi-ah"),
        ]
        cl = poster.Cluster(items=items)
        human = self.record(
            IPHONE_OPPO_CAMERA, by="Mustachius_Grumpius", post_id=IPHONE_OPPO_POST_ID,
            url="https://lemdro.id/post/49321806",
        )
        self.assertIsNone(poster.community_hit(cl, [human], ZeroSim(), 0.5, 0.8))
        self.assertIsNone(poster.dedupe_hit(cl, [human], ZeroSim(), 0.5, "we posted"))

        to_post, clusters = self.poll(items, lemmy=[human])
        xiaomi_cls = [
            c for c in clusters
            if any(it.title in {XIAOMI_18_AA, XIAOMI_18_AC, XIAOMI_18_AH} for it in c.items)
        ]
        self.assertTrue(xiaomi_cls, self.explain(clusters, to_post))
        for cl in xiaomi_cls:
            if cl.skip:
                self.assertNotIn(str(IPHONE_OPPO_POST_ID), cl.skip, cl.skip)
                self.assertNotIn("rare stems", cl.skip, cl.skip)


class FramingTests(PosterTestCase):
    def flags(self, title: str) -> dict:
        return self.item(title).flags

    def bonus(self, title: str) -> set[str]:
        return set(self.item(title).bonus)

    def test_rumor_only_when_every_title_hedges_privacy_any_title(self) -> None:
        # One outlet saying "Could Soon" does not penalize a cluster when
        # another outlet reports the same story as fact.
        fact = "WhatsApp is adding eSIM support on Android"
        hedge = "WhatsApp Could Soon add eSIM support on Android"
        fact_item = self.item(fact, "9to5")
        hedge_item = self.item(hedge, "androidheadlines")
        self.assertNotIn("rumor", fact_item.flags)
        self.assertIn("rumor", hedge_item.flags)
        mixed = self.cluster([fact_item, hedge_item])
        self.assertNotIn("rumor", mixed.flags)
        control = self.cluster([
            self.item(fact, "9to5"),
            self.item(fact, "engadget"),
        ])
        self.assertAlmostEqual(mixed.score, control.score, places=2)

        # Every title hedges: the -2.5 applies (once).
        all_rumor = self.cluster([
            self.item(hedge, "9to5"),
            self.item("WhatsApp reportedly is adding eSIM support on Android", "androidheadlines"),
        ])
        self.assertIn("rumor", all_rumor.flags)
        self.assertAlmostEqual(all_rumor.score, mixed.score - 2.5, places=2)

        clean = "Samsung launches Android 17 support"
        three = [self.item(clean, outlet) for outlet in ("9to5", "yahoo", "conde-nast")]
        plain = self.cluster(three)
        privacy = self.cluster([
            self.item(clean, "9to5"),
            self.item(clean, "yahoo"),
            self.item("Privacy: Samsung launches Android 17 support", "conde-nast"),
        ])
        self.assertNotIn("privacy", plain.flags)
        self.assertIn("privacy", privacy.flags)
        self.assertAlmostEqual(privacy.score, plain.score + 3, places=2)

        # A minority deal headline still uses median framing, not any-title.
        mixed = self.cluster([
            self.item(clean, "9to5"),
            self.item(clean, "yahoo"),
            self.item(clean + " flash sale", "conde-nast"),
        ])
        self.assertNotIn("deal", mixed.flags)
        self.assertAlmostEqual(mixed.score, plain.score, places=2)

    def test_single_rumor_is_not_double_counted(self) -> None:
        cl = self.cluster([self.item("Samsung reportedly launches a new handset")])
        self.assertEqual(list(cl.flags), ["rumor"])
        # 1 outlet (+2) + launches (+1) + rumor (-2.5) + single-source extra (-2).
        self.assertAlmostEqual(cl.score, -1.5, places=2)

    def test_phrase_hedges_not_bare_modals(self) -> None:
        rumors = [
            "WhatsApp could soon add eSIM support on Android",
            "WhatsApp may soon add eSIM support on Android",
            "WhatsApp might soon add eSIM support on Android",
            "Samsung is cooking up a foldable phone",
            "Samsung said to launch a foldable phone",
            "Pixel foldable rumored for next year",
            "Pixel foldable rumoured for next year",
            "Pixel foldable tipped for next year",
            "Samsung reportedly launches a new handset",
        ]
        for title in rumors:
            self.assertIn("rumor", self.flags(title), title)
        not_rumors = [
            "Samsung may announce a foldable phone",
            "Samsung could announce a foldable phone",
            "Samsung might announce a foldable phone",
            "Pixel may get a new feature",
            "Galaxy event in May 2026",
            "Galaxy event on May 15",
            "Samsung event this May",
            "Early May Pixel preview",
        ]
        for title in not_rumors:
            self.assertNotIn("rumor", self.flags(title), title)

    def test_single_outlet_could_be_banned_is_not_a_rumor(self) -> None:
        # AP: "could be banned" is a patent ruling, not a product rumor.
        # Bare could/may/might must not apply the -2.5 (or the single-source extra).
        banned = "Samsung Galaxy S25 and S25 Ultra could be banned in the US after a patent ruling"
        fact = "Samsung Galaxy S25 and S25 Ultra banned in the US after a patent ruling"
        banned_cl = self.cluster([self.item(banned, "ap")])
        fact_cl = self.cluster([self.item(fact, "ap")])
        self.assertNotIn("rumor", banned_cl.flags)
        self.assertAlmostEqual(banned_cl.score, fact_cl.score, places=2)

        soon = self.cluster([self.item("WhatsApp Could Soon Let You Buy Travel eSIMs")])
        self.assertIn("rumor", soon.flags)
        # 1 outlet (+2) + rumor (-2.5) + single-source extra (-2).
        self.assertAlmostEqual(soon.score, -2.5, places=2)

        cooking = self.cluster([self.item("Google might be cooking up a new Pixel feature")])
        self.assertIn("rumor", cooking.flags)
        self.assertAlmostEqual(cooking.score, -2.5, places=2)

        may_get = self.cluster([self.item("Pixel may get a new feature")])
        self.assertNotIn("rumor", may_get.flags)

    def test_regulatory_fine_only(self) -> None:
        for title in (
            "Pixel camera works fine after the patch",
            "Pixel camera fine-tune arrives",
            "Refine the Pixel camera",
        ):
            self.assertFalse(any("fine" in key for key in self.bonus(title)), title)
        hits = {
            "Google fined over Android licensing": "fined",
            "€500 million fine for Android": "€500 million fine",
            "antitrust fine hits Android makers": "antitrust fine",
            "Samsung faces a record fine": "faces a record fine",
            "A fine of €10 hits Android vendors": "fine of",
            "Record fines against Samsung": "fines against",
            "issued a fine on Android vendors": "issued a fine",
            "levied fines on an Android vendor": "levied fines",
            "$1,200 fine for an Android bug": "$1,200 fine",
        }
        for title, needle in hits.items():
            self.assertIn(needle, self.bonus(title), title)

    def test_developer_play_store_and_ai_training_keywords(self) -> None:
        expected = {
            "New developer address rules on Android": "developer address",
            "Android developer addresses go public": "developer addresses",
            "developer identity checks come to Android": "developer identity",
            "developer verification expands on Android": "developer verification",
            "Play Store policy update for Android": "play store policy",
            "Play Console requirements for Android apps": "play console requirements",
            "Play Store rules change on Android": "play store rules",
            "Play Console policy shift on Android": "play console policy",
            "Play Console rules for Android sideloading": "play console rules",
            "Samsung adds AI training controls": "ai training",
            "Android photos opt out of training": "opt out",
            "Android opt-out switch arrives": "opt-out",
            "Samsung bans data training": "data training",
        }
        for title, needle in expected.items():
            self.assertIn(needle, self.bonus(title), title)
        for title in (
            "Samsung adds AI training controls",
            "Android photos opt out of training",
            "Android opt-out switch arrives",
            "Samsung bans data training",
        ):
            self.assertIn("privacy", self.flags(title), title)

    def test_deal_phrases_and_hard_exclude(self) -> None:
        deals = [
            "Pixel flash sale cuts the price",
            "Samsung cuts the price of the tablet",
            "Samsung cuts price on buds",
            "lowest price of the year on this Pixel",
            "lowest-ever price on this Pixel",
            "Pixel buds are 20% off today",
            "Google Pixel sale brings boosted trade-ins and 12 months of financing",
            "Holiday sale on Galaxy Buds",
            "Pixel trade-in offer ends Sunday",
            "Save $200 on the Pixel 11",
        ]
        for title in deals:
            self.assertIn("deal", self.flags(title), title)
        for title in (
            "Pixel wholesale shipments rose in November",
            "Galaxy S26 sales figures beat estimates",
            "Pixel 11 resale value holds after launch",
            "Samsung’s Galaxy S25 series could face a US sales ban over a camera patent",
        ):
            self.assertNotIn("deal", self.flags(title), title)
        # 2026-12-16: a bare "deal" counts only with shopping context nearby.
        for title in (
            "today's deals on Pixel phones",
            "a great deal on Pixel phones",
        ):
            self.assertNotIn("deal", self.flags(title), title)
        for title in (
            "This Pixel is ideal for gaming",
            "Dealing with a Pixel battery bug",
            "100% official Pixel support",
        ):
            self.assertNotIn("deal", self.flags(title), title)

        self.assertIn("deal", self.cfg["scoring"]["hard_exclude"])
        to_post, clusters = self.poll([self.item("Pixel flash sale cuts the price")])
        self.assertEqual(to_post, [])
        self.assertTrue(clusters[0].skip.startswith("excluded (deal)"), clusters[0].skip)


class ScheduleTests(PosterTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.assertFalse(poster.in_quiet_hours(self.now, self.cfg))
        self.assertTrue(poster.in_quiet_hours(self.quiet, self.cfg))
        sched = self.cfg["schedule"]
        scoring = self.cfg["scoring"]
        self.cap = int(sched["rolling_cap_24h"])
        self.hard = self.cap + int(sched["big_overflow"])
        self.reserved = int(sched["reserved_high_priority_slots"])
        self.assertEqual(self.cap, 8)
        self.assertEqual(self.hard, 10)
        self.assertEqual(self.reserved, 2)
        self.assertEqual(scoring["high_priority_min_score"], 4.0)
        self.assertEqual(scoring["cap_bypass_min_outlets"], 2)
        self.assertEqual(scoring["privacy_overflow_min_score"], 5.0)

    def low_score(self, hours: float = 3) -> poster.Item:
        return self.item("Motorola launches a new handset", "motorola",
                         published=self.now - timedelta(hours=hours))

    def high_score(self, hours: float = 10, outlet: str = "9to5") -> poster.Item:
        return self.item("Samsung launches Android 17 support", outlet,
                         published=self.now - timedelta(hours=hours))

    def two_outlet(self, title: str, outlets: tuple[str, str], hours: float = 4) -> list[poster.Item]:
        when = self.now - timedelta(hours=hours)
        return [self.item(title, outlet, published=when) for outlet in outlets]

    def privacy_story(self) -> poster.Item:
        # Score stays under 4: one outlet (+2), privacy (+3), Gemini ai_feature (-2).
        return self.item("Samsung privacy tool for Gemini", "samsung",
                         published=self.now - timedelta(hours=10))

    def test_slot_six_still_accepts_a_low_score_story(self) -> None:
        to_post, clusters = self.poll([self.low_score()], self.v2_posts(self.cap - self.reserved - 1))
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))
        self.assertNotIn("reserved", to_post[0].decision)
        self.assertLess(to_post[0].score, 4)

    def test_reserved_slots_7_and_8(self) -> None:
        for filled in (self.cap - self.reserved, self.cap - 1):  # 6 and 7 → slots 7 and 8
            low = self.low_score(3)
            high = self.high_score(10)
            to_post, clusters = self.poll([low, high], self.v2_posts(filled))
            self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))
            self.assertGreaterEqual(to_post[0].score, 4)
            self.assertIn("reserved slot", to_post[0].decision)
            skipped = [c for c in clusters if c.skip]
            self.assertTrue(any("reserved high-priority" in (c.skip or "") for c in skipped),
                            self.explain(clusters, to_post))

            only_low, low_clusters = self.poll([self.low_score()], self.v2_posts(filled))
            self.assertEqual(only_low, [], self.explain(low_clusters, only_low))
            self.assertIn("reserved high-priority", low_clusters[0].skip)

    def test_privacy_flag_can_take_a_reserved_slot_below_score_4(self) -> None:
        low = self.low_score(3)
        privacy = self.privacy_story()
        to_post, clusters = self.poll([low, privacy], self.v2_posts(self.cap - 1))
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))
        self.assertIn("privacy", to_post[0].flags)
        self.assertLess(to_post[0].score, 4)
        self.assertIn("reserved slot", to_post[0].decision)

    def test_two_outlet_score_bypasses_rolling_cap_until_hard_cap(self) -> None:
        pair = self.two_outlet("Samsung launches Android 17 support", ("9to5", "yahoo"))
        for filled in (self.cap, self.hard - 1):  # 8 and 9
            to_post, clusters = self.poll(pair, self.v2_posts(filled))
            self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))
            self.assertGreaterEqual(to_post[0].score, 4)
            self.assertGreaterEqual(len(to_post[0].outlets), 2)
            self.assertIn("cap bypass", to_post[0].decision)
            self.assertNotIn("BIG", to_post[0].decision)

        blocked, clusters = self.poll(pair, self.v2_posts(self.hard))
        self.assertEqual(blocked, [], self.explain(clusters, blocked))
        self.assertIn(f"hard cap {self.hard}/24h", clusters[0].skip)

    def test_bypass_requires_two_outlets_and_score_4(self) -> None:
        one = [self.high_score(4)]
        to_post, clusters = self.poll(one, self.v2_posts(self.cap))
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        self.assertIn(f"rolling cap {self.cap}/24h", clusters[0].skip)

        weak = self.two_outlet("Samsung phone review covers the camera", ("9to5", "yahoo"))
        to_post, clusters = self.poll(weak, self.v2_posts(self.cap))
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        self.assertLess(clusters[0].score, 4)
        self.assertGreaterEqual(len(clusters[0].outlets), 2)
        self.assertIn(f"rolling cap {self.cap}/24h", clusters[0].skip)

    def test_big_stories_still_use_the_overflow_and_stop_at_10(self) -> None:
        big = self.two_outlet(
            "Samsung launches Android 17 support", ("9to5", "yahoo", "conde-nast"))
        ordinary = [self.low_score(4)]
        to_post, clusters = self.poll(big + ordinary, self.v2_posts(self.cap))
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))
        self.assertTrue(to_post[0].big)
        self.assertIn("POST (big)", to_post[0].decision)
        queued = [c for c in clusters if c.skip and "big story posted this poll" in c.skip]
        self.assertEqual(len(queued), 1, self.explain(clusters, to_post))

        blocked, clusters = self.poll(big, self.v2_posts(self.hard))
        self.assertEqual(blocked, [], self.explain(clusters, blocked))
        self.assertIn(f"hard cap {self.hard}/24h", clusters[0].skip)

    def test_cap_bypass_also_skips_min_gap(self) -> None:
        # 2+ outlets and score >= 4 skips the 90 min gap. A bypass never posts
        # past a higher-ranked queued story (2026-12-09), so when a
        # higher-ranked one-outlet story is waiting on that gap it takes the
        # gap bypass slot and the pair stays queued behind it.
        waiting = self.high_score(3)
        pair = self.two_outlet("Motorola details a new battery", ("gsmarena", "phonearena"), hours=10)
        to_post, clusters = self.poll([waiting] + pair, self.v2_posts(1, hours_ago=0.5))
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))
        self.assertEqual(len(to_post[0].outlets), 1)
        self.assertIn("min gap bypass", to_post[0].decision)
        self.assertIn("bypass slot over", to_post[0].decision)
        held = [c for c in clusters if c.skip and c.skip.startswith("queued")]
        self.assertEqual(len(held), 1, self.explain(clusters, to_post))
        self.assertGreaterEqual(len(held[0].outlets), 2)
        self.assertIn("bypass slot went to higher-ranked", held[0].skip)

        # With nothing ranked above it, the pair itself still skips the gap.
        to_post, clusters = self.poll(pair, self.v2_posts(1, hours_ago=0.5))
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))
        self.assertGreaterEqual(len(to_post[0].outlets), 2)
        self.assertGreaterEqual(to_post[0].score, 4)
        self.assertIn("min gap bypass", to_post[0].decision)

        # The same bypass still stops at the hard cap.
        blocked, clusters = self.poll(pair, self.v2_posts(self.hard, hours_ago=0.5))
        self.assertEqual(blocked, [], self.explain(clusters, blocked))
        self.assertIn(f"hard cap {self.hard}/24h", clusters[0].skip)

    def test_min_gap_quiet_hours_and_one_ordinary_post_still_hold(self) -> None:
        # One outlet, even at score 4, still waits out the 90 min gap.
        one, clusters = self.poll([self.high_score(4)], self.v2_posts(1, hours_ago=0.5))
        self.assertEqual(one, [], self.explain(clusters, one))
        self.assertIn("min gap", clusters[0].skip)

        q_when = self.quiet - timedelta(hours=4)
        pair_q = [
            self.item("Samsung launches Android 17 support", outlet, published=q_when)
            for outlet in ("9to5", "yahoo")
        ]
        quiet, clusters = self.poll(pair_q, self.v2_posts(self.cap, now=self.quiet), now=self.quiet)
        self.assertEqual(quiet, [], self.explain(clusters, quiet))
        self.assertIn("quiet hours", clusters[0].skip)

        pair = self.two_outlet("Samsung launches Android 17 support", ("9to5", "yahoo"))
        other = self.two_outlet(
            "Huawei antitrust lawsuit ruling shakes the industry", ("gsmarena", "phonearena"))
        to_post, clusters = self.poll(pair + other, self.v2_posts(self.cap))
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))
        self.assertIn("cap bypass", to_post[0].decision)
        waiting = [c for c in clusters if c.skip and "one ordinary post per poll" in c.skip]
        self.assertEqual(len(waiting), 1, self.explain(clusters, to_post))

    def test_corroborated_ordinary_story_skips_dwell(self) -> None:
        # Live 2026-12-04 c153, Android 18 Beta 1: 9to5Google at 12:00 PST,
        # Android Authority at 12:43 PST, score 6, two outlets. A poll at
        # 13:29 PST (89m old) held it for dwell (89m < 120m). Two independent
        # outlets are already corroborated, so that poll should post.
        self.assertEqual(self.cfg["schedule"]["ordinary_min_dwell_minutes"], 45)
        now = datetime(2026, 12, 4, 13, 29, tzinfo=poster.PT)
        first = datetime(2026, 12, 4, 12, 0, tzinfo=poster.PT)
        second = datetime(2026, 12, 4, 12, 43, tzinfo=poster.PT)
        self.assertEqual(int((now - first).total_seconds() // 60), 89)
        self.assertEqual(int((second - first).total_seconds() // 60), 43)
        items = [
            self.item("Google releases Android 18 Beta 1", "9to5", published=first,
                      url="https://9to5google.com/2026/12/04/android-18-beta-1/"),
            self.item("Google releases Android 18 Beta 1 for Pixel phones", "authority-media",
                      published=second,
                      url="https://www.androidauthority.com/android-18-beta-1-123/"),
        ]
        to_post, clusters = self.poll(items, now=now)
        self.assertEqual(len(clusters), 1, self.explain(clusters, to_post))
        cl = clusters[0]
        self.assertEqual(sorted(cl.outlets), ["9to5", "authority-media"])
        self.assertEqual(cl.score, 6)
        self.assertFalse(cl.big)
        self.assertEqual(to_post, [cl], self.explain(clusters, to_post))
        self.assertTrue(cl.decision.startswith("POST (ordinary"), cl.decision)
        self.assertFalse(cl.skip and cl.skip.startswith("dwell"), cl.skip)

        # The same corroborated story is postable even inside the 45m dwell.
        # A config-only change (120 -> 45) would still hold this one.
        young_now = self.now
        young = [
            self.item("Google releases Android 18 Beta 1", "9to5",
                      published=young_now - timedelta(minutes=20),
                      url="https://9to5google.com/android-18-beta-1-young/"),
            self.item("Google releases Android 18 Beta 1 for Pixel phones", "authority-media",
                      published=young_now - timedelta(minutes=5),
                      url="https://www.androidauthority.com/android-18-beta-1-young/"),
        ]
        to_post, clusters = self.poll(young, now=young_now)
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))
        self.assertGreaterEqual(len(to_post[0].outlets), 2)
        self.assertFalse(to_post[0].big)
        self.assertFalse(to_post[0].skip and str(to_post[0].skip).startswith("dwell"))
        self.assertTrue(to_post[0].decision.startswith("POST (ordinary"), to_post[0].decision)

    def test_single_outlet_ordinary_story_still_waits_out_dwell(self) -> None:
        # One outlet, 30m old: still under the 45m dwell, so it is held.
        self.assertEqual(self.cfg["schedule"]["ordinary_min_dwell_minutes"], 45)
        story = self.item(
            "Samsung launches Android 17 support", "9to5",
            published=self.now - timedelta(minutes=30),
            url="https://9to5google.com/samsung-android-17-support/",
        )
        to_post, clusters = self.poll([story])
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        self.assertEqual(len(clusters), 1)
        self.assertEqual(clusters[0].outlets, ["9to5"])
        self.assertGreaterEqual(clusters[0].score, 3)
        self.assertFalse(clusters[0].big)
        self.assertEqual(
            clusters[0].skip,
            "dwell: waiting for corroboration (30m < 45m)",
        )


class LogTests(PosterTestCase):
    def drop(self, cid: str, title: str, outlets: list[str], score: float, skip: str,
             breakdown: list[str] | None = None, extra: list[str] | None = None) -> poster.Cluster:
        titles = [title] + (extra or [])
        outs = outlets if len(outlets) == len(titles) else [outlets[0]] * len(titles)
        cl = poster.Cluster(items=[self.item(t, o) for t, o in zip(titles, outs)])
        cl.cid = cid
        cl.score = score
        cl.outlets = sorted(set(outlets))
        cl.skip = skip
        cl.breakdown = breakdown or [f"{len(cl.outlets)} outlet(s) x2.0"]
        return cl

    def _drop_text(self, clusters: list[poster.Cluster], seen: dict | None = None) -> str:
        buf = io.StringIO()
        with redirect_stdout(buf):
            poster.print_poll(self.now, [], clusters, [], {"posted": []}, True, False,
                              min_score=3.0, drop_seen=seen)
        return buf.getvalue()

    def test_single_outlet_score_floor_drop_is_logged_with_title_outlet_score_reason(self) -> None:
        # 2026-12-14: AA "Gemini Live now lets you type and talk" (score 0) and
        # the Mac-apps scoop (score -2.5) were dropped under the 3.0 floor and
        # left no trace in poster.log.
        gem = self.drop("c063", "Gemini Live now lets you type and talk in the same chat",
                        ["authority-media"], 0.0, "score 0.0 < 3.0",
                        ["1 outlet(s) x2.0", "penalties ai_feature('Gemini') -2"])
        text = self._drop_text([gem])
        self.assertIn("dropped (1):", text)
        line = next(l for l in text.splitlines() if "[c063]" in l)
        for part in ("[c063] 0 authority-media", "score 0.0 < 3.0",
                     "ai_feature('Gemini') -2", "Gemini Live now lets you type and talk in the same chat"):
            self.assertIn(part, line)

    def test_every_final_drop_reason_gets_one_line(self) -> None:
        clusters = [
            self.drop("c001", "Single outlet under the floor", ["9to5"], 2.0, "score 2.0 < 3.0"),
            self.drop("c002", "iOS 28 could make multitasking worth it", ["androidheadlines"], 4.0, "not Android-related"),
            self.drop("c003", "Pixel flash sale cuts the price", ["9to5"], 4.0, "excluded (deal)"),
            self.drop("c004", "Old news about Android 16", ["9to5"], 5.0, "stale (newest item 20.0h > 12h)"),
            self.drop("c005", "Two corroborating outlets only", ["phonearena", "androidheadlines"], 4.0,
                      "no postable link (only corroborating sources)",
                      extra=["Another headline"]),
            self.drop("c006", "Android 18 story", ["9to5"], 3.0,
                      "already in !android (post 49922430): same link, 'x' by baatliwala"),
            self.drop("c007", "Same product again", ["9to5"], 3.0, "duplicate url (we posted: 'x' by AndroidNews)"),
            self.drop("c008", "Hard capped", ["9to5"], 7.0, "BIG but hard cap 10/24h reached"),
        ]
        text = self._drop_text(clusters)
        for cl in clusters:
            self.assertEqual(sum(1 for l in text.splitlines() if f"[{cl.cid}]" in l), 1, cl.cid)
        self.assertIn("(+1 more)", next(l for l in text.splitlines() if "[c005]" in l))

    def test_held_clusters_are_not_drops(self) -> None:
        held = [
            self.drop("c010", "Queued story", ["9to5"], 3.0, "queued (rank 2.50): min gap (17m < 90m)"),
            self.drop("c011", "Waiting for a second outlet", ["9to5"], 3.0, "dwell: waiting for corroboration (12m < 45m)"),
        ]
        posted = self.drop("c012", "Posted story", ["9to5"], 4.0, "")
        posted.skip = None
        posted.decision = "POST (ordinary)"
        text = self._drop_text(held + [posted])
        self.assertNotIn("dropped", text)
        self.assertEqual(poster.is_drop(posted), False)

    def test_drop_lines_are_compact(self) -> None:
        long_reason = "already in !android (post 1): rare stems " + ", ".join(f"stem{i}" for i in range(60))
        cl = self.drop("c020", "T" * 400, ["9to5"], 5.0, long_reason, extra=["B"] * 6)
        line = poster.describe_drop(cl)
        self.assertLess(len(line), 300)
        self.assertNotIn("\n", line)

    def test_live_runs_log_each_drop_once(self) -> None:
        seen: dict[str, str] = {}
        cl = self.drop("c030", "Gemini Live now lets you type and talk", ["authority-media"], 0.0, "score 0.0 < 3.0")
        first = self._drop_text([cl], seen)
        self.assertIn("dropped (1 new):", first)
        # The same cluster on the next poll: new cid, score moved by topic fatigue,
        # reason text unchanged in kind.
        again = self.drop("c077", "Gemini Live now lets you type and talk", ["authority-media"], -2.0, "score -2.0 < 3.0")
        again.items = cl.items
        self.assertNotIn("dropped", self._drop_text([again], seen))
        # A second outlet joining is a new cluster: logged again.
        grown = self.drop("c031", "Gemini Live now lets you type and talk", ["authority-media", "9to5"], 4.0,
                          "score 4.0 < 3.0", extra=["Gemini Live adds typing"])
        grown.items = cl.items + [self.item("Gemini Live adds typing", "9to5")]
        self.assertIn("dropped (1 new):", self._drop_text([grown], seen))
        # A different reason for the same cluster is logged too.
        other = self.drop("c032", "x", ["authority-media"], 0.0, "stale (newest item 13.0h > 12h)")
        other.items = cl.items
        self.assertIn("dropped (1 new):", self._drop_text([other], seen))
        # Dry runs have no memory: every drop prints every time.
        self.assertIn("dropped (1):", self._drop_text([cl]))
        self.assertIn("dropped (1):", self._drop_text([cl]))

    def test_seen_file_roundtrip_corruption_and_prune(self) -> None:
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "drops-seen.json"
            self.assertEqual(poster.load_drop_seen(path, self.now, 72), {})
            poster.save_drop_seen(path, {
                "fresh": (self.now - timedelta(hours=1)).isoformat(),
                "old": (self.now - timedelta(hours=100)).isoformat(),
            })
            self.assertEqual(set(poster.load_drop_seen(path, self.now, 72)), {"fresh"})
            path.write_text("not json")
            self.assertEqual(poster.load_drop_seen(path, self.now, 72), {})
            path.write_text("[1, 2]")
            self.assertEqual(poster.load_drop_seen(path, self.now, 72), {})

    def test_decide_marks_every_unposted_cluster_with_a_reason(self) -> None:
        # End to end through decide(): the AA Gemini Live headline scores under the
        # floor and is a logged drop; the iOS story is a relevance drop.
        gem = self.prim("androidauthority-news", "Gemini Live now lets you type and talk in the same chat",
                        "https://www.androidauthority.com/gemini-live-type-talk-3745001/", hours_ago=8)
        ios = self.prim("androidheadlines", "iOS 28 could make iPhone multitasking worth talking about",
                        "https://androidheadlines.com/2026/11/ios-28.html", hours_ago=7)
        to_post, clusters = self.poll([gem, ios])
        self.assertEqual(to_post, [])
        drops = [c for c in clusters if poster.is_drop(c)]
        self.assertEqual(len(drops), 2, self.explain(clusters, to_post))
        text = self._drop_text(drops)
        self.assertIn("Gemini Live now lets you type and talk", text)
        self.assertIn("not Android-related", text)

    def prim(self, source_id: str, title: str, url: str, hours_ago: float = 4) -> poster.Item:
        src = next(s for s in self.cfg["sources"] if s["id"] == source_id)
        it = poster.make_item(src, title, url, self.now - timedelta(hours=hours_ago))
        self.clf.classify(it)
        return it


class ClusteringAndScoringFollowupTests(PosterTestCase):
    """Nov 28 follow-up: ChatGPT-for-Android split, ai_feature misfire."""

    CHATGPT_TITLES = (
        ("authority-media", "ChatGPT is eyeing Gemini's job on Android, with ability to make calls, send texts, and more"),
        ("gsmarena", "ChatGPT for Android could soon make calls and send texts"),
        ("phonearena", "ChatGPT is coming for Gemini's biggest advantage on Android"),
        ("valnet", "Future ChatGPT update could make Gemini on Android redundant"),
    )

    def test_chatgpt_android_calls_texts_is_one_four_outlet_cluster(self) -> None:
        # Live 2026-11-28 split: AA+GSMArena scored 2.0 as one cluster,
        # PhoneArena+Android Police scored 2.0 as another. Same lead entity
        # (ChatGPT) and key noun (Gemini / calls+texts). Merged they are
        # 4 outlets; ai_feature must not fire just because Gemini is the foil.
        items = [
            self.item(title, outlet, published=self.now - timedelta(hours=4 - i * 0.25))
            for i, (outlet, title) in enumerate(self.CHATGPT_TITLES)
        ]
        sim = poster.prepare(items, self.cfg)
        clusters = poster.cluster_items(items, sim, self.cfg["clustering"])
        self.assertEqual(len(clusters), 1, [([it.title[:50] for it in cl.items], cl.outlets) for cl in clusters])
        poster.score_cluster(clusters[0], self.cfg, self.now)
        cl = clusters[0]
        self.assertEqual(sorted(cl.outlets), ["authority-media", "gsmarena", "phonearena", "valnet"])
        self.assertNotIn("ai_feature", cl.flags)
        self.assertEqual(cl.score, 8.0)
        self.assertEqual(cl.breakdown[0], "4 outlet(s) x2.0")
        self.assertTrue(cl.big)

        to_post, decided = self.poll(items)
        self.assertEqual(len(to_post), 1, self.explain(decided, to_post))
        self.assertEqual(len(to_post[0].outlets), 4)
        self.assertTrue(to_post[0].big)
        self.assertIn("POST (big)", to_post[0].decision)

    def test_coloros_phone_swap_does_not_merge_with_coloros_subscription(self) -> None:
        # Sharing ColorOS 17 alone is not enough: these are different stories.
        swap = [
            self.item("The OnePlus ColorOS 17 update is proving to be a disappointment for fans", "9to5"),
            self.item("OnePlus Wants to Swap Out Google's Phone and Calendar Apps on ColorOS 17", "androidheadlines"),
        ]
        other = [
            self.item("ColorOS 17 AI features will require a subscription plan", "authority-media"),
            self.item("OnePlus 15 ColorOS 17 can automatically unlock your PC", "phonearena"),
        ]
        # Compare already-formed clusters: the new lead+noun pass must not
        # union two different ColorOS 17 stories. (Pairwise similarity on a
        # tiny ColorOS-only corpus is a poor stand-in for a full poll.)
        window = timedelta(hours=float(self.cfg["clustering"]["window_hours"]))
        merged = poster.merge_lead_noun_clusters(
            [poster.Cluster(items=swap), poster.Cluster(items=other)], window)
        self.assertEqual(len(merged), 2, [([it.title[:60] for it in cl.items]) for cl in merged])
        titles = {tuple(sorted(it.title for it in cl.items)) for cl in merged}
        self.assertIn(tuple(sorted(it.title for it in swap)), titles)
        self.assertIn(tuple(sorted(it.title for it in other)), titles)

    def test_ai_feature_skips_gemini_as_a_competitor_only(self) -> None:
        # Misfire: Gemini is the incumbent being challenged.
        vs = self.item("ChatGPT is eyeing Gemini's job on Android, with ability to make calls, send texts, and more")
        self.assertNotIn("ai_feature", vs.flags)
        redundant = self.item("Future ChatGPT update could make Gemini on Android redundant")
        self.assertNotIn("ai_feature", redundant.flags)
        # Real Gemini/AI-feature fluff still takes the -2. Weight is unchanged.
        fluff = self.item("The Gemini app is now available on lower-memory Android devices")
        self.assertIn("ai_feature", fluff.flags)
        self.assertEqual(fluff.flags["ai_feature"].lower(), "gemini")
        # Existing reserved-slot privacy story still combines privacy + Gemini penalty.
        privacy = self.item("Samsung privacy tool for Gemini")
        self.assertIn("ai_feature", privacy.flags)
        self.assertIn("privacy", privacy.flags)


class LeadMergeGateTests(PosterTestCase):
    """2026-11-28 tightening: #66's lead-entity merge glued unrelated stories
    (Android Auto AOD bug + adapter deal, Fold 8 deals + Fold 6 patch, S25 ban +
    flagship fans, iPhone Duo + AirDrop). Each must stay split now."""

    def full_pipeline(self, rows: list[tuple[str, str]], spread: float = 0.25) -> list[poster.Cluster]:
        items = [
            self.item(title, outlet, published=self.now - timedelta(hours=5 - i * spread))
            for i, (outlet, title) in enumerate(rows)
        ]
        sim = poster.prepare(items, self.cfg)
        clusters = poster.cluster_items(items, sim, self.cfg["clustering"])
        for cl in clusters:
            poster.score_cluster(cl, self.cfg, self.now)
        return clusters

    def assert_not_merged(self, clusters: list[poster.Cluster], *titles: str) -> None:
        for cl in clusters:
            have = [t for t in titles if any(t == it.title for it in cl.items)]
            self.assertLessEqual(len(have), 1, f"merged unrelated stories: {have}")
            self.assertEqual(cl.parts, [], cl.merge_why)

    def test_c006_android_auto_aod_bug_vs_adapter_deal(self) -> None:
        rows = [
            ("valnet", "Your Pixel's always-on display is going dark with Android Auto"),
            ("9to5", "The best wireless Android Auto + CarPlay adapter I\u2019ve used gets a rare discount for Black Friday"),
            ("androidheadlines", "Pixel phones have another bug, this time with Android Auto and AOD"),
        ]
        self.assertIsNone(poster.title_lead_entity(rows[0][1]))  # product line, not a lead
        clusters = self.full_pipeline(rows)
        self.assert_not_merged(clusters, rows[0][1], rows[1][1])
        self.assertFalse(any(c.big for c in clusters if len(c.outlets) < 3))

    def test_c008_fold_8_deals_vs_fold_6_patch(self) -> None:
        rows = [
            ("9to5", "Samsung\u2019s biggest Galaxy Z Fold 8 discounts yet are live, up to $900 for some"),
            ("androidheadlines", "Galaxy Z Fold 6 and Flip 6 November 2026 Patch Is Here \u2014 179 Fixes Included"),
            ("droidlife", "Galaxy Z Fold 8 and Z Fold 8 Ultra Hit $450 Off for Black Friday Without Trade-In"),
            ("androidheadlines", "Galaxy Z Fold 8 just hit $1,499, and RAM prices are why I wouldn't wait"),
            ("9to5", "I\u2019m so glad I didn\u2019t give up on the Galaxy Z Fold 8"),
            ("valnet", "The Samsung Galaxy Z Fold 8 is at its lowest price ever, now $1,499 on Amazon"),
        ]
        for _, title in rows:
            self.assertIsNone(poster.title_lead_entity(title), title)
        clusters = self.full_pipeline(rows)
        patch = [c for c in clusters if any("Patch Is Here" in it.title for it in c.items)]
        self.assertEqual(len(patch), 1)
        self.assertEqual(len(patch[0].items), 1, "Fold 6 patch story must stay on its own")

    def test_c090_s25_ban_vs_flagship_choice_paralysis(self) -> None:
        rows = [
            ("valnet", "Samsung's Galaxy S25 and S25 Ultra could be banned in the US after a patent ruling"),
            ("phonearena", "2027\u2019s flagship phone releases will give us Samsung and Apple fans choice paralysis"),
            ("phonearena", "The Galaxy S25 Ultra could soon disappear from US store shelves"),
            ("future", "Galaxy S25 Ultra could disappear from US shelves after Samsung loses patent battle"),
        ]
        clusters = self.full_pipeline(rows)
        fans = [c for c in clusters if any("choice paralysis" in it.title for it in c.items)]
        self.assertEqual(len(fans), 1)
        self.assertEqual(len(fans[0].items), 1, "flagship-fans opinion piece must not join the S25 ban story")

    def test_c098_apple_foldable_vs_airdrop_howto(self) -> None:
        rows = [
            ("phonearena", "Think iPhone Duo is expensive? Apple is working on a $5000 foldable"),
            ("yahoo", "Why AirDrop isn't working on your Apple devices (and how to fix it)"),
        ]
        self.assertIsNone(poster.title_lead_entity(rows[0][1]))  # Apple is a company
        clusters = self.full_pipeline(rows)
        self.assertEqual(len(clusters), 2)
        self.assert_not_merged(clusters, rows[0][1], rows[1][1])

    def test_c025_chatgpt_calls_texts_merges(self) -> None:
        # Live 2026-11-28 11:00 PT: two single-outlet clusters, same story.
        rows = [
            ("gsmarena", "ChatGPT for Android could soon make calls and send texts"),
            ("androidheadlines", "ChatGPT Could Soon Control Your Android Calls, SMS, and Music Playback Without Opening the App"),
        ]
        a, b = (self.item(title, outlet, published=self.now - timedelta(hours=4 + i * 0.5))
                for i, (outlet, title) in enumerate(rows))
        window = timedelta(hours=float(self.cfg["clustering"]["window_hours"]))
        merged = poster.merge_lead_noun_clusters(
            [poster.Cluster(items=[a]), poster.Cluster(items=[b])], window)
        self.assertEqual(len(merged), 1)
        cl = merged[0]
        poster.score_cluster(cl, self.cfg, self.now)
        self.assertEqual(sorted(cl.outlets), ["androidheadlines", "gsmarena"])
        self.assertIn("lead=chatgpt", cl.merge_why)
        self.assertFalse(cl.big)  # 2 outlets, rumor: never BIG

    def test_lead_must_be_specific_and_two_long_nouns_shared(self) -> None:
        for title in (
            "Samsung Galaxy S25 patent ruling", "Apple foldable", "Google Pixel leak", "Amazon Kindle deal",
            "Android Auto bug", "One UI 9.5 battery fix", "Galaxy AI features", "ColorOS 17 swap", "Gemini update",
        ):
            self.assertIsNone(poster.title_lead_entity(title), title)
        self.assertEqual(poster.title_lead_entity("ChatGPT calls on Android"), "chatgpt")
        self.assertEqual(poster.title_lead_entity("Samsung adds WhatsApp widget"), "whatsapp")
        # Never the lead, its compacted/stemmed form, short words, or filler.
        it = self.item("ChatGPT us z work calls Android voice")
        nouns = poster.item_key_nouns(it, "chatgpt")
        self.assertEqual(nouns, {"call", "android", "voic"})
        for bad in ("us", "z", "work", "chatgpt"):
            self.assertNotIn(bad, nouns)
        lead_android_auto = poster.item_key_nouns(self.item("Android Auto bug hits Maps"), "android auto")
        self.assertNotIn("androidauto", lead_android_auto)
        self.assertNotIn("auto", lead_android_auto)

        window = timedelta(hours=6)
        base = self.now - timedelta(hours=3)
        one = self.item("ChatGPT adds calls", "gsmarena", published=base)
        two = self.item("ChatGPT adds calls elsewhere", "phonearena", published=base)
        self.assertIsNone(poster._pair_merge_why(one, two, window, None))  # one shared noun
        three = self.item("ChatGPT voice calls reach Android", "valnet", published=base)
        four = self.item("ChatGPT voice calls on Android arrive", "androidheadlines", published=base)
        self.assertIn("shared=android,call,voic", poster._pair_merge_why(three, four, window, None))

    def test_framing_and_model_numbers_block_a_merge(self) -> None:
        window = timedelta(hours=6)
        base = self.now - timedelta(hours=3)

        def pair(t1: str, t2: str):
            return (self.item(t1, "gsmarena", published=base), self.item(t2, "valnet", published=base))

        a, b = pair("ChatGPT voice calls reach Android", "ChatGPT voice calls land on Android")
        self.assertEqual(len(poster.merge_lead_noun_clusters(
            [poster.Cluster(items=[a]), poster.Cluster(items=[b])], window)), 1)
        for flag in ("deal", "opinion", "listicle"):
            a, b = pair("ChatGPT voice calls reach Android", "ChatGPT voice calls land on Android")
            b.flags[flag] = flag
            out = poster.merge_lead_noun_clusters([poster.Cluster(items=[a]), poster.Cluster(items=[b])], window)
            self.assertEqual(len(out), 2, flag)

        p10, p11 = pair("ChatGPT voice calls reach Pixel 10 Android", "ChatGPT voice calls reach Pixel 11 Android")
        self.assertIsNone(poster._pair_merge_why(p10, p11, window, None))
        same_a, same_b = pair("ChatGPT voice calls reach Pixel 10 Android", "ChatGPT voice calls land on Pixel 10 Android")
        self.assertIsNotNone(poster._pair_merge_why(same_a, same_b, window, None))

        class GuardSim:
            def score(self, a, b):
                return 0.3, "ent=0.40 tok=0.30 resid=0.01 guard(same-product,different-story)"

        self.assertIsNone(poster._pair_merge_why(same_a, same_b, window, GuardSim()))

    def test_merged_cluster_is_not_big_on_merge_derived_outlets_alone(self) -> None:
        window = timedelta(hours=6)
        base = self.now - timedelta(hours=3)
        rows = [
            ("gsmarena", "ChatGPT voice calls reach Android"),
            ("valnet", "ChatGPT voice calls land on Android"),
            ("phonearena", "ChatGPT voice calls come to Android"),
        ]
        parts = [poster.Cluster(items=[self.item(t, o, published=base)]) for o, t in rows]
        merged = poster.merge_lead_noun_clusters(parts, window)
        self.assertEqual(len(merged), 1)
        cl = merged[0]
        poster.score_cluster(cl, self.cfg, self.now)
        self.assertEqual(len(cl.outlets), 3)
        self.assertGreaterEqual(cl.score, 6)
        self.assertFalse(cl.big, "3 single-outlet parts: BIG would rest on the merge alone")
        # Same story with one genuine 2-outlet part may still be BIG.
        part2 = poster.Cluster(items=[self.item(rows[0][1], rows[0][0], published=base),
                                      self.item("ChatGPT voice calls reach Android users", "yahoo", published=base)])
        part3 = poster.Cluster(items=[self.item(rows[2][1], rows[2][0], published=base)])
        merged2 = poster.merge_lead_noun_clusters([part2, part3], window)
        self.assertEqual(len(merged2), 1)
        poster.score_cluster(merged2[0], self.cfg, self.now)
        self.assertEqual(len(merged2[0].outlets), 3)
        self.assertTrue(merged2[0].big)

    def test_lead_merge_can_be_disabled_in_config(self) -> None:
        self.assertTrue(self.cfg["clustering"]["lead_merge"])
        items = [self.item("ChatGPT for Android could soon make calls and send texts", "gsmarena"),
                 self.item("ChatGPT Could Soon Control Your Android Calls, SMS, and Music Playback Without Opening the App",
                           "androidheadlines")]
        sim = poster.prepare(items, self.cfg)
        off = dict(self.cfg["clustering"], lead_merge=False)
        on = poster.cluster_items(items, sim, self.cfg["clustering"])
        split = poster.cluster_items(items, sim, off)
        self.assertLessEqual(len(on), len(split))


class ConfigTests(PosterTestCase):
    def test_feed_urls_from_the_2026_11_27_audit(self) -> None:
        by_id = {s["id"]: s for s in self.cfg["sources"]}
        self.assertEqual(
            by_id["keyword-android"]["url"],
            "https://blog.google/products-and-platforms/platforms/android/rss/",
        )
        self.assertEqual(
            by_id["keyword-devices"]["url"],
            "https://blog.google/products-and-platforms/devices/rss/",
        )
        self.assertEqual(by_id["keyword-devices"]["stale_hours"], 336)
        self.assertEqual(
            by_id["android-developers"]["url"],
            "https://developer.android.com/static/blog/atom.xml",
        )
        self.assertEqual(by_id["keyword-android"]["stale_hours"], 336)
        self.assertEqual(by_id["android-developers"]["stale_hours"], 336)
        studio = by_id["android-studio"]
        self.assertEqual(studio["url"], "https://androidstudio.googleblog.com/feeds/posts/default")
        self.assertTrue(studio["official"])
        self.assertTrue(studio["enabled"])
        self.assertIn("Canary", studio["require_pattern"])
        lineage = by_id["lineageos"]
        self.assertEqual(lineage["url"], "https://lineageos.org/feed.xml")
        self.assertEqual(lineage["stale_hours"], 2160)
        self.assertTrue(lineage["official"])
        self.assertTrue(lineage["enabled"])
        self.assertEqual(sum(1 for s in self.cfg["sources"] if s.get("enabled", True)), 24)
        nine_mac = by_id["9to5mac"]
        self.assertEqual(nine_mac["url"], "https://9to5mac.com/feed/")
        self.assertEqual(nine_mac["outlet"], "9to5")
        self.assertEqual(nine_mac["role"], "post")
        self.assertEqual(nine_mac["priority"], 2)
        self.assertEqual(nine_mac["routes_only"], ["apple"])
        macrumors = by_id["macrumors"]
        self.assertEqual(macrumors["url"], "https://feeds.macrumors.com/MacRumors-All")
        self.assertEqual(macrumors["outlet"], "macrumors")
        self.assertEqual(macrumors["routes_only"], ["apple"])
        sammobile = by_id["sammobile"]
        self.assertEqual(sammobile["url"], "https://www.sammobile.com/feed/")
        self.assertEqual(sammobile["role"], "corroborate")
        self.assertEqual(sammobile["priority"], 1)
        self.assertFalse(sammobile.get("routes_only"))

    def test_role_installs_an_explicit_file_list(self) -> None:
        tasks = yaml.safe_load(TASKS_PATH.read_text())
        v2 = next(
            task for task in tasks
            if isinstance(task.get("ansible.builtin.copy"), dict)
            and task["ansible.builtin.copy"].get("src") == "v2/{{ item }}"
        )
        self.assertEqual(v2["loop"], ["poster.py", "config.yaml", "README.md"])
        self.assertNotIn("test_poster.py", v2["loop"])


class ChangeCPenaltyTests(PosterTestCase):
    """Change C bugs: rumor leak matching, ai_feature coverage, topic_fatigue log token."""

    def flags(self, title: str) -> dict:
        return self.item(title).flags

    def test_leak_titles_are_rumors_case_insensitive(self) -> None:
        for title in (
            "New leak says vivo X500 Ultra will use a 1/1.12-inch telephoto sensor",
            "Samsung Galaxy S27 and S27+ color options leak",
            "Samsung Galaxy A58's chipset leaks",
            "Leaked Pixel 11 renders",
            "LEAK: Pixel 11 camera details",
            "New LEAK says the Pixel fold is coming",
        ):
            self.assertIn("rumor", self.flags(title), title)
            self.assertRegex(self.flags(title)["rumor"], r"(?i)leak")

    def test_memory_and_data_leak_are_not_rumors(self) -> None:
        for title in (
            "Android 16 memory leak drains Pixel batteries",
            "A data leak exposes Pixel user records",
            "Security leak in the Play Store app",
        ):
            self.assertNotIn("rumor", self.flags(title), title)

    def test_new_hedges_could_be_hiding_may_debut_could_face(self) -> None:
        hiding = "Samsung's Latest Video Could Be Hiding One UI 10 Design Hints — and It Looks Great"
        self.assertIn("rumor", self.flags(hiding))
        self.assertRegex(self.flags(hiding)["rumor"], r"(?i)could be hiding")
        for title in (
            "Pixel 11 may debut in August",
            "Galaxy S27 could debut at Unpacked",
            "Nothing Phone 4 might debut next month",
            "Galaxy S27 could face a delay",
        ):
            self.assertIn("rumor", self.flags(title), title)
        # Legal "could face a ban" stays in the "could be banned" bucket.
        patent = "Samsung’s Galaxy S25 series could face a US sales ban over a camera patent"
        self.assertNotIn("rumor", self.flags(patent))
        self.assertNotIn("rumor", self.flags(
            "Samsung Galaxy S25 and S25 Ultra could be banned in the US after a patent ruling"))

    def test_hard_leak_survives_a_non_hedged_cluster_mate(self) -> None:
        # Live 2026-11-30: GSMArena leak + PhoneArena writeup posted at score 4
        # because all-rumor dropped the -2.5. Hard leak terms must stick.
        vivo = self.cluster([
            self.item("New leak says vivo X500 Ultra will use a 1/1.12-inch telephoto sensor", "gsmarena"),
            self.item("The Vivo X500 Ultra with a bigger zoom sensor than its main cam will put Samsung and Apple to shame", "phonearena"),
        ])
        self.assertIn("rumor", vivo.flags)
        self.assertEqual(vivo.flags["rumor"].lower(), "leak")
        # 2 outlets (+4) + rumor (-2.5) = 1.5, below post_min_score.
        self.assertAlmostEqual(vivo.score, 1.5, places=2)
        self.assertFalse(vivo.big)

        s27 = self.cluster([
            self.item("Samsung Galaxy S27 and S27+ color options leak", "gsmarena"),
            self.item("Galaxy S27 and S27+ Are Coming in at Least Four Colors — Trade Records Just Confirmed Them", "androidheadlines"),
        ])
        self.assertIn("rumor", s27.flags)
        self.assertAlmostEqual(s27.score, 1.5, places=2)

        # Soft hedge + factual title still does not penalize the cluster.
        mixed = self.cluster([
            self.item("WhatsApp is adding eSIM support on Android", "9to5"),
            self.item("WhatsApp Could Soon add eSIM support on Android", "androidheadlines"),
        ])
        self.assertNotIn("rumor", mixed.flags)

        # Both titles already use leak words: still a rumor (and only once).
        a58 = self.cluster([
            self.item("Samsung Galaxy A58's chipset leaks", "gsmarena"),
            self.item("Samsung Galaxy A58 Leak Suggests Recycled Exynos Chip with a Minor Speed Bump", "androidheadlines"),
        ])
        self.assertIn("rumor", a58.flags)
        self.assertAlmostEqual(a58.score, 1.5, places=2)

    def test_ai_feature_matches_upgrade_features_agents_and_motorola(self) -> None:
        moto = "Motorola's big AI upgrade is rolling out to 21 phones, but is yours one of them?"
        self.assertIn("ai_feature", self.flags(moto))
        self.assertRegex(self.flags(moto)["ai_feature"], r"(?i)ai upgrade")
        moto_cl = self.cluster([self.item(moto, "phonearena")])
        self.assertIn("ai_feature", moto_cl.flags)
        # 1 outlet (+2) + rolling out (+1) + ai_feature (-2) = 1, below post_min_score.
        self.assertAlmostEqual(moto_cl.score, 1.0, places=2)

        for title in (
            "Here’s how much OnePlus could charge you for using ColorOS 17’s AI features",
            "Samsung Is Bringing AI Agents to Good Lock in One UI 9.5",
            "Samsung is building a private AI cloud that could make Galaxy AI far more powerful",
        ):
            self.assertIn("ai_feature", self.flags(title), title)

        # Bare "AI" / "AI training" are not ai_feature fluff.
        self.assertNotIn("ai_feature", self.flags(
            "Google Search will let you opt out of AI training while keeping your history"))
        self.assertNotIn("ai_feature", self.flags(
            "Global Smartphone Shipments Are Heading for a Record Drop in 2026 as AI Eats Up Memory Supply"))

        # Any-title: a Gemini headline in the cluster still applies -2.
        mixed = self.cluster([
            self.item("Samsung could let you turn off the AI watermark on your Galaxy AI-edited photos", "authority-media"),
            self.item("Samsung May Finally Let You Turn Off the Annoying AI Watermark on Edited Photos Like Gemini", "androidheadlines"),
        ])
        self.assertIn("ai_feature", mixed.flags)
        # 2 outlets (+4) + ai_feature (-2). "AI watermark" or "Galaxy AI" or Gemini.
        self.assertAlmostEqual(mixed.score, 2.0, places=2)

        # Competitor skip is unchanged.
        vs = self.item("ChatGPT is eyeing Gemini's job on Android, with ability to make calls, send texts, and more")
        self.assertNotIn("ai_feature", vs.flags)

    def test_topic_fatigue_applies_and_logs_underscore_token(self) -> None:
        first = self.item("Pixel 10 camera update starts rolling out", "9to5",
                          published=self.now - timedelta(hours=8))
        strong, _weak = poster.entities(first.title)
        self.assertTrue(strong)
        posted = [{
            "title": first.title,
            "url": first.url,
            "norm_url": first.norm_url,
            "cluster_urls": [first.norm_url],
            "toks": poster.tokens(first.title),
            "strong": sorted(strong),
            "weak": [],
            "evs": [],
            "primary_links": [],
            "posted_at": (self.now - timedelta(hours=6)).isoformat(),
            "when": (self.now - timedelta(hours=6)).isoformat(),
            "by": "AndroidNews(v2)",
            "source": "v2",
        }]
        follow = self.item("Pixel 10 gets a new battery calibration tool", "androidheadlines",
                           published=self.now - timedelta(hours=4))
        _to_post, decided = self.poll([follow], posted=posted)
        cl = next(c for c in decided if follow in c.items)
        self.assertTrue(any(part.startswith("topic_fatigue ") for part in cl.breakdown), cl.breakdown)
        # 1 outlet (+2) + topic_fatigue (-2). No keyword needed for the assertion.
        self.assertIn("topic_fatigue x1 -2", cl.breakdown)
        # A big story with the same product is exempt.
        big_items = [
            self.item("Pixel 10 officially launches worldwide", outlet,
                      published=self.now - timedelta(hours=4))
            for outlet in ("9to5", "engadget", "yahoo")
        ]
        # "launches" keyword + 3 outlets = 8, BIG, so no topic_fatigue.
        _to_post, decided = self.poll(big_items, posted=posted)
        big = next(c for c in decided if len(c.items) >= 3)
        self.assertTrue(big.big, self.explain(decided, _to_post))
        self.assertFalse(any("topic_fatigue" in part for part in big.breakdown), big.breakdown)


class PrivacyHardwarePhraseTests(PosterTestCase):
    """2026-12-12: bare "privacy" (+3) matched Samsung's "Privacy Display"
    hardware feature on a PhoneArena Galaxy S27 Ultra post and lifted it from
    2 to 5. Same class of slip as the Signal app-only exclusion. The screen
    phrases do not count; a real privacy term in the same title still does."""

    def flags(self, title: str) -> dict:
        return self.item(title).flags

    def test_hardware_screen_phrases_do_not_trigger_privacy(self) -> None:
        # The audit case: one outlet, no other bonus or penalty. Was 5, stays 2.
        plain = self.cluster([self.item(
            "Samsung Galaxy S27 Ultra gets a brighter panel", "phonearena")])
        hardware = self.cluster([self.item(
            "Samsung Galaxy S27 Ultra gets Privacy Display", "phonearena")])
        self.assertNotIn("privacy", hardware.flags)
        self.assertAlmostEqual(plain.score, 2.0, places=2)
        self.assertAlmostEqual(hardware.score, plain.score, places=2)

        for title in (
            "Samsung Galaxy S27 Ultra gets Privacy Display",
            "The Samsung Galaxy S27 Ultra will feature an upgraded privacy display",
            "Leak says Galaxy S27 Pro and Ultra will get different Privacy Displays",
            "Galaxy S27 Ultra reportedly gets upgraded Privacy Display",
            "PRIVACY DISPLAY comes to the Galaxy S27 Ultra",
            "Galaxy S26 gets a privacy screen",
            "Galaxy S26 ships privacy screens on the front",
            "Galaxy S26 ships with a privacy filter",
            "Galaxy S26 privacy filters cut the side view",
            "Galaxy S26 uses privacy glass on the front",
            "Galaxy S26 adds a privacy protector",
            "Galaxy S26 privacy protectors cover the panel",
            "The Galaxy S27 Pro's Privacy Display may be worse than the S27 Ultra's",
            # "eye tracking" is not a privacy term, so it does not rescue the phrase.
            "Galaxy S27 Ultra Privacy Display adds eye tracking",
        ):
            self.assertNotIn("privacy", self.flags(title), title)

        # The leak penalty is unchanged; only the privacy false positive is gone.
        leaked = self.flags(
            "Leak says Galaxy S27 Pro and Ultra will get different Privacy Displays")
        self.assertIn("rumor", leaked)
        self.assertNotIn("privacy", leaked)

    def test_real_privacy_stories_still_get_the_boost(self) -> None:
        cases = (
            # GrapheneOS is also a keyword bonus (+1) on top of privacy (+3).
            ("A new ROM blocks a new method on Android",
             "GrapheneOS blocks a new tracking method on Android", 4.0),
            ("Android ships a feature that limits ads",
             "Android privacy feature limits ad tracking", 3.0),
            ("Pixel messages gain a new lock",
             "Pixel messages gain end-to-end encryption", 3.0),
            ("Android gets a new default for messages",
             "Android gets encrypted messaging by default", 3.0),
            ("The Pixel 11 finally gets its camera-focused Android alternative",
             "The Pixel 11 finally gets its privacy-focused Android alternative", 3.0),
            ("Samsung ships a tool for Gemini",
             "Samsung privacy tool for Gemini", 3.0),
            ("Android app shielding expands",
             "Android privacy protection expands", 3.0),
        )
        for plain_title, real_title, delta in cases:
            plain = self.cluster([self.item(plain_title)])
            real = self.cluster([self.item(real_title)])
            self.assertIn("privacy", real.flags, real_title)
            self.assertNotIn("privacy", plain.flags, plain_title)
            self.assertAlmostEqual(real.score, plain.score + delta, places=2, msg=real_title)

        # "protection" and a hyphenated "privacy-focused" are not the hardware phrases.
        self.assertIn("privacy", self.flags("Android privacy protection expands"))
        self.assertIn("privacy", self.flags("privacy screening arrives on Android"))
        focused = self.flags("The Pixel 11 finally gets its privacy-focused Android alternative")
        self.assertEqual(focused["privacy"].lower(), "privacy")

    def test_hardware_phrase_plus_a_real_privacy_term_still_boosts(self) -> None:
        # The hardware phrase is not the hit. Another "privacy", or a different
        # privacy term later in the title, still earns the +3.
        second = self.flags(
            "Galaxy S27 Ultra Privacy Display raises separate privacy concerns")
        self.assertIn("privacy", second)
        self.assertEqual(second["privacy"].lower(), "privacy")
        self.assertNotIn("display", second["privacy"].lower())

        encrypted = self.flags(
            "Galaxy S27 Ultra Privacy Display adds end-to-end encryption")
        self.assertIn("privacy", encrypted)
        self.assertIn("encrypt", encrypted["privacy"].lower())

        messages = self.flags(
            "Galaxy S27 Ultra privacy screen ships with encrypted messaging")
        self.assertIn("privacy", messages)
        self.assertIn("encrypted", messages["privacy"].lower())

        graphene = self.flags(
            "GrapheneOS on the Galaxy S27 Ultra Privacy Display blocks tracking")
        self.assertIn("privacy", graphene)
        self.assertIn("grapheneos", graphene["privacy"].lower())

        # The hardware phrase comes first; the later GrapheneOS term still hits.
        later = self.flags(
            "Galaxy S27 Ultra Privacy Display gets a GrapheneOS port")
        self.assertIn("privacy", later)
        self.assertIn("grapheneos", later["privacy"].lower())

        # 2026-12-14 supersedes the #83 rule here: when any title in the cluster
        # names hardware screen privacy, the whole cluster gets no privacy +3.
        mixed = self.cluster([
            self.item("Samsung Galaxy S27 Ultra gets Privacy Display", "phonearena"),
            self.item("Android privacy feature limits ad tracking", "9to5"),
        ])
        only_hardware = self.cluster([
            self.item("Samsung Galaxy S27 Ultra gets Privacy Display", "phonearena"),
            self.item("Samsung Galaxy S27 Ultra gets a brighter panel", "9to5"),
        ])
        self.assertNotIn("privacy", mixed.flags)
        self.assertNotIn("privacy", only_hardware.flags)
        self.assertAlmostEqual(mixed.score, only_hardware.score, places=2)


class DealAndPrivacyFollowupTests(PosterTestCase):
    """2026-12-14, Mistake Not: deal posts reached 3.0 on the price keyword, and
    #83 missed "Privacy Mode" in a Privacy Display cluster plus an explainer
    that got the privacy +3 from "spyware"."""

    def flags(self, title: str) -> dict:
        return self.item(title).flags

    def test_cheapest_and_all_time_low_deals_are_excluded(self) -> None:
        titles = (
            "The Galaxy S26+ is at its cheapest price for months",
            "The Pixel Watch 5 LTE hits new all-time low price of $329",
        )
        for title in titles:
            it = self.item(title, "9to5")
            self.assertIn("deal", it.flags, title)
            self.assertNotIn("price", it.bonus, title)
            to_post, clusters = self.poll([self.item(title, "9to5")])
            self.assertEqual(to_post, [], title)
            self.assertTrue(clusters[0].skip.startswith("excluded (deal)"), clusters[0].skip)

        for title in (
            "THE GALAXY S26+ IS AT ITS CHEAPEST PRICE FOR MONTHS",
            "Pixel 11 gets $150 off at Best Buy",
            "Galaxy S26 hits a new low price",
            "Pixel Watch 5 all time low",
        ):
            self.assertIn("deal", self.flags(title), title)

        # Hyphenated "new low-light" is a camera story, not a deal.
        self.assertNotIn("deal", self.flags("Pixel 11 camera gets a new low-light mode"))

    def test_price_keyword_still_counts_when_not_a_deal(self) -> None:
        it = self.item("Google raises the price of the Pixel 11", "9to5")
        self.assertNotIn("deal", it.flags)
        self.assertIn("price", it.bonus)

    def test_privacy_mode_title_and_its_cluster_get_no_privacy_bonus(self) -> None:
        ah = "Galaxy S27 Ultra's Privacy Display 2.0 Is 40% Brighter With Privacy Mode On"
        aa = "Samsung\u2019s Privacy Display could get 40% brighter on the Galaxy S27 Ultra"
        self.assertNotIn("privacy", self.flags(ah))
        self.assertNotIn("privacy", self.flags("Galaxy S26 adds Privacy Modes"))
        alone = self.cluster([self.item(ah, "androidheadlines")])
        plain = self.cluster([self.item("Galaxy S27 Ultra gets 40% brighter", "androidheadlines")])
        self.assertNotIn("privacy", alone.flags)
        self.assertAlmostEqual(alone.score, plain.score, places=2)

        live = self.cluster([self.item(aa, "androidauthority"), self.item(ah, "androidheadlines")])
        no_privacy_words = self.cluster([
            self.item("Samsung\u2019s display could get 40% brighter on the Galaxy S27 Ultra", "androidauthority"),
            self.item("Galaxy S27 Ultra's display 2.0 is 40% brighter", "androidheadlines"),
        ])
        self.assertNotIn("privacy", live.flags)
        self.assertAlmostEqual(live.score, 4.0, places=2)
        self.assertAlmostEqual(live.score, no_privacy_words.score, places=2)

    def test_explainer_titles_get_no_privacy_bonus(self) -> None:
        title = "What's the difference between malware, spyware and ransomware?"
        it = self.item(title, "engadget")
        self.assertNotIn("privacy", it.flags)
        self.assertIn("malware", it.bonus)
        cl = self.cluster([it])
        self.assertNotIn("privacy", cl.flags)
        self.assertAlmostEqual(cl.score, 3.0, places=2)
        for t in (
            "What\u2019s the difference between a VPN and a privacy app on Android?",
            "What is GrapheneOS?",
            "How to stop spyware on Android",
        ):
            self.assertNotIn("privacy", self.flags(t), t)

    def test_real_privacy_stories_still_get_plus_three(self) -> None:
        for plain_title, real_title, delta in (
            ("A new ROM blocks a new method on Android",
             "GrapheneOS blocks a new tracking method on Android", 4.0),
            ("Android ships a feature that limits ads",
             "Android privacy feature limits ad tracking", 3.0),
            ("Pixel messages gain a new lock",
             "Pixel messages gain end-to-end encryption", 3.0),
        ):
            plain = self.cluster([self.item(plain_title)])
            real = self.cluster([self.item(real_title)])
            self.assertIn("privacy", real.flags, real_title)
            self.assertAlmostEqual(real.score, plain.score + delta, places=2, msg=real_title)


class S27EventFollowupTests(PosterTestCase):
    """2026-12-04: the Galaxy S27 price / January-launch leak cluster (7 outlets,
    score 11.5-12.5) was skipped as "already in !android (post 49390579): same
    story sim 0.54 ... +event(leak)" against the Dec 3 S27 Privacy Display leak.
    Same device, different event: a follow-up, not a duplicate."""

    PRIVACY_POST_ID = 49390579
    PRIVACY_POST = "Leak says Galaxy S27 Pro and Ultra will get different Privacy Displays"
    PRIVACY_URL = "https://www.androidauthority.com/galaxy-s27-privacy-display-leak/"
    # Live Dec 3 Privacy Display cluster (hours before self.now).
    PRIVACY_ROWS = (
        (29.0, "authority-media", PRIVACY_POST),
        (28.6, "future", "The Samsung Galaxy S27 Ultra will feature an upgraded privacy display, leak claims"),
        (27.2, "9to5", "Galaxy S27 Ultra reportedly gets upgraded Privacy Display, smaller Pro does not"),
        (24.6, "valnet", "The Galaxy S27 Pro's Privacy Display may be worse than the S27 Ultra's"),
        (20.6, "gsmarena", "Leakster: the Galaxy S27 Pro and S27 Ultra will have different versions of Privacy Display"),
    )
    # Live Dec 3-4 price / launch leak cluster, the miss.
    PRICE_ROWS = (
        (12.6, "gsmarena", "Samsung Galaxy S27 series prices for Europe leak"),
        (10.8, "authority-media", "New Samsung leak suggests Galaxy S27 and more could launch in January"),
        (10.2, "phonearena", "The latest prices tipped for Samsung's Galaxy S27 family are not THAT bad... all things considered"),
        (9.3, "authority-media", "Galaxy S27 prices may have leaked, and the Pro looks dangerously close to Ultra territory"),
        (6.0, "valnet", "Galaxy S27 Ultra gets price hike in leaked prices, while the Pro looks pointless"),
        (5.7, "androidheadlines", "Samsung Could Return to a January Launch With Galaxy S27"),
        (5.2, "phonearena", "New leaks suggest Galaxy S27 Ultra might lose an exclusive edge over the S27 Pro"),
        (4.9, "androidheadlines", "Galaxy S27 Series Is Getting a Price Hike, If a New Leak Is Accurate"),
        (3.6, "future", "Samsung Galaxy S27 price leak suggests another expensive year for Android phones"),
        (3.0, "9to5", "Galaxy S27 prices allegedly leak with more expensive Ultra and a pricey Pro"),
    )

    def rows_to_items(self, rows) -> list[poster.Item]:
        out = []
        for hours, outlet, title in rows:
            url = self.PRIVACY_URL if title == self.PRIVACY_POST else None
            out.append(self.item(title, outlet, published=self.now - timedelta(hours=hours), url=url))
        return out

    def privacy_record(self) -> dict:
        rec = self.record(self.PRIVACY_POST, by="AndroidNews", post_id=self.PRIVACY_POST_ID,
                          url=self.PRIVACY_URL)
        rec["evs"] = sorted(poster.events(self.PRIVACY_POST))
        strong, weak = poster.entities(self.PRIVACY_POST)
        rec["strong"], rec["weak"] = sorted(strong), sorted(weak)
        return rec

    def test_leak_is_not_an_event_family(self) -> None:
        self.assertIn("leak", poster.events(self.PRIVACY_POST))
        self.assertEqual(poster.event_families(self.PRIVACY_POST), set())
        self.assertEqual(poster.event_families("Samsung Galaxy S27 series prices for Europe leak"), {"price"})
        # announce and release are one launch family
        self.assertEqual(poster.event_families("Samsung announces the Galaxy S27"), {"launch"})
        self.assertEqual(poster.event_families("Galaxy S27 launches in the US"), {"launch"})

    def test_s27_price_leak_is_not_already_in_android_against_privacy_display(self) -> None:
        privacy = self.rows_to_items(self.PRIVACY_ROWS)
        price = self.rows_to_items(self.PRICE_ROWS)
        items = privacy + price
        rec = self.privacy_record()
        sim = poster.prepare(items, self.cfg)
        # The similarity layer alone still says "same story" for some price
        # items (the +event(leak) bonus); the follow-up rule must stop it.
        best = max(sim.score(it, rec)[0] for it in price)
        self.assertGreaterEqual(best, float(self.cfg["clustering"]["dedupe_threshold"]))

        price_cl = poster.Cluster(items=price)
        self.assertEqual(poster.cluster_event_families(price_cl), {"price"})
        self.assertIsNone(poster.community_hit(price_cl, [rec], sim, 0.5, 0.8))
        self.assertIsNone(poster.dedupe_hit(price_cl, [rec], sim, 0.5, "we posted"))
        # Even a similarity that always matches does not dedupe a new event.
        self.assertIsNone(poster.community_hit(price_cl, [rec], HighSim(), 0.5, 0.8))

        posted = [dict(rec, url=self.PRIVACY_URL, cluster_urls=[self.PRIVACY_URL],
                       posted_at=(self.now - timedelta(hours=28)).isoformat(),
                       when=(self.now - timedelta(hours=28)).isoformat(),
                       by="AndroidNews(v2)", source="v2")]
        to_post, clusters = self.poll(items, posted=posted, lemmy=[rec])
        price_titles = {t for _, _, t in self.PRICE_ROWS}
        privacy_titles = {t for _, _, t in self.PRIVACY_ROWS}
        for cl in clusters:
            have = {it.title for it in cl.items}
            self.assertFalse(have & price_titles and have & privacy_titles,
                             f"price leak merged into the Privacy Display cluster: {sorted(have)}")
        price_cls = [c for c in clusters if any(it.title in price_titles for it in c.items)]
        self.assertTrue(price_cls, self.explain(clusters, to_post))
        for cl in price_cls:
            if cl.skip:
                self.assertNotIn(str(self.PRIVACY_POST_ID), cl.skip, cl.skip)
                self.assertNotIn("same story", cl.skip, cl.skip)
        main = max(price_cls, key=lambda c: len(c.items))
        self.assertGreaterEqual(len(main.outlets), 5, self.explain(clusters, to_post))
        self.assertIn(main, to_post, self.explain(clusters, to_post))
        # The old story itself is still skipped on its own link.
        privacy_cls = [c for c in clusters if any(it.title == self.PRIVACY_POST for it in c.items)]
        self.assertEqual(len(privacy_cls), 1)
        self.assertIn("same link", privacy_cls[0].skip or "")

    def test_same_price_leak_from_two_outlets_still_clusters_and_dedupes(self) -> None:
        a = self.item("Samsung Galaxy S27 series prices for Europe leak", "gsmarena",
                      published=self.now - timedelta(hours=6))
        b = self.item("Galaxy S27 prices allegedly leak with more expensive Ultra and a pricey Pro", "9to5",
                      published=self.now - timedelta(hours=5))
        filler = [self.item(t, o, published=self.now - timedelta(hours=7)) for o, t in (
            ("valnet", "Pixel 11 camera update starts rolling out"),
            ("phonearena", "OnePlus 16 gets a bigger battery"),
            ("future", "WhatsApp adds travel eSIMs"),
        )]
        sim = poster.prepare([a, b] + filler, self.cfg)
        clusters = poster.cluster_items([a, b] + filler, sim, self.cfg["clustering"])
        together = [c for c in clusters if a in c.items]
        self.assertEqual(len(together), 1)
        self.assertIn(b, together[0].items, [[i.title for i in c.items] for c in clusters])

        # A later outlet on the same price leak, against our earlier price post.
        later = poster.Cluster(items=[self.item(
            "Galaxy S27 Ultra gets price hike in leaked prices, while the Pro looks pointless", "valnet",
            published=self.now - timedelta(hours=1))])
        rec = self.record(b.title, by="AndroidNews", post_id=49999001, url=b.norm_url)
        rec["evs"] = sorted(poster.events(b.title))
        sim = poster.prepare([a, b] + later.items + filler, self.cfg)
        self.assertFalse(poster.is_event_followup(poster.cluster_event_families(later), rec))
        hit = poster.community_hit(later, [rec], sim, 0.5, 0.8)
        self.assertIsNotNone(hit)
        self.assertIn("49999001", hit)
        self.assertIsNotNone(poster.dedupe_hit(later, [rec], sim, 0.5, "we posted"))
        # Same-URL still wins regardless of events.
        again = poster.Cluster(items=[self.item("Samsung Galaxy S27 prices: everything we know", "9to5",
                                                url=b.url)])
        self.assertIn("same link", poster.community_hit(again, [rec], ZeroSim(), 0.5, 0.8))

    def test_privacy_display_coverage_still_dedupes_against_the_privacy_post(self) -> None:
        rec = self.privacy_record()
        late = poster.Cluster(items=[self.item(
            "Galaxy S27 Ultra reportedly gets upgraded Privacy Display, smaller Pro does not", "9to5",
            url="https://9to5google.com/s27-privacy-display/")])
        self.assertEqual(poster.cluster_event_families(late), set())
        hit = poster.community_hit(late, [rec], HighSim(), 0.5, 0.8)
        self.assertIsNotNone(hit)
        self.assertIn(str(self.PRIVACY_POST_ID), hit)

    def test_plain_announcement_post_still_dedupes_its_rollout_coverage(self) -> None:
        # Live 2026-11: "Introducing Gemini 4 Live ..." has no event words; its
        # "rolls out" coverage must stay a duplicate.
        rec = self.record("Introducing Gemini 4 Live and Gemini 4 Live Translate", post_id=49999002)
        cl = poster.Cluster(items=[
            self.item("Google rolls out Gemini 4 Live, cutting voice response times", "9to5"),
            self.item("Google says its new Gemini 4 voice model is faster", "valnet"),
        ])
        self.assertEqual(poster.cluster_event_families(cl), {"launch"})
        self.assertFalse(poster.is_event_followup({"launch"}, rec))
        self.assertIsNotNone(poster.community_hit(cl, [rec], HighSim(), 0.5, 0.8))

    def test_pr66_overmerge_stays_fixed(self) -> None:
        # S27 price leak and Privacy Display leak share Galaxy S27 + "leak":
        # the lead-entity merge must not union them.
        window = timedelta(hours=float(self.cfg["clustering"]["window_hours"]))
        privacy = self.rows_to_items(self.PRIVACY_ROWS[-1:])
        price = self.rows_to_items(self.PRICE_ROWS[:1])
        for it in privacy + price:
            self.assertIsNone(poster.title_lead_entity(it.title), it.title)
        merged = poster.merge_lead_noun_clusters(
            [poster.Cluster(items=privacy), poster.Cluster(items=price)], window)
        self.assertEqual(len(merged), 2)
        # #67 regressions: c090 S25 ban vs flagship fans stays split.
        rows = [
            ("valnet", "Samsung's Galaxy S25 and S25 Ultra could be banned in the US after a patent ruling"),
            ("phonearena", "2027\u2019s flagship phone releases will give us Samsung and Apple fans choice paralysis"),
            ("phonearena", "The Galaxy S25 Ultra could soon disappear from US store shelves"),
            ("future", "Galaxy S25 Ultra could disappear from US shelves after Samsung loses patent battle"),
        ]
        items = [self.item(t, o, published=self.now - timedelta(hours=5 - i * 0.25))
                 for i, (o, t) in enumerate(rows)]
        sim = poster.prepare(items, self.cfg)
        clusters = poster.cluster_items(items, sim, self.cfg["clustering"])
        fans = [c for c in clusters if any("choice paralysis" in it.title for it in c.items)]
        self.assertEqual(len(fans), 1)
        self.assertEqual(len(fans[0].items), 1)
        # #66's positive case still merges into one 4-outlet cluster.
        chat = [self.item(t, o, published=self.now - timedelta(hours=4 - i * 0.25))
                for i, (o, t) in enumerate(ClusteringAndScoringFollowupTests.CHATGPT_TITLES)]
        sim = poster.prepare(chat, self.cfg)
        clusters = poster.cluster_items(chat, sim, self.cfg["clustering"])
        self.assertEqual(len(clusters), 1)
        self.assertEqual(len({it.outlet for it in clusters[0].items}), 4)


if __name__ == "__main__":
    unittest.main()


class StaleSourceDedupeTests(PosterTestCase):
    """2026-12-07: "The first beta of Android 18" (developer.android.com) posted
    at 09:00 PT, repeating our 12-04 14:00 PT post about the same beta. The
    cluster was two fresh articles (Android Headlines 07:25, Android Central
    08:45) that cite the developer.android.com post. The link came from
    OFFICIAL_INDEX (the android-developers feed, stale_hours 336), not from the
    cluster's items, and our 12-04 post was 67 h old, outside the 48 h window."""

    OFFICIAL_URL = "https://developer.android.com/blog/posts/the-first-beta-of-android-18"
    OFFICIAL_TITLE = "The first beta of Android 18"
    OLD_TITLE = "Google rolling out Android 18 Beta 1 for Pixel"
    OLD_URL = "https://9to5google.com/2026/12/04/android-18-beta-1-pixel/"

    def official_item(self, hours_old: float = 65.0) -> poster.Item:
        src = {"id": "android-developers", "name": "Android Developers Blog", "outlet": "google",
               "official": True, "role": "post", "priority": 3}
        it = poster.make_item(src, self.OFFICIAL_TITLE, self.OFFICIAL_URL,
                              self.now - timedelta(hours=hours_old))
        self.clf.classify(it)
        return it

    def citing_item(self, title: str, outlet: str, hours_ago: float) -> poster.Item:
        self._n += 1
        # Android Headlines and Android Central are role: corroborate, priority 1
        # in config.yaml, so the official page is still the only link. A priority-2
        # outlet article would now be linked instead (2026-12-15, link_choice).
        src = {"id": f"{outlet}-{self._n}", "name": outlet, "outlet": outlet,
               "official": False, "role": "corroborate", "priority": 1}
        body = f'<p>Details in <a href="{self.OFFICIAL_URL}">the developer blog</a>.</p>'
        it = poster.make_item(src, title, f"https://example.com/{outlet}/{self._n}",
                              self.now - timedelta(hours=hours_ago), body)
        self.clf.classify(it)
        return it

    def fresh_items(self) -> list[poster.Item]:
        return [
            self.citing_item("Android 18 Release Date and Beta Timeline for Pixel Phones", "androidheadlines", 2.6),
            self.citing_item("Android 18 beta lands early: who gets it and what it brings", "future", 1.3),
        ]

    def old_record(self, hours_ago: float, primary: list[str] | None = None) -> dict:
        when = self.now - timedelta(hours=hours_ago)
        return {
            "title": self.OLD_TITLE,
            "url": self.OLD_URL,
            "norm_url": poster.normalize_url(self.OLD_URL),
            # the post link and its cluster's articles, but not the official page
            "cluster_urls": [poster.normalize_url(self.OLD_URL)],
            "toks": poster.tokens(self.OLD_TITLE),
            "strong": [], "weak": [], "evs": [],
            "primary_links": [self.OFFICIAL_URL] if primary is None else primary,
            "score": 6.0, "big": False, "outlets": ["9to5", "authority-media"],
            "posted_at": when.isoformat(), "when": when.isoformat(),
            "by": "AndroidNews(v2)", "source": "v2",
        }

    def skips(self, clusters) -> list[str]:
        return [cl.skip or "" for cl in clusters]

    def test_repro_posts_the_stale_official_link_without_a_record(self) -> None:
        """Baseline: with no memory of the earlier post the official link posts."""
        items = self.fresh_items() + [self.official_item()]
        to_post, clusters = self.poll(items)
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))
        self.assertEqual(to_post[0].post_url, self.OFFICIAL_URL)

    def test_record_older_than_the_window_that_cited_the_link_suppresses(self) -> None:
        items = self.fresh_items() + [self.official_item()]
        retained = [self.old_record(65)]
        to_post, clusters = self.poll(items, posted=retained)
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        self.assertTrue(any(s.startswith("duplicate source") for s in self.skips(clusters)),
                        self.explain(clusters, to_post))

    def test_record_that_never_cited_the_link_does_not_suppress(self) -> None:
        items = self.fresh_items() + [self.official_item()]
        retained = [self.old_record(65, primary=[])]
        to_post, clusters = self.poll(items, posted=retained)
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))

    def test_old_record_in_cluster_urls_also_matches(self) -> None:
        rec = self.old_record(65, primary=[])
        rec["cluster_urls"].append(poster.normalize_url(self.OFFICIAL_URL))
        to_post, clusters = self.poll(self.fresh_items() + [self.official_item()], posted=[rec])
        self.assertEqual(to_post, [], self.explain(clusters, to_post))

    def test_the_link_check_is_url_only_beyond_the_window(self) -> None:
        """Retention past 48 h must not turn on title/similarity dedupe: a fresh
        story with the same words as a 4-day-old post still posts."""
        old = self.old_record(96, primary=[])
        old["title"] = "Android 18 Release Date and Beta Timeline for Pixel Phones"
        old["toks"] = poster.tokens(old["title"])
        to_post, clusters = self.poll(self.fresh_items() + [self.official_item()], posted=[old])
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))

    def test_stale_source_hit_ignores_records_inside_the_window(self) -> None:
        cl = poster.Cluster(items=[])
        cl.post_url = self.OFFICIAL_URL
        window = timedelta(hours=48)
        inside = self.old_record(10)
        outside = self.old_record(65)
        self.assertIsNone(poster.stale_source_hit(cl, [inside], self.now, window))
        self.assertIn("duplicate source", poster.stale_source_hit(cl, [outside], self.now, window) or "")
        cl.post_url = "https://example.com/other"
        self.assertIsNone(poster.stale_source_hit(cl, [outside], self.now, window))

    def test_in_window_posts_still_drive_the_normal_dedupe(self) -> None:
        """Unchanged: a record inside the window is checked by the existing
        layers; the new check stays out of the way."""
        rec = self.old_record(10)
        to_post, clusters = self.poll(self.fresh_items() + [self.official_item()], posted=[rec])
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        self.assertFalse(any(s.startswith("duplicate source") for s in self.skips(clusters)))

    def test_retention_config(self) -> None:
        sched = self.cfg["schedule"]
        self.assertGreaterEqual(float(sched["state_retain_hours"]), float(sched["dedupe_hours"]))
        state = {"posted": [self.old_record(65), self.old_record(400)]}
        poster.prune_state(state, self.now, float(sched["state_retain_hours"]))
        self.assertEqual(len(state["posted"]), 1)
        state = {"posted": [self.old_record(65), self.old_record(400)]}
        poster.prune_state(state, self.now, float(sched["dedupe_hours"]))
        self.assertEqual(state["posted"], [])


class RolloutIsGenericTests(PosterTestCase):
    """2026-12-07 07:15Z: Android Authority's "GrapheneOS delays stable Android 17
    QPR2 rollout over bootloop bug" (single outlet, score 7.0) was skipped as
    "already in !android (post 49518527): rare stems 17, rollout" against our
    ColorOS 17 December rollout schedule post. "rollout" is a news verb, not a
    story word, like "release"."""

    GRAPHENE = "GrapheneOS delays stable Android 17 QPR2 rollout over bootloop bug"
    COLOROS = "Here's the ColorOS 17 December rollout schedule for Oppo, OnePlus, and Realme"

    def test_shared_17_and_rollout_is_not_the_same_story(self) -> None:
        self.assertEqual(poster.rare_stem_overlap(self.GRAPHENE, self.COLOROS), set())

    def test_rollout_still_counts_with_a_real_story_word(self) -> None:
        a = "Samsung One UI 9.5 beta rollout expands to Galaxy S25"
        b = "One UI 9.5 beta rollout expands to more Galaxy S25 phones"
        self.assertTrue(poster.rare_stem_overlap(a, b))


class GsmarenaSoloPenaltyTests(PosterTestCase):
    """2026-12-07 Sleeper item (b): ordinary (non-BIG) clusters whose only
    outlet is GSMArena get -1 until a second independent outlet joins.
    Feed id and outlet id are both `gsmarena`. Bare could / debut +1 are
    separate items and are not changed here."""

    TITLE_ONE_KW = "Xiaomi 18 to debut on December 10, new color option revealed"
    TITLE_TWO_KW = "Xiaomi 18 launches on December 10 and the stable rollout begins"
    TITLE_PLAIN = "Honor Choice T20 launches with a bigger battery"

    def test_config_names_the_gsmarena_outlet(self) -> None:
        by_id = {s["id"]: s for s in self.cfg["sources"]}
        self.assertEqual(by_id["gsmarena"]["outlet"], "gsmarena")
        self.assertTrue(by_id["gsmarena"]["enabled"])
        rule = self.cfg["scoring"]["solo_outlet_penalty"]
        self.assertEqual(float(rule["points"]), -1.0)
        self.assertEqual(rule["outlets"], ["gsmarena"])

    def test_gsmarena_only_with_one_keyword_falls_below_the_floor(self) -> None:
        # 1 outlet x2 + 1 keyword = 3.0, then -1 -> 2.0 < post_min_score.
        cl = self.cluster([self.item(self.TITLE_ONE_KW, outlet="gsmarena")])
        self.assertEqual(cl.outlets, ["gsmarena"])
        self.assertFalse(cl.big)
        self.assertEqual(cl.score, 2.0)
        self.assertTrue(any(p.startswith("solo_gsmarena -1") for p in cl.breakdown), cl.breakdown)
        to_post, clusters = self.poll(cl.items)
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        self.assertTrue(any((c.skip or "").startswith("score 2.0 < 3.0") for c in clusters),
                        self.explain(clusters, to_post))

    def test_gsmarena_only_with_two_keywords_still_posts(self) -> None:
        # 1 outlet x2 + 2 keywords = 4.0, then -1 -> 3.0, at the floor.
        cl = self.cluster([self.item(self.TITLE_TWO_KW, outlet="gsmarena")])
        self.assertEqual(cl.score, 3.0)
        self.assertFalse(cl.big)
        to_post, clusters = self.poll(cl.items)
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))

    def test_a_second_outlet_drops_the_penalty(self) -> None:
        items = [
            self.item(self.TITLE_ONE_KW, outlet="gsmarena"),
            self.item("Xiaomi 18 will debut on December 10 in a new color", outlet="9to5"),
        ]
        cl = self.cluster(items)
        self.assertEqual(sorted(cl.outlets), ["9to5", "gsmarena"])
        self.assertEqual(cl.score, 5.0)  # 2 outlets x2 + 1 keyword
        self.assertFalse(any("solo_gsmarena" in p for p in cl.breakdown), cl.breakdown)
        to_post, clusters = self.poll(items)
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))

    def test_other_single_outlets_are_not_penalized(self) -> None:
        cl = self.cluster([self.item(self.TITLE_ONE_KW, outlet="9to5")])
        self.assertEqual(cl.outlets, ["9to5"])
        self.assertEqual(cl.score, 3.0)
        self.assertFalse(any("solo_" in p for p in cl.breakdown), cl.breakdown)

    def test_official_plus_gsmarena_is_still_gsmarena_only(self) -> None:
        # official_counts_as_outlet is false, so official is not a second outlet.
        official = self.item(self.TITLE_ONE_KW, outlet="google")
        official.official = True
        gs = self.item(self.TITLE_ONE_KW, outlet="gsmarena")
        cl = self.cluster([official, gs])
        self.assertEqual(cl.outlets, ["gsmarena"])
        self.assertTrue(cl.official)
        # 1 outlet x2 + official +2 + 1 keyword - 1 solo = 4.0
        self.assertEqual(cl.score, 4.0)
        self.assertTrue(any(p.startswith("solo_gsmarena -1") for p in cl.breakdown), cl.breakdown)

    def test_big_clusters_are_exempt(self) -> None:
        self.cfg["scoring"]["big_min_outlets"] = 1
        # Force a BIG score without a second news outlet: official + 2 keywords
        # would be 2+2+2=6, but official + gsmarena also gets the solo penalty
        # if applied before the BIG check. The penalty must run after cl.big.
        official = self.item("Xiaomi 18 launches and the stable rollout begins", outlet="google")
        official.official = True
        gs = self.item(self.TITLE_TWO_KW, outlet="gsmarena")
        cl = self.cluster([official, gs])
        self.assertEqual(cl.outlets, ["gsmarena"])
        self.assertTrue(cl.big, cl.breakdown)
        self.assertEqual(cl.score, 6.0)  # unpenalized
        self.assertFalse(any("solo_gsmarena" in p for p in cl.breakdown), cl.breakdown)


# --------------------------------------------------------------------------
# Sleeper 12-09 audit fixes: real titles from the 2026-12-09 poster.log.
# --------------------------------------------------------------------------

GRAPHENE = "GrapheneOS Messaging app gets better defense against phishing links, plus some Pixel Tablet love"
S26_DEFENCE = ("Samsung built its coolest Galaxy S26 variant, but you can't buy it",
               "Samsung Just Announced a Galaxy S26 Variant Built for Soldiers")
MOTO_LENOVO = ("Motorola\u2019s Pantone partnership is expanding to Lenovo laptops, tablets, and desktop PCs",
               "Motorola's Pantone Partnership Is Expanding to Lenovo Laptops, Tablets and PCs")
# A 2-outlet Android story used as the stand-in bypass story in the queue tests.
# The Moto/Lenovo titles above are not Android since the OEM PC filter (2026-12-09),
# so they cannot play that role any more.
BYPASS_PAIR = ("Samsung Galaxy S25 series gets a new camera feature in One UI",
        "Samsung adds a new camera feature to the Galaxy S25 series in One UI")
ONE_UI_9_LIST = "Samsung\u2019s new One UI 9 update list leaves out the Galaxy S23 FE, but there\u2019s still hope"
WHATSAPP_SCAM = ("WhatsApp Gets Privacy-Friendly Scam Warnings That Run Locally on Your Phone\u2014Here Is How to",
                 "WhatsApp introduces a new feature to warn users about scams")
S27_COULD_DEBUT = "Galaxy S27 series could debut with two exciting iPhone-inspired upgrades, and here's your first look"
S27_DYNAMIC_ISLAND = "Samsung Is Adding Its Own Dynamic Island to Galaxy S27 \u2014 Here's a First Look"
S27_MAY_DEBUT = "Samsung\u2019s Own Take on Apple\u2019s Dynamic Island May Debut on the Galaxy S27 Series"
NANO_BANANA_POST = ("Google launches Nano Banana 3 with precise image editing, "
                    "transparent backgrounds, and 8K")
NOTEBOOK_COMICS = "Gemini Notebook can now turn your notes into comics with Nano Banana 3"
NOTEBOOK_TRICK = "Gemini Notebook\u2019s latest trick turns your notes into a comic book"
NOTEBOOK_REDESIGN = "Gemini Notebook for Android gets Neural Expressive redesign & 'Comics' generation"
NANO_BANANA_STYLE = "Google\u2019s Nano Banana 3 AI image generator can match your custom style"
NANO_BANANA_RELEASE = "Google Releases Nano Banana 3"
NOTHING_EAR_9TO5 = ("Nothing Ear (note) and Essential pair high-quality earbuds with an AI pin-like "
                    "device, starts at $199")
NOTHING_EAR_AA = "Nothing announces its Ear note AI note-taking earbuds for $199"


def poster_rank(cl: poster.Cluster, cfg: dict, now: datetime) -> float:
    hours = (now - cl.first_published).total_seconds() / 3600
    return cl.score - float(cfg["schedule"]["age_decay_per_hour"]) * hours


class BypassQueueTests(PosterTestCase):
    """Fix 1 (Sleeper 2026-12-09): a cap or gap bypass must never post past a
    higher-ranked queued story. GrapheneOS Messaging (score 6, privacy, one
    outlet, rank ~5.2) sat queued while Galaxy S26 Defence (4.84) and then
    Moto/Lenovo (3.19) took the bypass."""

    def setUp(self) -> None:
        super().setUp()
        sched = self.cfg["schedule"]
        self.cap = int(sched["rolling_cap_24h"])
        self.hard = self.cap + int(sched["big_overflow"])
        self.assertEqual((self.cap, self.hard), (8, 10))

    two_outlet = ScheduleTests.two_outlet

    def graphene(self, hours: float = 9) -> poster.Item:
        return self.item(GRAPHENE, "authority-media", published=self.now - timedelta(hours=hours))

    def test_cap_bypass_slot_goes_to_the_higher_ranked_queued_story(self) -> None:
        # GrapheneOS is privacy score 6, so once the cap is full it overflows
        # on its own; the lower-ranked pair waits behind one-per-poll.
        graphene = self.graphene()
        s26 = self.two_outlet(S26_DEFENCE[0], ("androidheadlines", "valnet"), hours=6)
        s26[1].title = S26_DEFENCE[1]
        posted = self.v2_posts(self.cap)  # rolling cap full
        to_post, clusters = self.poll([graphene] + s26, posted)
        why = self.explain(clusters, to_post)
        self.assertEqual(len(to_post), 1, why)
        self.assertEqual(to_post[0].items[0].title, GRAPHENE, why)
        self.assertIn("privacy", to_post[0].flags)
        self.assertIn("cap bypass", to_post[0].decision)
        held = [c for c in clusters if c.items[0].title == S26_DEFENCE[0]]
        self.assertEqual(len(held), 1, why)
        self.assertIn("one ordinary post per poll", held[0].skip)

    def test_gap_bypass_slot_goes_to_the_higher_ranked_queued_story(self) -> None:
        # Second poll of the morning: S26 Defence is posted, GrapheneOS queued,
        # the rolling cap still full (9 of 10) and the gap closed. Moto/Lenovo
        # must not take the cap-and-gap bypass past GrapheneOS.
        graphene = self.graphene()
        moto = self.two_outlet(BYPASS_PAIR[0], ("authority-media", "androidheadlines"), hours=8)
        moto[1].title = BYPASS_PAIR[1]
        posted = self.v2_posts(self.cap + 1, hours_ago=0.5)
        to_post, clusters = self.poll([graphene] + moto, posted)
        why = self.explain(clusters, to_post)
        self.assertEqual(len(to_post), 1, why)
        self.assertEqual(to_post[0].items[0].title, GRAPHENE, why)
        self.assertIn("min gap bypass", to_post[0].decision)
        self.assertIn("cap bypass", to_post[0].decision)
        held = [c for c in clusters if c.items[0].title == BYPASS_PAIR[0]]
        self.assertIn("bypass slot went to higher-ranked", held[0].skip, why)

    def test_the_bypass_story_still_posts_when_it_is_the_top_of_the_queue(self) -> None:
        moto = self.two_outlet(BYPASS_PAIR[0], ("authority-media", "androidheadlines"), hours=4)
        one_ui = self.item(ONE_UI_9_LIST, "authority-media", published=self.now - timedelta(hours=1))
        to_post, clusters = self.poll(moto + [one_ui], self.v2_posts(self.cap))
        why = self.explain(clusters, to_post)
        self.assertEqual(len(to_post), 1, why)
        self.assertEqual(to_post[0].items[0].title, BYPASS_PAIR[0], why)
        self.assertIn("cap bypass", to_post[0].decision)
        self.assertNotIn("bypass slot over", to_post[0].decision)

    def test_a_higher_ranked_story_that_cannot_use_the_overflow_does_not_block_it(self) -> None:
        # One UI 9 list: one outlet, score 3, so it may not use a bypass slot
        # once the rolling cap is full (cap allocation is unchanged). It ranks
        # above the older pair here, and the pair still takes the overflow.
        one_ui = self.item(ONE_UI_9_LIST, "authority-media", published=self.now - timedelta(hours=1))
        moto = self.two_outlet(BYPASS_PAIR[0], ("authority-media", "androidheadlines"), hours=9)
        to_post, clusters = self.poll([one_ui] + moto, self.v2_posts(self.cap))
        why = self.explain(clusters, to_post)
        held = [c for c in clusters if c.items[0].title == ONE_UI_9_LIST][0]
        pair = [c for c in clusters if c.items[0].title == BYPASS_PAIR[0]][0]
        self.assertGreater(poster_rank(held, self.cfg, self.now), poster_rank(pair, self.cfg, self.now), why)
        self.assertEqual(len(to_post), 1, why)
        self.assertIs(to_post[0], pair, why)
        self.assertIn("cap bypass", pair.decision)
        self.assertNotIn("bypass slot over", pair.decision)
        self.assertIn("rolling cap", held.skip)

    def test_a_held_story_that_is_a_duplicate_does_not_take_the_slot(self) -> None:
        graphene = self.graphene()
        moto = self.two_outlet(BYPASS_PAIR[0], ("authority-media", "androidheadlines"), hours=7)
        human = self.record(GRAPHENE, by="Mustachius_Grumpius", post_id=1,
                            url="https://lemdro.example/post/graphene")
        to_post, clusters = self.poll([graphene] + moto, self.v2_posts(self.cap), lemmy=[human])
        why = self.explain(clusters, to_post)
        self.assertEqual([c.items[0].title for c in to_post], [BYPASS_PAIR[0]], why)

    def test_quiet_hours_and_hard_cap_still_stop_the_slot(self) -> None:
        graphene = self.graphene(hours=9)
        moto = self.two_outlet(BYPASS_PAIR[0], ("authority-media", "androidheadlines"), hours=7)
        to_post, clusters = self.poll([graphene] + moto, self.v2_posts(self.hard))
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        quiet_items = [self.graphene(hours=1)] + self.two_outlet(
            BYPASS_PAIR[0], ("authority-media", "androidheadlines"), hours=2)
        to_post, clusters = self.poll(quiet_items, self.v2_posts(self.cap, now=self.quiet),
                                      now=self.quiet)
        self.assertEqual(to_post, [], self.explain(clusters, to_post))


class BypassKeepsRelevanceFilterTests(PosterTestCase):
    """Fix 2 (Sleeper 2026-12-09): the bypass does not skip the not-Android
    filter. decide() drops a cluster with no relevant item before any
    schedule gate runs. Moto/Lenovo (49677417) posted because the headline
    names Motorola, which is on the Android OEM include list, not because a
    bypass skipped the filter."""

    def test_motorola_lenovo_is_dropped_by_the_oem_pc_filter(self) -> None:
        # Before the OEM PC filter (2026-12-09) these were relevant because the
        # headline names Motorola. They name an OEM and laptops/PCs, so they are
        # now not Android, and the bypass cannot post them.
        for title in MOTO_LENOVO:
            self.assertFalse(self.item(title).relevant, title)

    def test_a_not_android_story_cannot_ride_the_cap_or_gap_bypass(self) -> None:
        # WhatsApp scam warnings: two outlets, score 4, not Android.
        pair = [self.item(WHATSAPP_SCAM[0], "androidheadlines"), self.item(WHATSAPP_SCAM[1], "gsmarena")]
        self.assertFalse(any(i.relevant for i in pair))
        for posted in (self.v2_posts(8), self.v2_posts(9), self.v2_posts(1, hours_ago=0.5)):
            to_post, clusters = self.poll(pair, posted)
            self.assertEqual(to_post, [], self.explain(clusters, to_post))
            self.assertTrue(all(c.skip == "not Android-related" for c in clusters),
                            self.explain(clusters, to_post))
        # Two outlets and a score of 4 once the titles cluster (as in the live log).
        one = poster.Cluster(items=pair)
        poster.score_cluster(one, self.cfg, self.now)
        self.assertEqual(one.score, 4.0)
        self.assertGreaterEqual(len(one.outlets), 2)


class CouldDebutTests(PosterTestCase):
    """Fix 3: could/may/might + debut is a rumor hedge, may have a word or two
    in between, and never earns the debut +1."""

    def test_pr68_pattern_survived_and_matches_the_real_titles(self) -> None:
        for title in (S27_COULD_DEBUT, S27_MAY_DEBUT):
            it = self.item(title, "phonearena")
            self.assertIn("rumor", it.flags, title)
            self.assertRegex(it.flags["rumor"], r"(?i)(could|may) debut")

    def test_words_between_the_hedge_and_debut(self) -> None:
        for title in (
            "Galaxy S27 could also debut with a new chip",
            "Pixel 11a may finally debut in March",
            "Galaxy S27 Ultra might debut next to the Fold",
        ):
            self.assertIn("rumor", self.item(title).flags, title)
        for title in (
            "Xiaomi 18 will debut on December 10",
            "Pixel 11 launches May 20 with a big debut",
            "Samsung may not debut the S27 in January",
        ):
            self.assertNotIn("rumor", self.item(title).flags, title)

    def test_config_and_code_carry_the_same_pattern(self) -> None:
        patterns = self.cfg["scoring"]["penalties"]["rumor"]["patterns"]
        self.assertIn(poster.HEDGED_DEBUT_PATTERN, patterns)

    def test_debut_bonus_does_not_apply_after_could_may_might(self) -> None:
        for title in (S27_COULD_DEBUT, S27_MAY_DEBUT, "Pixel 11a might also debut in March"):
            self.assertEqual(self.item(title).bonus, {}, title)
        solo = self.cluster([self.item(S27_COULD_DEBUT, "phonearena")])
        self.assertFalse(any("keywords" in p for p in solo.breakdown), solo.breakdown)
        self.assertIn("rumor", solo.flags)

    def test_debut_bonus_still_applies_to_real_debuts(self) -> None:
        for title in ("Xiaomi 18 will debut on December 10", "Honor Magic 9 debuts with a bigger battery",
                      "Galaxy S27 could debut in March, Samsung will launch the Edge"):
            self.assertTrue(self.item(title).bonus, title)
        self.assertIn("debut", self.item("Xiaomi 18 will debut on December 10").bonus)
        # The hedged debut is skipped but the real launch word still scores.
        mixed = self.item("Galaxy S27 could debut in March, Samsung will launch the Edge")
        self.assertEqual(sorted(mixed.bonus), ["launch"])

    def test_the_two_outlet_s27_cluster_loses_the_debut_point(self) -> None:
        cl = self.cluster([self.item(S27_COULD_DEBUT, "phonearena"),
                           self.item(S27_DYNAMIC_ISLAND, "androidheadlines")])
        self.assertEqual(cl.score, 4.0)  # 2 outlets x2, no debut +1 (was 5.0)
        self.assertNotIn("keywords", " ".join(cl.breakdown))
        # Per README: the soft rumor hedge still needs every title, so the
        # fact-reporting second outlet keeps the -2.5 off. Unchanged here.
        self.assertNotIn("rumor", cl.flags)

    def test_could_arrive_and_the_debut_pattern_are_not_extended(self) -> None:
        # Held for Cole: only the debut pattern changed. It does not reach
        # arrive, and could/may/might + launch keeps whatever the older
        # patterns already did.
        for title in ("Pixel 11 may arrive early", "Galaxy S27 could land in March"):
            self.assertNotIn("rumor", self.item(title).flags, title)
        self.assertIsNone(poster.HEDGED_DEBUT_RE.search("Galaxy S27 could launch in March"))
        self.assertIsNone(poster.HEDGED_DEBUT_RE.search("Pixel 11 may arrive early"))


class SharedProductNameDedupeTests(PosterTestCase):
    """Fix 4: the Gemini Notebook redesign was deduped against Nano Banana 3
    (post 49630156) on the shared stems nano/banana/3. A bare 3-stem match
    needs those words to lead both headlines."""

    def nano_post(self) -> dict:
        return self.record(NANO_BANANA_POST, by="AndroidNews", post_id=49630156,
                           url="https://lemdro.example/post/49630156")

    def test_notebook_headlines_are_not_the_nano_banana_story(self) -> None:
        for title in (NOTEBOOK_COMICS, NOTEBOOK_TRICK, NOTEBOOK_REDESIGN):
            self.assertEqual(poster.rare_stem_overlap(title, NANO_BANANA_POST), set(), title)
        self.assertEqual(poster.lead_stems(NANO_BANANA_POST), ["nano", "banana", "3"])
        self.assertNotIn("nano", poster.lead_stems(NOTEBOOK_COMICS))

    def test_the_notebook_cluster_is_not_deduped_against_post_49630156(self) -> None:
        items = [
            self.item(NOTEBOOK_COMICS, "authority-media", url="https://aa.example/notebook"),
            self.item(NOTEBOOK_TRICK, "valnet", url="https://ap.example/notebook"),
        ]
        sim = poster.prepare(items, self.cfg)
        cl = poster.Cluster(items=items)
        hit = poster.community_hit(cl, [self.nano_post()], sim, 0.5, 0.8)
        self.assertIsNone(hit)
        to_post, clusters = self.poll(items, lemmy=[self.nano_post()])
        self.assertFalse(any("49630156" in (c.skip or "") for c in clusters),
                         self.explain(clusters, to_post))

    def test_real_nano_banana_duplicates_are_still_deduped(self) -> None:
        for title in (NANO_BANANA_STYLE, NANO_BANANA_RELEASE, NANO_BANANA_POST):
            self.assertTrue(poster.rare_stem_overlap(title, NANO_BANANA_POST), title)
        items = [self.item(NANO_BANANA_STYLE, "droidlife"), self.item(NANO_BANANA_RELEASE, "vox")]
        cl = poster.Cluster(items=items)
        sim = poster.prepare(items, self.cfg)
        hit = poster.community_hit(cl, [self.nano_post()], sim, 0.5, 0.8)
        self.assertIn("49630156", hit)

    def test_other_three_stem_and_two_stem_dedupes_are_unchanged(self) -> None:
        self.assertTrue(poster.rare_stem_overlap(HUAWEI_A, HUAWEI_B))
        self.assertTrue(poster.rare_stem_overlap(HUMAN_ADDRESS, ENGADGET_ADDRESS))
        self.assertTrue(poster.rare_stem_overlap(
            "Android 18 Beta 1 is available for Pixel phones months early",
            "Google rolling out Android 18 Beta 1 for Pixel"))


class NothingCmfEssentialBrandTests(PosterTestCase):
    """Fix 5: Nothing, CMF and Essential are Android brands. Nothing Ear (note)
    was dropped as not Android-related on Nov 24 and Dec 8."""

    def test_the_dec_8_nothing_ear_note_headlines_are_relevant(self) -> None:
        for title in (NOTHING_EAR_9TO5, NOTHING_EAR_AA):
            self.assertTrue(self.item(title).relevant, title)
        to_post, clusters = self.poll([
            self.item(NOTHING_EAR_9TO5, "9to5", published=self.now - timedelta(hours=3)),
            self.item(NOTHING_EAR_AA, "authority-media", published=self.now - timedelta(hours=3)),
        ])
        self.assertNotEqual(clusters[0].skip, "not Android-related", self.explain(clusters, to_post))

    def test_brand_names(self) -> None:
        for title in (
            "CMF Watch 3 Pro gets a new colorway",
            "CMF Phone 2 Pro review: a lot of phone for the price",
            "Nothing Headphone (1) gets a big update",
            "Nothing\u2019s next phone has a new Glyph light",
            "Nothing OS 4.0 beta is rolling out",
            "Essential Space is coming to more phones",
            "Essential announces its first AI pin",
            "Nothing Phone (3a) Lite arrives in March",
        ):
            self.assertTrue(self.item(title).relevant, title)

    def test_ordinary_english_words_do_not_make_a_story_android(self) -> None:
        for title in (
            "There is nothing to see in this essential guide",
            "Nothing to Lose: essential apps for Windows 12",
            "Nothing but the best, and essential tips for your Mac",
            "Essential tips for your next road trip",
        ):
            self.assertFalse(self.item(title).relevant, title)

    def test_brand_family_guard_knows_nothing_and_cmf(self) -> None:
        self.assertEqual(poster.title_brand_families("CMF Watch 3 Pro"), {"nothing"})
        self.assertEqual(poster.title_brand_families("Nothing Ear (note) launches"), {"nothing"})
        self.assertTrue(poster.title_brand_conflict("CMF Watch 3 Pro launches", "Xiaomi 18 launches"))


class OemPcFilterTests(PosterTestCase):
    """Mistake Not, 2026-12-09: a headline that names an OEM and says laptop,
    notebook, PC, monitor or Windows is not Android, unless it also says Android,
    phone, tablet, Chromebook or Wear OS. Real titles from the bot's log and feeds."""

    MOTO_LAPTOPS = (
        "Motorola\u2019s Pantone partnership is expanding to Lenovo laptops, tablets, and desktop PCs",
        "Motorola's Pantone Partnership Is Expanding to Lenovo Laptops, Tablets and PCs",
        "Motorola\u2019s fun colors will officially continue, coming to Lenovo laptops too",
    )

    def test_moto_lenovo_laptop_stories_are_dropped(self) -> None:
        for title in self.MOTO_LAPTOPS:
            self.assertTrue(self.clf.is_oem_pc_story(title), title)
            self.assertFalse(self.item(title).relevant, title)

    def test_motorola_phone_stories_are_kept(self) -> None:
        for title in (
            "Motorola confirms list of devices getting Android 17 updates",
            "Motorola Razr 2026 review: a great flip phone",
            "Motorola Edge 70 launches with a bigger battery",
        ):
            self.assertFalse(self.clf.is_oem_pc_story(title), title)
            self.assertTrue(self.item(title).relevant, title)

    def test_pc_words_without_an_oem_do_not_trigger(self) -> None:
        for title in (
            "LineageOS 24 PC port brings Android 17 to your spare laptop",
            "That LineageOS 24 PC port is already getting a ton of fixes, and Linux app support is taking off",
            "Backbone launches free PC Remote Play app to stream games to Android and TVs",
        ):
            self.assertFalse(self.clf.is_oem_pc_story(title), title)
            self.assertTrue(self.item(title).relevant, title)

    def test_oneplus_pc_unlocking_is_a_phone_feature_and_is_kept(self) -> None:
        title = "OnePlus 15 and 15R ColorOS 17 update adds auto PC unlocking, smarter photo storage, and more"
        self.assertFalse(self.clf.is_oem_pc_story(title))
        self.assertTrue(self.item(title).relevant)
        self.assertFalse(self.clf.is_oem_pc_story("OnePlus 15 gets PC unlock feature"))

    def test_gemini_notebook_is_not_a_laptop(self) -> None:
        for title in (
            "Gemini Notebook can now turn your notes into comics with Nano Banana 3",
            "Gemini Notebook\u2019s latest trick turns your notes into a comic book",
        ):
            self.assertFalse(self.clf.is_oem_pc_story(title), title)

    def test_monitor_health_senses_are_kept(self) -> None:
        for title in (
            "Pixel Watch 5 adds a heart rate monitor",
            "Galaxy Watch 8 gets a sleep monitor",
            "Samsung Galaxy Watch 7 health monitor update",
            "Pixel Watch 4 can monitor your heart rate all day",
            "Galaxy Watch 8 will monitor sleep stages",
        ):
            self.assertFalse(self.clf.is_oem_pc_story(title), title)
        self.assertTrue(self.clf.is_oem_pc_story(
            "The Samsung Odyssey G6 G60H is the world's first 1,100Hz gaming monitor"))

    def test_exception_words_keep_a_story(self) -> None:
        for title in (
            "Samsung Galaxy tablets get a new laptop-style keyboard",
            "Googlebook leak shows a laptop running Android",
            "Samsung laptop gets Wear OS companion app",
            "Motorola laptop pairs with your phone",
            "Lenovo Chromebook and laptop line-up grows",
        ):
            self.assertFalse(self.clf.is_oem_pc_story(title), title)

    def test_word_boundaries(self) -> None:
        # "PCs" matches, "PCem" does not; "PCs" inside a word does not.
        self.assertTrue(self.clf.is_oem_pc_story("Lenovo PCs get a redesign"))
        self.assertFalse(self.clf.is_oem_pc_story("Lenovo PCemulator arrives"))
        self.assertFalse(self.clf.is_oem_pc_story("Lenovo laptoping is not a word"))

    def test_tablet_only_counts_when_it_comes_before_the_laptop(self) -> None:
        self.assertTrue(self.clf.is_oem_pc_story(
            "Motorola\u2019s Pantone partnership is expanding to Lenovo laptops, tablets, and desktop PCs"))
        self.assertFalse(self.clf.is_oem_pc_story("Samsung tablets and laptops get One UI 9"))

    def test_url_categories_do_not_count(self) -> None:
        it = self.item("Motorola Edge 70 launches with a bigger battery",
                       url="https://www.androidcentral.com/chromebooks-laptops/motorola-edge-70")
        self.assertTrue(it.relevant)

    def test_cluster_of_moto_lenovo_titles_is_not_android(self) -> None:
        items = [self.item(t, o) for t, o in zip(self.MOTO_LAPTOPS[:2], ("authority-media", "androidheadlines"))]
        to_post, clusters = self.poll(items)
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        self.assertTrue(all(c.skip == "not Android-related" for c in clusters), self.explain(clusters, to_post))



class TopicFatiguePrivacyTests(PosterTestCase):
    """Sleeper 2026-12-10: AP's "The Pixel 11 finally gets its privacy-focused
    Android alternative" (49729511) repeated AA's GrapheneOS Pixel 11 post
    49704199 from 15 h earlier. topic_fatigue -2 fired, privacy +3 cancelled it,
    score 3.0, and the privacy flag took a reserved slot.
    (c) once fatigue fired, a reserved or overflow slot needs score >= 3.5.
    The privacy boost still counts in the score: (a), which zeroed it, was
    reverted by Mistake Not because it also dropped the Dec 3 AA post."""

    AA_PIXEL11 = "GrapheneOS releases experimental builds for all four Pixel 11 models"
    AP_PIXEL11 = "The Pixel 11 finally gets its privacy-focused Android alternative"
    DEC3_GRAPHENE = "Pixel 11 gains the missing security feature that held back GrapheneOS support"
    DEC3_EARLIER = "Pixel 11 Pro camera bar gets a new color"  # shares pixel11, not the same story

    def setUp(self) -> None:
        super().setUp()
        sched = self.cfg["schedule"]
        self.cap = int(sched["rolling_cap_24h"])
        self.reserved = int(sched["reserved_high_priority_slots"])
        self.assertEqual(self.cfg["scoring"]["topic_fatigue_slot_min_score"], 3.5)

    def own_post(self, title: str, hours_ago: float) -> dict:
        strong, weak = poster.entities(title)
        when = self.now - timedelta(hours=hours_ago)
        url = f"https://posted.example/{abs(hash(title)) % 100000}"
        return {
            "title": title, "url": url, "norm_url": url, "cluster_urls": [url],
            "toks": poster.tokens(title), "strong": sorted(strong), "weak": sorted(weak),
            "evs": [], "primary_links": [], "posted_at": when.isoformat(),
            "when": when.isoformat(), "by": "AndroidNews(v2)", "source": "v2",
        }

    def posted_with(self, filled: int, earlier: str | None) -> list[dict]:
        """`filled` own posts in the last 24 h. `earlier` (15 h ago) is one of
        them and shares pixel11, so topic_fatigue fires on a Pixel 11 story."""
        posts = self.v2_posts(filled - (1 if earlier else 0), hours_ago=17)
        if earlier:
            posts.append(self.own_post(earlier, 15))
        return posts

    def items(self, title: str, outlets: tuple[str, ...]) -> list[poster.Item]:
        when = self.now - timedelta(hours=3)
        return [self.item(title, o, published=when) for o in outlets]

    def only(self, clusters, items):
        return next(c for c in clusters if items[0] in c.items)

    def test_ap_pixel11_repost_keeps_score_3_and_is_blocked_from_the_reserved_slot(self) -> None:
        ap = self.items(self.AP_PIXEL11, ("valnet",))
        for filled in (self.cap - self.reserved, self.cap - 1):  # slots 7 and 8
            to_post, clusters = self.poll(ap, self.posted_with(filled, self.AA_PIXEL11))
            cl = self.only(clusters, ap)
            why = self.explain(clusters, to_post)
            self.assertIn("topic_fatigue x1 -2", cl.breakdown, why)
            self.assertIn("privacy", cl.flags, why)
            self.assertFalse(any("zeroed" in part for part in cl.breakdown), why)
            # 1 outlet (+2) + privacy (+3) + fatigue (-2) = 3.0, as logged.
            self.assertAlmostEqual(cl.score, 3.0, places=2, msg=why)
            self.assertEqual(to_post, [], why)
            self.assertIn("reserved high-priority slots", cl.skip, why)
            self.assertIn("topic_fatigue needs 3.5", cl.skip, why)

    def test_ap_pixel11_repost_is_blocked_from_an_overflow_slot(self) -> None:
        ap = self.items(self.AP_PIXEL11, ("valnet",))
        to_post, clusters = self.poll(ap, self.posted_with(self.cap, self.AA_PIXEL11))
        cl = self.only(clusters, ap)
        why = self.explain(clusters, to_post)
        self.assertTrue(cl.fatigued, why)
        self.assertEqual(to_post, [], why)
        self.assertIn(f"rolling cap {self.cap}/24h", cl.skip, why)

    def test_ap_pixel11_in_a_general_slot_is_unchanged(self) -> None:
        ap = self.items(self.AP_PIXEL11, ("valnet",))
        to_post, clusters = self.poll(ap, self.posted_with(self.cap - self.reserved - 1, self.AA_PIXEL11))
        why = self.explain(clusters, to_post)
        self.assertEqual(len(to_post), 1, why)
        self.assertNotIn("reserved", to_post[0].decision)

    def test_privacy_boost_still_counts_when_topic_fatigue_did_not_fire(self) -> None:
        ap = self.items(self.AP_PIXEL11, ("valnet",))
        to_post, clusters = self.poll(ap, self.posted_with(self.cap - 1, None))
        cl = self.only(clusters, ap)
        why = self.explain(clusters, to_post)
        self.assertFalse(cl.fatigued, why)
        self.assertAlmostEqual(cl.score, 5.0, places=2, msg=why)
        self.assertEqual(len(to_post), 1, why)
        self.assertIn("reserved slot", to_post[0].decision)

    def test_dec3_grapheneos_pixel11_post_still_posts_at_4_in_a_reserved_slot(self) -> None:
        # Logged 2026-12-03 08:15 PST: 1 outlet (+2) + grapheneos (+1) + privacy
        # (+3) + fatigue (-2) = 4, posted in a reserved slot (49395443).
        it = self.items(self.DEC3_GRAPHENE, ("authority-media",))
        to_post, clusters = self.poll(it, self.posted_with(self.cap - 1, self.DEC3_EARLIER))
        cl = self.only(clusters, it)
        why = self.explain(clusters, to_post)
        self.assertTrue(cl.fatigued, why)
        self.assertIn("privacy", cl.flags, why)
        self.assertAlmostEqual(cl.score, 4.0, places=2, msg=why)
        self.assertEqual(len(to_post), 1, why)
        self.assertIn("reserved slot", to_post[0].decision, why)


class TokSim:
    """Fixed similarity and token cosine, so a gate can be tested on its own."""

    def __init__(self, sim: float = 0.63, tok: float = 0.33) -> None:
        self._sim = sim
        self._tok = tok

    def score(self, a, b):
        return self._sim, f"ent=1.00 tok={self._tok:.2f}"

    def tok_cos(self, a, b):
        return self._tok


class BareSim:
    """Similarity with no token cosine at all. Unknown tok stays a duplicate."""

    def score(self, a, b):
        return 0.70, "ent=1.00"


class AndroidAutoRolloutFollowupTests(PosterTestCase):
    """2026-12-11 c160: the Android Auto redesign rollout (score 10, BIG;
    Android Authority 04:07 PT, Android Police, 9to5Google, The Verge) was
    skipped as already in !android against Mustachius_Grumpius's post
    49704306 (2026-12-09 23:49Z). That post is the Android Authority
    APK-teardown first look, ~36h earlier. The live poll logged
    sim 0.63, ent 1.00, tok 0.33.

    The filler headlines stand in for the rest of that morning's feed.
    Without them this four-article corpus leaves Android Police under the
    token floor, so the four never form one cluster, and the token cosine
    against the first look is not in the live band."""

    POST_ID = 49704306
    POST_AT = datetime(2026, 12, 9, 23, 49, 1, tzinfo=timezone.utc)
    NOW = datetime(2026, 12, 11, 8, 0, tzinfo=poster.PT)
    FIRST_LOOK = (
        "Here's your first look at the new Android Auto UI with a light theme and Quick Settings"
    )
    FIRST_LOOK_URL = (
        "https://www.androidauthority.com/android-auto-redesign-ui-first-look-apk-teardown-3743306/"
    )
    ROWS = (
        ("authority-media", datetime(2026, 12, 11, 4, 7, tzinfo=poster.PT),
         "Google begins rolling out redesigned Android Auto UI to beta users",
         "https://www.androidauthority.com/google-rolling-out-redesigned-android-auto-ui-beta-3745600/"),
        ("valnet", datetime(2026, 12, 11, 5, 6, tzinfo=poster.PT),
         "Android Auto's Cielo redesign is here, and it looks like Windows on wheels",
         "https://www.androidpolice.com/new-android-auto-look-drops-on-beta-builds/"),
        ("9to5", datetime(2026, 12, 11, 6, 3, tzinfo=poster.PT),
         "Google starts rolling out major Android Auto redesign [Gallery]",
         "https://9to5google.com/2026/12/11/google-starts-rolling-out-major-android-auto-redesign-gallery/"),
        ("vox", datetime(2026, 12, 11, 6, 52, tzinfo=poster.PT),
         "Android Auto\u2019s big redesign is starting to roll out",
         "https://www.theverge.com/tech/1054724/android-auto-redesign-beta"),
    )
    # Common Android-news words, so "android" / "auto" / "ui" are not the
    # whole corpus. None of these is an Android Auto redesign headline.
    FILLERS = (
        "Pixel 11 battery drain after the latest update",
        "Samsung Galaxy S26 Ultra camera samples leak",
        "WhatsApp backup rolls out on Android",
        "Google Messages adds a new reaction",
        "One UI 8.5 beta expands to more phones",
        "Android 17 QPR2 reaches Pixel phones",
        "Gemini app gets a redesign on Android",
        "Play Store policy changes for developers",
        "Nothing Phone 4 launches in more countries",
        "Xiaomi 18 camera hardware detailed",
        "Car widgets show up in a hands-on setup",
        "Google Maps navigation update for drivers",
        "Forum users post dashboard screenshots",
        "Beta testers report a new interface",
        "Light theme and dark theme screenshots",
        "A settings tile appears in the beta build",
    )

    def news_items(self) -> list[poster.Item]:
        return [self.item(title, outlet, published=pub, url=url)
                for outlet, pub, title, url in self.ROWS]

    def filler_items(self) -> list[poster.Item]:
        base = self.NOW - timedelta(hours=10)
        return [self.item(title, f"fill{i % 6}", published=base - timedelta(minutes=20 * i),
                          url=f"https://example.com/fill/{i}")
                for i, title in enumerate(self.FILLERS)]

    def first_look_record(self) -> dict:
        rec = self.record(self.FIRST_LOOK, by="Mustachius_Grumpius", post_id=self.POST_ID,
                          url=self.FIRST_LOOK_URL)
        strong, weak = poster.entities(self.FIRST_LOOK)
        rec["strong"] = sorted(strong)
        rec["weak"] = sorted(weak)
        rec["evs"] = sorted(poster.events(self.FIRST_LOOK))
        rec["toks"] = poster.tokens(self.FIRST_LOOK)
        rec["when"] = self.POST_AT.isoformat()
        return rec

    def test_c160_rollout_is_allowed_against_the_first_look(self) -> None:
        news = self.news_items()
        rec = self.first_look_record()
        now = self.NOW.astimezone(timezone.utc)
        gap = min(i.published for i in news) - poster.parse_dt(rec["when"])
        self.assertGreater(gap, timedelta(hours=36))
        self.assertGreater(gap, timedelta(hours=24))
        self.assertTrue(poster.is_preview_framing(self.FIRST_LOOK))
        self.assertEqual(poster.events(self.FIRST_LOOK), set())

        sim = poster.prepare(news + self.filler_items(), self.cfg)
        cl = poster.Cluster(items=news)
        poster.score_cluster(cl, self.cfg, now)
        self.assertTrue(cl.big, cl.breakdown)
        self.assertEqual(cl.score, 10.0, cl.breakdown)
        self.assertEqual(len(cl.outlets), 4, cl.outlets)
        self.assertTrue(poster.cluster_has_rollout_keywords(cl))

        scored = [(it, *sim.score(it, rec)) for it in news]
        _item, best_s, best_why = max(scored, key=lambda row: row[1])
        tok = float(best_why.split("tok=")[1].split()[0])
        thr = float(self.cfg["clustering"]["dedupe_threshold"])
        # Live log: sim 0.63 ent=1.00 tok=0.33. This corpus lands in that band,
        # above the 0.5 dedupe threshold and under the 0.6 re-post block.
        self.assertGreaterEqual(best_s, thr, best_why)
        self.assertIn("ent=1.00", best_why)
        self.assertAlmostEqual(best_s, 0.63, delta=0.05, msg=best_why)
        self.assertAlmostEqual(tok, 0.33, delta=0.05, msg=best_why)
        self.assertLess(tok, poster.ROLLOUT_FOLLOWUP_TOK_MAX)
        self.assertIsNone(poster.community_hit(cl, [rec], sim, thr, 0.8))
        self.assertIsNone(poster.dedupe_hit(cl, [rec], sim, thr, "we posted"))

        to_post, clusters = self.poll(news + self.filler_items(), now=now, lemmy=[rec])
        why = self.explain(clusters, to_post)
        self.assertEqual(len(to_post), 1, why)
        posted = to_post[0]
        self.assertTrue(posted.big, why)
        self.assertEqual(posted.score, 10.0, why)
        self.assertEqual(len(posted.outlets), 4, why)
        self.assertEqual(posted.decision, "POST (big)", why)
        self.assertIn(self.ROWS[0][2], {i.title for i in posted.items})
        for c in clusters:
            self.assertNotIn(str(self.POST_ID), c.skip or "", why)


class RolloutFollowupEdgeTests(PosterTestCase):
    """The c160 exemption's boundaries. Titles are disjoint on purpose so
    rare stems and Jaccard do not decide the case before the similarity gate."""

    def built(self, titles: list[str], *, big: bool = False, hours_ago: float = 4.0) -> poster.Cluster:
        published = self.now - timedelta(hours=hours_ago)
        items = [self.item(title, f"edge{n}", published=published) for n, title in enumerate(titles)]
        cl = poster.Cluster(items=items)
        cl.big = big
        return cl

    def post(self, title: str, cl: poster.Cluster, hours_before_first: float, *,
             url: str = "https://news.example/earlier") -> dict:
        rec = self.record(title, post_id=49704306, url=url)
        strong, weak = poster.entities(title)
        rec["strong"] = sorted(strong)
        rec["weak"] = sorted(weak)
        rec["evs"] = sorted(poster.events(title))
        rec["toks"] = poster.tokens(title)
        first = min(i.published for i in cl.items)
        rec["when"] = (first - timedelta(hours=hours_before_first)).isoformat()
        return rec

    def assert_sim_layer(self, cl: poster.Cluster, rec: dict) -> None:
        """The similarity gate is what fires, not URL / Jaccard / rare stems."""
        self.assertEqual(poster.rare_stem_overlap(cl.items[0].title, rec["title"]), set(),
                         (cl.items[0].title, rec["title"]))
        self.assertLess(poster.title_jaccard(cl.items[0].title, rec["title"]), 0.8)

    def test_keyword_and_preview_vocabulary(self) -> None:
        self.assertEqual(poster.ROLLOUT_FOLLOWUP_TOK_MAX, 0.6)
        self.assertEqual(poster.ROLLOUT_FOLLOWUP_MIN_AGE, timedelta(hours=24))
        for title in (
            "Google begins rolling out the opal wafer program",
            "ColorOS 17 rollout schedule expands",
            "Samsung launches the opal wafer",
            "Google officially details the opal wafer",
        ):
            cl = self.built([title])
            self.assertTrue(poster.cluster_has_rollout_keywords(cl), title)
        for title in (
            "Google releases the opal wafer",
            "The opal wafer is available now",
            "The opal wafer debuts today",
        ):
            cl = self.built([title])
            self.assertFalse(poster.cluster_has_rollout_keywords(cl), title)
            self.assertFalse(cl.big)
        for title in (
            "Here's your first look at the opal wafer",
            "APK teardown reveals the opal wafer",
            "Opal wafer leak shows a new sensor",
            "Opal wafer rumor points to a new sensor",
            "Early look is not this, but an opal wafer preview is",
            "Samsung allegedly preparing an opal wafer",
        ):
            self.assertTrue(poster.is_preview_framing(title), title)
        for title in (
            "Android 16 memory leak drains Pixel batteries",
            "A data leak exposes Pixel user records",
            "Google begins rolling out redesigned Android Auto UI to beta users",
        ):
            self.assertFalse(poster.is_preview_framing(title), title)

    def test_high_token_similarity_still_skipped(self) -> None:
        cl = self.built(["Google begins rolling out the opal wafer program"], big=True)
        rec = self.post("Neon mica board first look", cl, hours_before_first=36)
        self.assert_sim_layer(cl, rec)
        for tok in (0.6, 0.91):
            hit = poster.community_hit(cl, [rec], TokSim(tok=tok), 0.5, 0.8)
            self.assertIn("same story sim", hit, tok)
            self.assertIn("49704306", hit, tok)
            own = poster.dedupe_hit(cl, [rec], TokSim(tok=tok), 0.5, "we posted")
            self.assertIn("same story", own, tok)
            self.assertIn("we posted", own, tok)

    def test_non_big_non_rollout_still_skipped(self) -> None:
        cl = self.built(["Opal wafer gains a mica coating", "Opal wafer gains a mica finish"])
        self.assertFalse(cl.big)
        self.assertFalse(poster.cluster_has_rollout_keywords(cl))
        rec = self.post("Neon mica board first look", cl, hours_before_first=36)
        self.assert_sim_layer(cl, rec)
        hit = poster.community_hit(cl, [rec], TokSim(tok=0.33), 0.5, 0.8)
        self.assertIn("same story sim", hit)

    def test_recent_non_preview_under_24h_still_skipped(self) -> None:
        cl = self.built(["Google begins rolling out the opal wafer program"], big=True)
        for hours in (1, 23, 24):
            rec = self.post("Neon mica board ships to stores", cl, hours_before_first=hours)
            self.assertFalse(poster.is_preview_framing(rec["title"]))
            self.assert_sim_layer(cl, rec)
            hit = poster.community_hit(cl, [rec], TokSim(tok=0.33), 0.5, 0.8)
            self.assertIn("same story sim", hit, hours)

    def test_followup_cases_are_allowed(self) -> None:
        cl = self.built(["Google begins rolling out the opal wafer program"], big=True)
        # Just under the re-post cap, and the post is a preview.
        preview = self.post("Neon mica board first look", cl, hours_before_first=36)
        self.assertIsNone(poster.community_hit(cl, [preview], TokSim(tok=0.599), 0.5, 0.8))
        # Not a preview, but more than 24h older than the first item.
        older = self.post("Neon mica board ships to stores", cl, hours_before_first=24 + 1 / 60)
        self.assertIsNone(poster.community_hit(cl, [older], TokSim(tok=0.33), 0.5, 0.8))
        self.assertIsNone(poster.dedupe_hit(cl, [older], TokSim(tok=0.33), 0.5, "we posted"))
        # A preview from an hour ago still must not swallow the rollout.
        recent = self.post("Neon mica board first look", cl, hours_before_first=1)
        self.assertIsNone(poster.community_hit(cl, [recent], TokSim(tok=0.33), 0.5, 0.8))
        # (a) is also satisfied by a rollout keyword when the cluster is not BIG.
        ordinary = self.built(["Google begins rolling out the opal wafer program"])
        self.assertFalse(ordinary.big)
        rec = self.post("Neon mica board teardown", ordinary, hours_before_first=2)
        self.assertIsNone(poster.community_hit(ordinary, [rec], TokSim(tok=0.33), 0.5, 0.8))

    def test_same_link_and_rare_stems_still_block(self) -> None:
        url = "https://news.example/opal-wafer"
        cl = self.built(["Google begins rolling out the opal wafer program"], big=True)
        cl.items[0].url = url
        cl.items[0].norm_url = poster.normalize_url(url)
        rec = self.post("Neon mica board first look", cl, hours_before_first=36, url=url)
        hit = poster.community_hit(cl, [rec], TokSim(tok=0.33), 0.5, 0.8)
        self.assertIn("same link", hit)

        stemmed = self.built(["Zinc meson wafer rollout begins tomorrow"], big=True)
        old = self.post("Zinc meson wafer teardown is a first look", stemmed, hours_before_first=36,
                        url="https://news.example/zinc")
        self.assertTrue(poster.rare_stem_overlap(stemmed.items[0].title, old["title"]))
        hit = poster.community_hit(stemmed, [old], TokSim(tok=0.2), 0.5, 0.8)
        self.assertIn("rare stems", hit)
        self.assertNotIn("same story sim", hit)

    def test_unknown_token_cosine_stays_a_duplicate(self) -> None:
        cl = self.built(["Google begins rolling out the opal wafer program"], big=True)
        rec = self.post("Neon mica board first look", cl, hours_before_first=36)
        self.assertIn("same story sim", poster.community_hit(cl, [rec], BareSim(), 0.5, 0.8))
        # HighSim reports tok=0.91 and has no tok_cos. That is still a re-post.
        self.assertIn("same story sim", poster.community_hit(cl, [rec], HighSim(), 0.5, 0.8))



class PlatformAndAttachCase(PosterTestCase):
    """Shared helpers: items built from the real source entries in config.yaml."""

    def prim(self, source_id: str, title: str, url: str, hours_ago: float = 4) -> poster.Item:
        src = next(s for s in self.cfg["sources"] if s["id"] == source_id)
        it = poster.make_item(src, title, url, self.now - timedelta(hours=hours_ago))
        self.clf.classify(it)
        return it

    def fillers(self, n: int = 45) -> list[poster.Item]:
        """Unrelated Android headlines so that generic words (android, beta, pixel)
        have a realistic document frequency."""
        out = []
        for k in range(n):
            out.append(self.prim("androidpolice-news", f"Android filler {k} pixel beta galaxy topic{k} word{k}x",
                                 f"https://www.androidpolice.com/filler-{k}-topic{k}/", hours_ago=2 + (k % 20) / 4))
        return out


MAC_TITLE = "Google is building a way to run Android apps on a Mac without an emulator, and you can try it now"
MAC_URL = "https://www.androidauthority.com/android-apps-on-mac-no-emulator-3745000/"


class GooglePlatformBonusTests(PlatformAndAttachCase):
    """2026-12-14, Mistake Not: +1 for a primary outlet's single-outlet
    Google-platform story, so the Mac-apps scoop clears 3.0 while deals and
    accessories stay below it."""

    def single(self, source_id: str, title: str, url: str = "") -> poster.Cluster:
        slug = title.lower().replace(" ", "-")[:40]
        return self.cluster([self.prim(source_id, title, url or f"https://example.com/{slug}")])

    def test_mac_apps_scoop_clears_the_floor_and_posts(self) -> None:
        it = self.prim("androidauthority-news", MAC_TITLE, MAC_URL, hours_ago=8)
        # "is building ... you can try it now" is available, not a rumor.
        self.assertNotIn("rumor", it.flags)
        cl = self.cluster([it])
        self.assertAlmostEqual(cl.score, 3.0, places=2)
        self.assertTrue(any(b.startswith("google_platform +1") for b in cl.breakdown), cl.breakdown)
        to_post, clusters = self.poll([it])
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))
        self.assertEqual(to_post[0].post_url, MAC_URL)

    def test_building_without_available_now_is_still_a_rumor(self) -> None:
        title = "Google is building a way to run Android apps on a Mac without an emulator"
        it = self.prim("androidauthority-news", title, MAC_URL)
        self.assertIn("rumor", it.flags)
        cl = self.cluster([it])
        self.assertLess(cl.score, 3.0)
        # A leak term in the same title keeps the penalty even with "try it now".
        leak = self.prim("androidauthority-news", "Leak: Google is building Mac app support, and you can try it now", MAC_URL + "x")
        self.assertIn("rumor", leak.flags)

    def test_deal_and_accessory_stay_below_the_floor(self) -> None:
        deals = (
            "Deal: Google AI Pro with the Gemini app is $10 off for new subscribers",
            "The Galaxy S26+ is at its cheapest price for months",
        )
        for title in deals:
            cl = self.single("9to5google", title)
            self.assertFalse(any(b.startswith("google_platform") for b in cl.breakdown), title)
            self.assertLess(cl.score, 3.0, title)
            to_post, clusters = self.poll([self.prim("9to5google", title, "https://9to5google.com/x/" + title[:10])])
            self.assertEqual(to_post, [], title)
        accessories = (
            "Satechi's new dock lets you run Android apps on a desktop monitor",
            "Anker's new Android Auto adapter lets you run Gemini app on the dash",
            "This Pixel case adds a Gemini Live button",
        )
        for title in accessories:
            cl = self.single("androidauthority-news", title)
            self.assertFalse(any(b.startswith("google_platform") for b in cl.breakdown), title)
            self.assertLess(cl.score, 3.0, title)

    def test_each_platform_category_gets_the_bonus_from_a_primary_outlet(self) -> None:
        titles = (
            ("androidauthority-news", "Google will let you run Android apps on Windows PCs"),
            ("9to5google", "Google Play will now require developers to verify their identity"),
            ("9to5google", "Android 18 adds a new setting to block spammers by area code"),
            ("androidauthority-news", "Gemini app now lets you pick the voice for each chat"),
        )
        for src, title in titles:
            cl = self.single(src, title)
            self.assertTrue(any(b.startswith("google_platform +1") for b in cl.breakdown), (title, cl.breakdown))

    def test_gemini_live_gets_the_bonus_but_ai_feature_keeps_it_under_the_floor(self) -> None:
        cl = self.single("androidauthority-news", "Gemini Live now lets you type and talk in the same chat")
        self.assertTrue(any(b.startswith("google_platform +1") for b in cl.breakdown))
        self.assertAlmostEqual(cl.score, 1.0, places=2)

    def test_only_primary_single_outlet_clusters_get_it(self) -> None:
        # Not a primary outlet.
        self.assertFalse(any(b.startswith("google_platform") for b in
                             self.single("phonearena", MAC_TITLE).breakdown))
        # Two independent outlets are already corroborated.
        two = self.cluster([
            self.prim("androidauthority-news", MAC_TITLE, MAC_URL),
            self.prim("9to5google", "Android apps are coming to the Mac, and you can try it now", "https://9to5google.com/mac/"),
        ])
        self.assertFalse(any(b.startswith("google_platform") for b in two.breakdown), two.breakdown)
        # An off-topic headline from a primary outlet gets nothing.
        plain = self.single("androidauthority-news", "Pixel 11 camera sample shows a sunset")
        self.assertFalse(any(b.startswith("google_platform") for b in plain.breakdown))
        # Listicle / how-to framing never gets it.
        howto = self.single("9to5google", "How to run Android apps on a Mac")
        self.assertFalse(any(b.startswith("google_platform") for b in howto.breakdown))

    def test_official_blog_google_single_source_gets_it(self) -> None:
        cl = self.single("keyword-android", "Gemini app adds a new way to share your screen")
        self.assertTrue(any(b.startswith("google_platform +1") for b in cl.breakdown), cl.breakdown)


class PrimaryOriginalAttachTests(PlatformAndAttachCase):
    """2026-12-14, Mistake Not: a corroborated cluster whose outlets are all
    corroborate-only (no postable link) may link a primary outlet's original that
    did not join the cluster. Cluster c093 (Android 18 Bluetooth audio from
    PhoneArena + Android Headlines) was dropped as "no postable link" while
    Android Authority's original sat in its own cluster."""

    AA_TITLE = "Google is finally working on a Bluetooth audio upgrade users asked for in 2019"
    AA_URL = "https://androidauthority.com/android-18-beta-1-sbc-dual-channel-mode-teardown-3745931"
    PA_TITLE = "Android 18 could make even basic Bluetooth headphones sound better"
    PA_URL = "https://phonearena.com/news/android-18-could-make-even-basic-bluetooth-headphones-sound-better_id185561"
    AH_TITLE = "Android 18 May Make Your Old Bluetooth Speaker Sound Better With a Long-Overdue Upgrade"
    AH_URL = "https://androidheadlines.com/2026/12/android-18-sbc-dual-channel-bluetooth-audio.html"

    def c093(self, aa_hours_ago: float = 11) -> list[poster.Item]:
        return [
            self.prim("androidauthority-news", self.AA_TITLE, self.AA_URL, hours_ago=aa_hours_ago),
            self.prim("phonearena", self.PA_TITLE, self.PA_URL, hours_ago=6),
            self.prim("androidheadlines", self.AH_TITLE, self.AH_URL, hours_ago=4),
        ]

    def bt_cluster(self, clusters) -> poster.Cluster:
        return next(c for c in clusters if any(i.source_id == "phonearena" for i in c.items))

    def test_c093_picks_up_the_android_authority_link(self) -> None:
        to_post, clusters = self.poll(self.c093() + self.fillers())
        cl = self.bt_cluster(clusters)
        self.assertEqual(sorted(cl.outlets), ["androidheadlines", "phonearena"])
        self.assertNotIn("androidauthority-news", [i.source_id for i in cl.items])
        self.assertIn(cl, to_post, self.explain(clusters, to_post))
        self.assertEqual(cl.post_url, self.AA_URL)
        self.assertEqual(cl.post_title, self.AA_TITLE)
        self.assertIn("primary original androidauthority-news", cl.attach_why)
        # Score, outlets and BIG are untouched by the attach.
        self.assertEqual(len(cl.outlets), 2)
        self.assertFalse(cl.big)
        self.assertIn("link: primary original", poster.describe(cl))

    def test_unrelated_android_authority_story_is_not_attached(self) -> None:
        # Attach behaviour only: the 2026-12-16 primary-original re-find is off here
        # (it is covered by PrimaryOriginalRefindTests).
        self.cfg.setdefault("link_choice", {})["refind_primary_original"] = False
        other = self.prim("androidauthority-news",
                          "Android 18 Beta 1 makes it clearer which apps cannot see your precise location",
                          "https://www.androidauthority.com/android-18-beta-1-precise-location-3743999/", hours_ago=9)
        items = self.c093()[1:] + [other] + self.fillers()
        to_post, clusters = self.poll(items)
        cl = self.bt_cluster(clusters)
        self.assertNotIn(cl, to_post)
        self.assertEqual(cl.skip, "no postable link (only corroborating sources)")
        self.assertEqual(cl.attach_why, "")

    def test_non_primary_outlet_and_late_original_are_not_attached(self) -> None:
        # Attach behaviour only: the 2026-12-16 primary-original re-find is off here
        # (it is covered by PrimaryOriginalRefindTests).
        self.cfg.setdefault("link_choice", {})["refind_primary_original"] = False
        # Same story, but from Android Police (not a primary outlet).
        ap = self.prim("androidpolice-news", self.AA_TITLE, self.AA_URL.replace("androidauthority", "androidpolice"), hours_ago=11)
        to_post, clusters = self.poll(self.c093()[1:] + [ap] + self.fillers())
        self.assertEqual(self.bt_cluster(clusters).skip, "no postable link (only corroborating sources)")
        # The AA piece lands long after the cluster's last article: not its original.
        late = self.c093()
        late[1].published = self.now - timedelta(hours=10)
        late[2].published = self.now - timedelta(hours=9)
        late[0].published = self.now - timedelta(hours=1)
        to_post, clusters = self.poll(late + self.fillers())
        self.assertEqual(self.bt_cluster(clusters).skip, "no postable link (only corroborating sources)")

    def test_no_attach_when_the_cluster_already_has_a_postable_item(self) -> None:
        nine = self.prim("9to5google", "Android 18 may make Bluetooth speakers sound better with SBC dual channel",
                         "https://9to5google.com/2026/12/android-18-sbc-dual-channel/", hours_ago=5)
        to_post, clusters = self.poll(self.c093() + [nine] + self.fillers())
        cl = self.bt_cluster(clusters)
        self.assertEqual(cl.attach_why, "")
        self.assertIn(cl.post_url, {nine.url, self.AA_URL})

    def test_single_corroborating_outlet_is_not_attached(self) -> None:
        # Attach behaviour only: the 2026-12-16 primary-original re-find is off here
        # (it is covered by PrimaryOriginalRefindTests).
        self.cfg.setdefault("link_choice", {})["refind_primary_original"] = False
        to_post, clusters = self.poll([self.c093()[0], self.c093()[2]] + self.fillers())
        cl = next(c for c in clusters if any(i.source_id == "androidheadlines" for i in c.items))
        self.assertEqual(cl.attach_why, "")

    def test_attached_link_already_posted_or_on_the_community_is_skipped(self) -> None:
        items = self.c093() + self.fillers()
        ours = {
            "id": 7, "title": self.AA_TITLE, "url": self.AA_URL, "norm_url": poster.normalize_url(self.AA_URL),
            "cluster_urls": [poster.normalize_url(self.AA_URL)], "toks": poster.tokens(self.AA_TITLE),
            "strong": [], "weak": [], "evs": [], "primary_links": [],
            "posted_at": (self.now - timedelta(hours=3)).isoformat(), "when": (self.now - timedelta(hours=3)).isoformat(),
            "by": "AndroidNews(v2)", "source": "v2",
        }
        to_post, clusters = self.poll(items, posted=[ours])
        cl = self.bt_cluster(clusters)
        self.assertNotIn(cl, to_post)
        self.assertTrue(cl.skip.startswith("duplicate url") or cl.skip.startswith("already in") or "same story" in cl.skip, cl.skip)
        human = self.record("Google working on a Bluetooth audio upgrade", post_id=9)
        human["norm_url"] = poster.normalize_url(self.AA_URL)
        human["cluster_urls"] = [poster.normalize_url(self.AA_URL)]
        to_post, clusters = self.poll(items, lemmy=[human])
        self.assertNotIn(self.bt_cluster(clusters), to_post)
        self.assertTrue(self.bt_cluster(clusters).skip.startswith("already in !android"), self.bt_cluster(clusters).skip)

    def test_slug_tokens(self) -> None:
        self.assertEqual(
            poster.url_slug_tokens(self.AH_URL),
            {poster.stem(t) for t in ("android", "18", "sbc", "dual", "channel", "bluetooth", "audio")} - poster.STOPWORDS,
        )
        self.assertNotIn("id185561", poster.url_slug_tokens(self.PA_URL))
        self.assertNotIn("3745931", poster.url_slug_tokens(self.AA_URL))


RPDUO_URL = "https://wiki.lineageos.org/devices/RPDuo"
RPDUO_HTML = """<!DOCTYPE html><html><head><meta charset="utf-8">
<title>Info about RPDuo | LineageOS Wiki</title></head><body>
<div class="post-title"><h1 class="post-title-main">Retroid Pocket Duo</h1>
<h4>codename: RPDuo</h4></div>
<table><tr><th scope="row">Maintainers</th><td><ul><li>LuK1337</li></ul></td></tr>
    <tr>
        <th scope="row">Current version</th>
        <td>
            <ul>
                <li>24.0 (Android 17)</li>
            </ul>
        </td>
    </tr>
    <tr><th scope="row">Kernel version</th><td><ul><li>6.6</li></ul></td></tr></table>
</body></html>"""
RPDUO_TITLE = "LineageOS 24.0 (Android 17) now officially supports the Retroid Pocket Duo"


class TemplateTitleTests(PlatformAndAttachCase):
    """2026-12-15, Mistake Not (Cole spotted it): post 49952553 went out as the
    raw wiki <title> "Info about RPDuo | LineageOS Wiki". A scraped page title
    that is a page template is never posted."""

    def setUp(self) -> None:
        super().setUp()
        self._http_get = poster.http_get
        poster._TITLE_CACHE.clear()
        self.pages: dict[str, str] = {}

        def fake_get(url, ua, accept=None, timeout=25):
            if url not in self.pages:
                raise OSError("no such page")
            return 200, url, self.pages[url]
        poster.http_get = fake_get

    def tearDown(self) -> None:
        poster.http_get = self._http_get
        poster._TITLE_CACHE.clear()

    def test_template_titles_are_recognised(self) -> None:
        for t in ("Info about RPDuo | LineageOS Wiki", "Info about Pixel 9 Pro XL", "Install LineageOS | LineageOS Wiki",
                  "Some page | Example Wiki", "RPDuo", "", "  "):
            self.assertTrue(poster.is_template_title(t), t)
        for t in ("LineageOS now officially supports the Odin3 Portal and Retroid Pocket Duo",
                  "Android 17 QPR1 Beta 3 is out", "Pixel Feature Drop | Google blog post"):
            self.assertFalse(poster.is_template_title(t), t)

    def test_lineageos_device_page_gets_a_built_title(self) -> None:
        self.assertEqual(poster.parse_page_title(RPDUO_URL, RPDUO_HTML), RPDUO_TITLE)
        self.assertEqual(poster.parse_page_title(RPDUO_URL + "/", RPDUO_HTML), RPDUO_TITLE)

    def test_lineageos_page_without_a_version_or_h1_has_no_title(self) -> None:
        no_ver = RPDUO_HTML.replace("Current version", "Something else")
        self.assertIsNone(poster.parse_page_title(RPDUO_URL, no_ver))
        no_h1 = RPDUO_HTML.replace("<h1", "<h2").replace("</h1>", "</h2>")
        self.assertIsNone(poster.parse_page_title(RPDUO_URL, no_h1))
        odd = RPDUO_HTML.replace("24.0 (Android 17)", "<b>soon</b> maybe")
        self.assertIsNone(poster.parse_page_title(RPDUO_URL, odd))

    def test_other_wiki_pages_and_subpages_are_not_built(self) -> None:
        # Not a device page, and not on the LineageOS wiki: only the template check applies.
        self.assertIsNone(poster.parse_page_title("https://wiki.lineageos.org/devices/RPDuo/install", RPDUO_HTML))
        self.assertIsNone(poster.parse_page_title("https://wiki.example.org/devices/RPDuo", RPDUO_HTML))

    def test_normal_page_titles_are_unchanged(self) -> None:
        page = '<html><head><title>Android 17 QPR1 Beta 3 | Android Developers</title></head></html>'
        self.assertEqual(poster.parse_page_title("https://developer.android.com/x", page), "Android 17 QPR1 Beta 3")
        og = '<meta property="og:title" content="Pixel Drop &amp; more"><title>x</title>'
        self.assertEqual(poster.parse_page_title("https://blog.google/x", og), "Pixel Drop & more")
        self.assertIsNone(poster.parse_page_title("https://blog.google/x", "<html></html>"))

    def cited_cluster(self, specs):
        items = []
        for source_id, title, url, hours in specs:
            it = self.prim(source_id, title, url, hours_ago=hours)
            it.primary_links = [RPDUO_URL]
            items.append(it)
        cl = poster.Cluster(items=items)
        poster.score_cluster(cl, self.cfg, self.now)
        return cl

    def test_cited_device_page_posts_the_built_title(self) -> None:
        # link_choice off = the old order: the cited wiki page is linked with the
        # built title. By default (2026-12-15) 9to5Google's article wins instead:
        # see LinkChoiceOutletFirstTests.
        self.cfg["link_choice"] = {"prefer_outlet_over_official": False}
        self.pages[RPDUO_URL] = RPDUO_HTML
        cl = self.cited_cluster([
            ("9to5google", "LineageOS now officially supports the Odin3 Portal and Retroid Pocket Duo",
             "https://9to5google.com/2026/12/14/lineageos-odin3-rpduo/", 10),
            ("androidauthority-news", "LineageOS brings Android 17 to the Odin 3 Portal and Retroid Pocket Duo",
             "https://www.androidauthority.com/lineageos-odin-3-retroid-3746000/", 2),
        ])
        poster.pick_representative(cl, self.cfg, True, "ua")
        self.assertEqual((cl.post_url, cl.post_title), (RPDUO_URL, RPDUO_TITLE))

    def test_template_only_page_falls_back_to_a_clean_article(self) -> None:
        self.pages[RPDUO_URL] = RPDUO_HTML.replace("Current version", "Nope")
        nine = "LineageOS now officially supports the Odin3 Portal and Retroid Pocket Duo"
        cl = self.cited_cluster([
            ("9to5google", nine, "https://9to5google.com/2026/12/14/lineageos-odin3-rpduo/", 10),
            ("androidauthority-news", "LineageOS brings Android 17 to the Odin 3 Portal and Retroid Pocket Duo",
             "https://www.androidauthority.com/lineageos-odin-3-retroid-3746000/", 2),
        ])
        poster.pick_representative(cl, self.cfg, True, "ua")
        self.assertEqual(cl.post_title, nine)
        self.assertNotIn("wiki.lineageos.org", cl.post_url)
        self.assertNotIn("Info about", cl.post_title)

    def test_template_only_page_with_no_clean_article_is_dropped_and_logged(self) -> None:
        # Fallback off: since 2026-12-16 x
        # link instead (see CorroboratingFallbackTests).
        self.cfg.setdefault("link_choice", {})["refind_primary_original"] = False
        self.pages[RPDUO_URL] = RPDUO_HTML.replace("Current version", "Nope")
        cl = self.cited_cluster([
            ("phonearena", "LineageOS now supports the Retroid Pocket Duo",
             "https://phonearena.com/news/lineageos-retroid-pocket-duo_id186000", 6),
            ("androidheadlines", "LineageOS Lands on the Retroid Pocket Duo",
             "https://androidheadlines.com/2026/12/lineageos-retroid-pocket-duo.html", 4),
        ])
        poster.pick_representative(cl, self.cfg, True, "ua")
        self.assertEqual(cl.post_url, "")
        cl.skip = poster.no_link_reason(cl)
        self.assertTrue(cl.skip.startswith("no postable link (only corroborating sources"), cl.skip)
        self.assertIn(RPDUO_URL, cl.skip)
        self.assertTrue(poster.is_drop(cl))
        line = poster.describe_drop(cl)
        self.assertIn("no postable link", line)
        self.assertNotIn("Info about", line)

    def test_unreachable_page_still_falls_back(self) -> None:
        cl = self.cited_cluster([
            ("9to5google", "LineageOS now officially supports the Odin3 Portal",
             "https://9to5google.com/2026/12/14/lineageos-odin3/", 10),
        ])
        cl.items[0].primary_links = [RPDUO_URL]
        poster.pick_representative(cl, self.cfg, True, "ua")
        self.assertEqual(cl.post_title, "LineageOS now officially supports the Odin3 Portal")



# ---------------------------------------------------------------------------
# PR #88 (Mistake Not, 2026-12-15)
# ---------------------------------------------------------------------------

C199_TITLE = "Android 18 Beta 1 lays the groundwork for rival AI assistants to get Gemini-like privileges"
LOCATION_POST = "Android 18 Beta 1 makes it clearer which apps cannot see your precise location"  # 49952552
AV2_POST = "Android 18 Beta 1 is laying the groundwork for AV2 video support"  # 49920038
C155_TITLE = "Android 18 Could Make Location Permissions a Little More Transparent"
GEMINI_AGENT_HUMAN = "'Gemini agent' in the Gemini app is a new continuous chat that proactively messages you"  # 49952605
GEMINI_AGENT_BLOG = "Meet the new Gemini agent, built to stay steps ahead"
GEMINI_AGENT_AA = "Google takes on ChatGPT Dots and Claude Duet with its free Gemini Agent"
GEMINI_AGENT_DL = "Everyone Can Use Gemini\u2019s New Agent for Free"
GEMINI_AGENT_AC = "Google's new Gemini Agent handles your errands for free \u2014 and it's coming for ChatGPT and Claude"


class VersionNoiseRareStemTests(PosterTestCase):
    """Item 1: c199 was dropped as already posted (post 49952552) on the rare
    stems 1, 18 and beta only. Version noise never makes a match on its own
    when both headlines have a subject of their own."""

    def test_c199_does_not_match_the_location_post(self) -> None:
        self.assertEqual(poster.rare_stem_overlap(C199_TITLE, LOCATION_POST), set())
        self.assertEqual(poster.rare_stem_overlap(LOCATION_POST, C199_TITLE), set())

    def test_c199_does_not_match_the_av2_post_on_an_idiom(self) -> None:
        # "lays the groundwork" is an idiom, not a subject (weak stems).
        self.assertEqual(poster.rare_stem_overlap(C199_TITLE, AV2_POST), set())
        for w in ("lay", "laying", "groundwork", "paves", "long", "awaited"):
            self.assertIn(poster.stem(w), poster.WEAK_STEMS, w)

    def test_same_story_with_a_real_shared_subject_still_matches(self) -> None:
        # c155 (Android Headlines) is the location story: 18 + location.
        self.assertEqual(poster.rare_stem_overlap(C155_TITLE, LOCATION_POST), {"18", "location"})

    def test_bare_release_headlines_still_match_on_the_version(self) -> None:
        self.assertEqual(
            poster.rare_stem_overlap("Android 18 Beta 1 is available for Pixel phones months early",
                                     "Google rolling out Android 18 Beta 1 for Pixel"),
            {"18", "beta", "1"})
        # A model code is not version noise: One UI 9.5 Beta 2 for the S26 still matches.
        self.assertTrue(poster.rare_stem_overlap("Samsung rolls out One UI 9.5 Beta 2 for Galaxy S26 series",
                                                 "Galaxy S26 series receives second One UI 9.5 beta update"))

    def test_version_noise_helper(self) -> None:
        for t in ("18", "1", "9.5", "qpr3", "dp2", "2026", "beta", "alpha", "canary", "preview", poster.stem("stable")):
            self.assertTrue(poster.is_version_noise(t), t)
        for t in ("s26", "av2", "location", "agent"):
            self.assertFalse(poster.is_version_noise(t), t)

    def test_c199_is_not_dropped_as_already_posted(self) -> None:
        it = self.item(C199_TITLE, "authority-media")
        cl = self.cluster([it])
        recs = [self.record(LOCATION_POST, by="baatliwala", post_id=49952552),
                self.record(AV2_POST, by="AndroidNews", post_id=49920038)]
        self.assertIsNone(poster.community_hit(cl, recs, ZeroSim(), 0.5, 0.8))
        # The real duplicate (c155 vs the location post) is still caught.
        dup = self.cluster([self.item(C155_TITLE, "androidheadlines")])
        hit = poster.community_hit(dup, recs[:1], ZeroSim(), 0.5, 0.8)
        self.assertIsNotNone(hit)
        self.assertIn("rare stems 18, location", hit)


class HumanEntityDedupeTests(PlatformAndAttachCase):
    """Item 2: bot post 49955994 "Meet the new Gemini agent" (blog.google,
    13:45 PST 12-14) went up 89 min after human post 49952605 (9to5Google,
    12:16 PST). They shared only "agent" as a rare stem (gemini is generic)
    and the similarity was 0.2-0.4, so every existing check missed."""

    def gemini_cluster_items(self) -> list[poster.Item]:
        return [
            self.prim("droidlife", GEMINI_AGENT_DL, "https://www.droid-life.com/2026/12/14/gemini-agent-free/", hours_ago=3.25),
            self.prim("androidauthority-news", GEMINI_AGENT_AA, "https://www.androidauthority.com/google-gemini-agent-launch-3746276/", hours_ago=2.5),
            self.prim("androidcentral", GEMINI_AGENT_AC, "https://www.androidcentral.com/apps-software/ai/gemini-agent", hours_ago=0.2),
        ]

    def human(self, title: str = GEMINI_AGENT_HUMAN, minutes_ago: float = 89, by: str = "baatliwala",
              post_id: int = 49952605) -> dict:
        r = self.record(title, by=by, post_id=post_id, url="https://9to5google.com/2026/12/14/gemini-app-agent/")
        r["when"] = (self.now - timedelta(minutes=minutes_ago)).isoformat()
        return r

    def test_anchored_entities(self) -> None:
        for t in (GEMINI_AGENT_HUMAN, GEMINI_AGENT_BLOG, GEMINI_AGENT_AA, GEMINI_AGENT_DL, GEMINI_AGENT_AC):
            self.assertEqual(poster.anchored_entities(t), {"gemini agent"}, t)
        # Version noise, model codes, established names and filler are never entities.
        for t in ("Android 18 Beta 1 lays the groundwork for rival AI assistants",
                  "Android Auto gets a new media player", "Gemini Live now lets you type and talk",
                  "Galaxy S26 Ultra gets One UI 9.5", "Pixel owners report a battery bug",
                  "WhatsApp is now getting Pixel-style call screening"):
            self.assertEqual(poster.anchored_entities(t), set(), t)

    def test_the_gemini_agent_cluster_is_skipped_after_the_human_post(self) -> None:
        items = self.gemini_cluster_items() + self.fillers()
        to_post, clusters = self.poll(items, lemmy=[self.human()])
        cl = next(c for c in clusters if any(i.title == GEMINI_AGENT_AA for i in c.items))
        self.assertNotIn(cl, to_post)
        self.assertIn("already in !android (post 49952605): human post on gemini agent", cl.skip or "")
        # Without the human post it would post (the bug).
        to_post, clusters = self.poll(items)
        self.assertTrue(any(GEMINI_AGENT_AA in (c.post_title or "") or any(i.title == GEMINI_AGENT_AA for i in c.items)
                            for c in to_post), self.explain(clusters, to_post))

    def test_bot_posts_old_human_posts_and_off_switch(self) -> None:
        cl = self.cluster(self.gemini_cluster_items())
        sim = poster.prepare(self.gemini_cluster_items() + self.fillers(), self.cfg)
        win = timedelta(hours=48)
        # Our own post never counts here (dedupe_hit / community_hit handle those).
        self.assertIsNone(poster.human_entity_hit(cl, [self.human(by="AndroidNews")], sim, self.now, "AndroidNews", 12, win))
        # A human post more than 12 h before the story's first article is a different story.
        old = self.human(minutes_ago=(3.25 + 12.5) * 60)
        self.assertIsNone(poster.human_entity_hit(cl, [old], sim, self.now, "AndroidNews", 12, win))
        # ... but one 11 h before the story started still counts.
        recent = self.human(minutes_ago=(3.25 + 11) * 60)
        self.assertIsNotNone(poster.human_entity_hit(cl, [recent], sim, self.now, "AndroidNews", 12, win))
        # 0 = off.
        self.assertIsNone(poster.human_entity_hit(cl, [self.human()], sim, self.now, "AndroidNews", 0, win))

    def test_story_stays_blocked_after_the_human_post_is_12h_old(self) -> None:
        # 168 h replay: without anchoring on the story start, AA's article posted at
        # 00:30 PST 12-15, 12 h 14 min after the human post.
        cl = self.cluster(self.gemini_cluster_items())
        sim = poster.prepare(self.gemini_cluster_items() + self.fillers(), self.cfg)
        later = self.now + timedelta(hours=11)
        self.assertIsNotNone(poster.human_entity_hit(cl, [self.human()], sim, later, "AndroidNews", 12, timedelta(hours=48)))

    def test_different_products_and_version_only_titles_do_not_match(self) -> None:
        cl = self.cluster(self.gemini_cluster_items())
        sim = poster.prepare(self.gemini_cluster_items() + self.fillers(), self.cfg)
        win = timedelta(hours=48)
        for title in ("Gemini Notebook can now turn your notes into comics",
                      "Gemini Live gets new voices",
                      "Android 18 Beta 1 makes it clearer which apps cannot see your precise location"):
            self.assertIsNone(poster.human_entity_hit(cl, [self.human(title)], sim, self.now, "AndroidNews", 12, win), title)

    def test_config_has_the_window(self) -> None:
        self.assertEqual(self.cfg["clustering"]["human_entity_hours"], 12)


SHIELD_AH = "NVIDIA Is Testing Dolby Vision on a New Shield TV Seven Years After the 2019 Model"
SHIELD_9TO5 = "A new NVIDIA Shield TV could be coming soon"


class TvHardwareRelevanceTests(PosterTestCase):
    """Item 3: the NVIDIA Shield TV successor stories (AH c201, 9to5 c205) were
    tagged "not Android-related"."""

    def test_shield_and_google_tv_hardware_are_relevant(self) -> None:
        for title in (SHIELD_AH, SHIELD_9TO5, "NVIDIA Shield Pro gets a new update",
                      "Chromecast with Google TV gets a price cut", "The new Google TV Streamer is here",
                      "Walmart's onn 4K Pro streaming box gets a refresh", "Android TV box maker releases firmware"):
            self.assertTrue(self.item(title).relevant, title)

    def test_shield_as_an_ordinary_word_is_not(self) -> None:
        for title in ("Shield your data from trackers with this browser trick",
                      "A privacy shield for your laptop camera"):
            self.assertFalse(self.item(title).relevant, title)


class XrRelevanceTests(PosterTestCase):
    """(c) The Xreal Aura hand-tracking story on 12-14 (4 outlets, score up to 7)
    was dropped as not Android-related."""

    def test_xr_headsets_are_relevant(self) -> None:
        for title in XREAL_TITLES + ("Samsung Galaxy XR gets a new update",
                                     "Android XR adds hand tracking improvements",
                                     "Android-XR headsets gain eye tracking"):
            self.assertTrue(self.item(title).relevant, title)

    def test_other_xreal_glasses_and_plain_xr_words_are_not(self) -> None:
        for title in ("Xreal One Pro glasses get a firmware update",
                      "Meta's next XR headset leaks in renders"):
            self.assertFalse(self.item(title).relevant, title)


class LinkChoiceOutletFirstTests(PlatformAndAttachCase):
    """Item 4: link a major outlet's article instead of the official or cited
    primary page whenever the cluster has one. blog.google has an all-time
    median score of 3.5 (n=6); the LineageOS wiki link scored 7 vs 29 for
    9to5Google's article on the same story."""

    BLOG_URL = "https://blog.google/innovation-and-ai/products/gemini-app/new-gemini-agent"

    def setUp(self) -> None:
        super().setUp()
        self._http_get = poster.http_get
        poster._TITLE_CACHE.clear()
        self.pages: dict[str, str] = {}

        def fake_get(url, ua, accept=None, timeout=25):
            if url not in self.pages:
                raise OSError("no such page")
            return 200, url, self.pages[url]
        poster.http_get = fake_get

    def tearDown(self) -> None:
        poster.http_get = self._http_get
        poster._TITLE_CACHE.clear()

    def test_official_item_loses_to_a_major_outlet(self) -> None:
        blog = self.prim("keyword-android", GEMINI_AGENT_BLOG, self.BLOG_URL, hours_ago=4)
        aa = self.prim("androidauthority-news", GEMINI_AGENT_AA, "https://www.androidauthority.com/google-gemini-agent-launch-3746276/", 3)
        dl = self.prim("droidlife", GEMINI_AGENT_DL, "https://www.droid-life.com/2026/12/14/gemini-agent-free/", 3)
        cl = self.cluster([blog, aa, dl])
        poster.pick_representative(cl, self.cfg, False, "ua")
        self.assertEqual(cl.post_url, aa.url)
        self.assertIn("preferred over the official page", cl.link_why)
        cl.decision = "POST (ordinary)"
        self.assertIn("link: outlet article androidauthority-news", poster.describe(cl))

    def test_cited_blog_page_loses_to_a_major_outlet(self) -> None:
        # The real 12-14 case: no blog.google item in the cluster, but the
        # outlets cite it (cited page / OFFICIAL_INDEX path).
        self.pages[self.BLOG_URL] = f"<html><head><title>{GEMINI_AGENT_BLOG}</title></head></html>"
        aa = self.prim("androidauthority-news", GEMINI_AGENT_AA, "https://www.androidauthority.com/google-gemini-agent-launch-3746276/", 3)
        dl = self.prim("droidlife", GEMINI_AGENT_DL, "https://www.droid-life.com/2026/12/14/gemini-agent-free/", 3)
        ac = self.prim("androidcentral", GEMINI_AGENT_AC, "https://www.androidcentral.com/apps-software/ai/gemini-agent", 1)
        for it in (aa, dl, ac):
            it.primary_links = {self.BLOG_URL}
        cl = self.cluster([aa, dl, ac])
        poster.pick_representative(cl, self.cfg, True, "ua")
        self.assertEqual(cl.post_url, aa.url)
        self.assertIn("preferred over the cited primary page", cl.link_why)

    def test_lineageos_wiki_loses_to_9to5google(self) -> None:
        self.pages[RPDUO_URL] = RPDUO_HTML
        nine = self.prim("9to5google", "LineageOS now officially supports the Odin3 Portal and Retroid Pocket Duo",
                         "https://9to5google.com/2026/12/14/lineageos-odin3-rpduo/", 10)
        aa = self.prim("androidauthority-news", "LineageOS brings Android 17 to the Odin 3 Portal and Retroid Pocket Duo",
                       "https://www.androidauthority.com/lineageos-odin-3-retroid-3746000/", 2)
        for it in (nine, aa):
            it.primary_links = {RPDUO_URL}
        cl = self.cluster([nine, aa])
        poster.pick_representative(cl, self.cfg, True, "ua")
        self.assertEqual(cl.post_url, nine.url)

    def test_official_page_when_no_major_outlet_covers_it(self) -> None:
        blog = self.prim("keyword-android", GEMINI_AGENT_BLOG, self.BLOG_URL, hours_ago=4)
        dl = self.prim("droidlife", GEMINI_AGENT_DL, "https://www.droid-life.com/2026/12/14/gemini-agent-free/", 3)
        gsm = self.prim("gsmarena", "Google launches Gemini Agent for everyone", "https://www.gsmarena.com/gemini_agent-news-1.php", 3)
        cl = self.cluster([blog, dl, gsm])
        poster.pick_representative(cl, self.cfg, False, "ua")
        self.assertEqual(cl.post_url, self.BLOG_URL)
        self.assertEqual(cl.link_why, "")
        # A penalised major-outlet headline (rumor) does not beat the official page.
        rumor = self.prim("9to5google", "Google could soon launch a Gemini Agent, leak suggests", "https://9to5google.com/x-rumor/", 5)
        self.assertIn("rumor", rumor.flags)
        cl = self.cluster([blog, rumor])
        poster.pick_representative(cl, self.cfg, False, "ua")
        self.assertEqual(cl.post_url, self.BLOG_URL)

    def test_switch_off_restores_the_old_order(self) -> None:
        self.cfg["link_choice"] = {"prefer_outlet_over_official": False}
        blog = self.prim("keyword-android", GEMINI_AGENT_BLOG, self.BLOG_URL, hours_ago=4)
        aa = self.prim("androidauthority-news", GEMINI_AGENT_AA, "https://www.androidauthority.com/google-gemini-agent-launch-3746276/", 3)
        cl = self.cluster([blog, aa])
        poster.pick_representative(cl, self.cfg, False, "ua")
        self.assertEqual(cl.post_url, self.BLOG_URL)

    def test_primary_attach_prefers_an_outlet_original_over_blog_google(self) -> None:
        pa = self.prim("phonearena", "Google Gemini agent briefing calls checkout errands free launch",
                       "https://phonearena.com/news/gemini-agent-briefing-calls-checkout-errands_id1", hours_ago=3)
        ah = self.prim("androidheadlines", "Gemini agent free launch errands for everyone",
                       "https://androidheadlines.com/2026/12/gemini-agent-errands.html", hours_ago=2)
        blog = self.prim("keyword-android", "Gemini agent briefing calls checkout errands free launch today",
                         "https://blog.google/products/gemini/gemini-agent-briefing-calls-checkout-errands", hours_ago=5)
        aa = self.prim("androidauthority-news", "Gemini agent errands free launch briefing",
                       "https://www.androidauthority.com/gemini-agent-errands-free-launch-briefing-1", hours_ago=4)
        cl = poster.Cluster(items=[pa, ah])
        poster.score_cluster(cl, self.cfg, self.now)
        poster.SIM_REF[:] = [poster.prepare([pa, ah, blog, aa] + self.fillers(), self.cfg)]
        self.assertTrue(poster.attach_primary_original(cl, self.cfg, [blog, aa]))
        self.assertEqual(cl.post_url, aa.url)
        # With only the official candidate it still attaches the official one.
        cl = poster.Cluster(items=[pa, ah])
        poster.score_cluster(cl, self.cfg, self.now)
        self.assertTrue(poster.attach_primary_original(cl, self.cfg, [blog]))
        self.assertEqual(cl.post_url, blog.url)

    def test_config(self) -> None:
        self.assertTrue(self.cfg["link_choice"]["prefer_outlet_over_official"])
        self.assertEqual(self.cfg["link_choice"]["outlet_min_priority"], 2)



# ---------------------------------------------------------------------------
# PR #90 (Mistake Not, 2026-12-16)
# ---------------------------------------------------------------------------

CHIPS_DEAL_TITLE = ("Samsung could partner with Google to develop its next-gen chips, and the deal could bring "
                    "serious benefits to both tech giants")
C168_TITLE = "Android 18 Could Open Circle to Search and App Control to Rival AI Assistants"
C168_URL = "https://www.androidheadlines.com/2026/12/android-18-beta-1-rival-ai-assistants-circle-to-search.html"
C199_AA_TITLE = "Android 18 Beta 1 lays the groundwork for rival AI assistants to get Gemini-like privileges"
XREAL_TITLES = (
    "The first Xreal Aura update improves hand tracking, thermals, wired mirror quality, and more",
    "Xreal Aura addresses hand-tracking and other grievances in its first post-launch update",
    "XREAL AURA update tackles overheating, hand tracking, and more",
)


class BareDealContextTests(PosterTestCase):
    """(a) A business "deal" is not a shopping deal: Android Central's chips
    story (c202) was excluded at -8.5."""

    def test_business_deal_is_not_excluded(self) -> None:
        it = self.prim_ac()
        self.assertNotIn("deal", it.flags)
        cl = self.cluster([it])
        self.assertNotIn("deal", cl.flags)
        to_post, clusters = self.poll([it])
        self.assertFalse((clusters[0].skip or "").startswith("excluded"), self.explain(clusters, to_post))

    def prim_ac(self) -> poster.Item:
        src = next(s for s in self.cfg["sources"] if s["id"] == "androidcentral")
        it = poster.make_item(src, CHIPS_DEAL_TITLE,
                              "https://www.androidcentral.com/apps-software/samsung-could-partner-with-google-to-develop-its-next-gen-chips",
                              self.now - timedelta(hours=3))
        self.clf.classify(it)
        return it

    def test_bare_deal_needs_shopping_context(self) -> None:
        for title in ("Samsung and Google sign a deal for Tensor chips",
                      "Google licensing deal brings Gemini to Galaxy phones",
                      "New agreement: the deal between Nothing and Google",
                      "Today's Android app deals and freebies: Balatro, more"):
            self.assertNotIn("deal", self.item(title).flags, title)
        for title in ("This Razr Fold deal is way too good to miss: $200 off",
                      "Galaxy S26 FE deal: save 20%",
                      "Pixel 11 deal drops the price",
                      "Limited-time sale: the best Galaxy Watch deal",
                      "Use this coupon for a Pixel deal"):
            self.assertIn("deal", self.item(title).flags, title)

    def test_real_price_deals_are_still_excluded(self) -> None:
        for title in ("The Galaxy S26+ is at its cheapest price for months",
                      "Pixel Watch 5 hits a new all-time low",
                      "Galaxy Buds 4 Pro are $50 off",
                      "Deals: Pixel Watch 5 $170 off, Sony 1000XM4C $120 off, more",
                      "Galaxy S26 FE deal: $150 off at Amazon"):
            it = self.item(title, "9to5")
            self.assertIn("deal", it.flags, title)
            to_post, clusters = self.poll([it])
            self.assertEqual(to_post, [], title)
            self.assertTrue((clusters[0].skip or "").startswith("excluded (deal)"), (title, clusters[0].skip))

    def test_other_deal_phrase_still_counts_next_to_a_business_word(self) -> None:
        # Only the bare word is gated: an explicit phrase keeps the flag.
        self.assertIn("deal", self.item("Partner stores sell the Pixel 11 at its cheapest price").flags)


class PrimaryOriginalRefindTests(PlatformAndAttachCase):
    """(b) c168 (Android Headlines, score 3, 06:38 PST 12-16) was dropped as
    "no postable link (only corroborating sources)". AA's original (07:00 PST
    12-15) was 23.6 h earlier, outside the 6 h clustering window, and shared
    only 3 distinctive words (attach needs 4)."""

    AA_TITLE = C199_AA_TITLE
    AA_URL = "https://www.androidauthority.com/android-18-beta-1-ai-assistant-roles-apk-teardown-3746753/"

    def c168(self, hours_ago: float = 2) -> poster.Item:
        return self.prim("androidheadlines", C168_TITLE, C168_URL, hours_ago=hours_ago)

    def aa(self, hours_ago: float = 25.6) -> poster.Item:
        return self.prim("androidauthority-news", self.AA_TITLE, self.AA_URL, hours_ago=hours_ago)

    def cluster_of(self, clusters, it):
        return next(c for c in clusters if it in c.items)

    def test_c168_links_the_aged_out_android_authority_original(self) -> None:
        ah, aa = self.c168(), self.aa()
        self.assertEqual(ah.role, "corroborate")
        to_post, clusters = self.poll([ah, aa] + self.fillers())
        cl = self.cluster_of(clusters, ah)
        self.assertNotIn(aa, cl.items)  # did not cluster: too far apart
        self.assertGreaterEqual(cl.score, 3.0, cl.breakdown)
        self.assertIn(cl, to_post, self.explain(clusters, to_post))
        self.assertEqual(cl.post_url, self.AA_URL)
        self.assertEqual(cl.post_title, self.AA_TITLE)
        self.assertIn("re-found outside the clustering window", cl.attach_why)
        self.assertIn("assistant", cl.attach_why)

    def test_without_the_original_it_is_still_dropped(self) -> None:
        ah = self.c168()
        to_post, clusters = self.poll([ah] + self.fillers())
        cl = self.cluster_of(clusters, ah)
        self.assertEqual(to_post, [])
        self.assertEqual(cl.skip, "no postable link (only corroborating sources)")

    def test_switch_off_drops_it_as_before(self) -> None:
        self.cfg["link_choice"]["refind_primary_original"] = False
        ah = self.c168()
        to_post, clusters = self.poll([ah, self.aa()] + self.fillers())
        self.assertEqual(self.cluster_of(clusters, ah).skip, "no postable link (only corroborating sources)")

    def test_unrelated_or_too_old_original_is_not_used(self) -> None:
        ah = self.c168()
        other = self.prim("androidauthority-news",
                          "Android 18 Beta 1 makes it clearer which apps cannot see your precise location",
                          "https://www.androidauthority.com/android-18-beta-1-precise-location-3743999/", hours_ago=20)
        to_post, clusters = self.poll([ah, other] + self.fillers())
        self.assertEqual(self.cluster_of(clusters, ah).skip, "no postable link (only corroborating sources)")
        # Same story, but more than 48 h before the cluster.
        to_post, clusters = self.poll([ah, self.aa(hours_ago=2 + 49)] + self.fillers())
        self.assertEqual(self.cluster_of(clusters, ah).skip, "no postable link (only corroborating sources)")

    def test_version_noise_alone_does_not_refind(self) -> None:
        ah = self.prim("androidheadlines", "Android 18 Beta 1 could change how apps share files",
                       "https://www.androidheadlines.com/2026/12/android-18-beta-1-file-sharing.html", hours_ago=2)
        aa = self.prim("androidauthority-news", "Android 18 Beta 1 brings a new battery widget to Pixel",
                       "https://www.androidauthority.com/android-18-beta-1-battery-widget-1/", hours_ago=20)
        cl = poster.Cluster(items=[ah])
        poster.score_cluster(cl, self.cfg, self.now)
        self.assertFalse(poster.refind_primary_original(cl, self.cfg, [ah, aa] + self.fillers()))

    def test_existing_post_and_human_post_dedupe_run_first(self) -> None:
        ah, aa = self.c168(), self.aa()
        # A human already posted the AA original.
        human = self.record(self.AA_TITLE, by="baatliwala", post_id=50099003, url=self.AA_URL)
        to_post, clusters = self.poll([ah, aa] + self.fillers(), lemmy=[human])
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        self.assertTrue((self.cluster_of(clusters, ah).skip or "").startswith("already in !android"))
        # We already posted c199 ourselves.
        ours = dict(human, by="AndroidNews(v2)", source="v2", posted_at=human["when"], id=8)
        to_post, clusters = self.poll([ah, aa] + self.fillers(), posted=[ours])
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        cl = self.cluster_of(clusters, ah)
        self.assertTrue((cl.skip or "").startswith(("duplicate", "same story")), cl.skip)

    def test_refound_link_is_checked_against_our_posts(self) -> None:
        # The re-found URL is one of our earlier posts' cluster URLs, under an unrelated headline.
        ah, aa = self.c168(), self.aa()
        ours = self.record("Some earlier headline about something else entirely", by="AndroidNews(v2)")
        old_when = (self.now - timedelta(hours=5)).isoformat()
        ours.update(source="v2", posted_at=old_when, when=old_when, norm_url="https://example.com/other",
                    cluster_urls=[poster.normalize_url(self.AA_URL)])
        to_post, clusters = self.poll([ah, aa] + self.fillers(), posted=[ours])
        cl = self.cluster_of(clusters, ah)
        self.assertNotIn(cl, to_post)
        self.assertTrue((cl.skip or "").startswith("duplicate url"), cl.skip)

    def test_config(self) -> None:
        self.assertTrue(self.cfg["link_choice"]["refind_primary_original"])
        self.assertEqual(self.cfg["link_choice"]["refind_hours"], 48)


# ---------------------------------------------------------------------------
# 2026-12-18 audit: rumor penalty, major-outlet link, boilerplate stems, promos
# ---------------------------------------------------------------------------

RAZR_AA_TITLE = ("Motorola Razr Flex 27 tipped to feature an unannounced "
                 "Snapdragon 8 Gen 5 'Advanced' chip")
RAZR_AA_URL = "https://www.androidauthority.com/motorola-razr-flex-2027-snapdragon-8-gen-5-advanced-leak-3747988/"
RAZR_GSM_TITLE = "Motorola Razr Flex 27 to be powered by an upcoming 'advanced' Snapdragon chip"
RAZR_GSM_URL = "https://www.gsmarena.com/motorola_razr_flex_27_processor_tipped-news-75968.php"
RAZR_AH_TITLE = "Motorola Razr Flex 27 will use an advanced version of a 1-year-old chip"
RAZR_AH_URL = "https://www.androidheadlines.com/2026/12/motorola-razr-flex-27-will-use-an-advanced-version-of-a-1-year-old-chip.html"
RAZR_NINE_TITLE = "Motorola Razr Flex 27 will use an unannounced Snapdragon 8 Gen 5 chip"
RAZR_NINE_URL = "https://9to5google.com/2026/12/18/motorola-razr-flex-27-snapdragon/"

NUBIA_COLORS = "Nubia Z90 leak reveals colors and a new design ahead of launch"
RAZR_LEAK_HUMAN = "Motorola Razr Flex 27: Leak reveals everything about the wide-format foldable smartphone"
RAZR_US_PRICE = "Motorola Razr Flex 27 US price leaks with a Snapdragon 8 onboard"
SNAPDRAGON_PRICE = "Snapdragon 8 Elite Gen 6 prices leak, suggests it could cost up to $350"
SLEEP_APNEA_HUMAN = ("New Study Finds Samsung Galaxy Watch Helped Detect Signs of "
                     "Moderate-to-Severe Sleep Apnea")
SLEEP_APNEA_OTHER = ("Researchers say a Galaxy Watch can detect moderate and severe "
                     "sleep apnea")

WALLET_AP_TITLE = "Use the Samsung Wallet app and get a free $20 Samsung Cash Card"
WALLET_AP_URL = "https://www.androidpolice.com/use-the-samsung-wallet-app-and-get-a-free-20-samsung-cash-card/"
WALLET_AC_TITLE = "Samsung wants you to use its Wallet app and it's willing to pay you $20"
WALLET_AC_URL = ("https://www.androidcentral.com/phones/samsung-galaxy/"
                 "samsung-wants-you-to-use-its-wallet-app-and-its-willing-to-pay-you-usd20")
BUDS_DEAL_TITLE = "Limited-time deal makes the Pixel Buds Pro 2 a treat"


class TippedRumorAndMajorLinkTests(PlatformAndAttachCase):
    """2026-12-18 cluster c153, post 50130420. Solo Android Authority took the
    rumor penalty for "tipped" (-4.5 with the single-source extra). Once
    GSMArena joined with a cleaner headline, the penalty dropped and
    gsmarena.com beat androidauthority.com, so the cluster posted at 6 BIG."""

    def aa(self, hours_ago: float = 4) -> poster.Item:
        return self.prim("androidauthority-news", RAZR_AA_TITLE, RAZR_AA_URL, hours_ago)

    def gsm(self, hours_ago: float = 3) -> poster.Item:
        return self.prim("gsmarena", RAZR_GSM_TITLE, RAZR_GSM_URL, hours_ago)

    def ah(self, hours_ago: float = 2) -> poster.Item:
        return self.prim("androidheadlines", RAZR_AH_TITLE, RAZR_AH_URL, hours_ago)

    def test_solo_authority_headline_is_a_tipped_rumor(self) -> None:
        cl = self.cluster([self.aa()])
        self.assertIn("rumor", cl.flags)
        self.assertRegex(cl.flags["rumor"], r"(?i)tipped")
        # 1 outlet (+2) + rumor (-2.5) + single-source extra (-2).
        self.assertAlmostEqual(cl.score, -2.5, places=2)
        self.assertFalse(cl.big)

    def test_tipped_survives_a_clean_secondary_headline(self) -> None:
        aa, gsm, ah = self.aa(), self.gsm(), self.ah()
        self.assertNotIn("rumor", gsm.flags)
        self.assertNotIn("rumor", ah.flags)
        cl = self.cluster([aa, gsm, ah])
        self.assertEqual(sorted(cl.outlets), ["androidheadlines", "authority-media", "gsmarena"])
        self.assertIn("rumor", cl.flags)
        self.assertRegex(cl.flags["rumor"], r"(?i)tipped")
        # 3 outlets (+6) + rumor (-2.5). Not BIG (rumor_can_be_big is false).
        self.assertAlmostEqual(cl.score, 3.5, places=2)
        self.assertFalse(cl.big)
        poster.pick_representative(cl, self.cfg, False, "ua")
        self.assertEqual(cl.post_url, RAZR_AA_URL)
        self.assertNotIn("gsmarena.com", cl.post_url)

    def test_tipped_on_a_secondary_outlet_still_sticks(self) -> None:
        # Same rule as "leak": any title, not only the major outlet.
        aa = self.prim("androidauthority-news", RAZR_NINE_TITLE, RAZR_AA_URL, 4)
        gsm = self.prim("gsmarena", "Motorola Razr Flex 27 tipped to use a Snapdragon 8 chip",
                        RAZR_GSM_URL, 3)
        self.assertNotIn("rumor", aa.flags)
        self.assertIn("rumor", gsm.flags)
        cl = self.cluster([aa, gsm])
        self.assertIn("rumor", cl.flags)
        self.assertAlmostEqual(cl.score, 1.5, places=2)  # 2*2 - 2.5

    def test_clean_major_outlet_still_beats_a_penalized_major(self) -> None:
        aa = self.aa()
        nine = self.prim("9to5google", RAZR_NINE_TITLE, RAZR_NINE_URL, 3)
        gsm = self.gsm()
        self.assertIn("rumor", aa.flags)
        self.assertNotIn("rumor", nine.flags)
        cl = self.cluster([aa, nine, gsm])
        poster.pick_representative(cl, self.cfg, False, "ua")
        self.assertEqual(cl.post_url, RAZR_NINE_URL)

    def test_could_soon_and_reportedly_still_need_every_title(self) -> None:
        # Bare could/may/might and the other soft hedges are unchanged.
        fact = "WhatsApp is adding eSIM support on Android"
        for hedge in (
            "WhatsApp could soon add eSIM support on Android",
            "WhatsApp reportedly is adding eSIM support on Android",
            "WhatsApp may soon add eSIM support on Android",
            "WhatsApp might soon add eSIM support on Android",
        ):
            cl = self.cluster([
                self.prim("androidauthority-news", hedge,
                          "https://www.androidauthority.com/whatsapp-esim-hedge/", 3),
                self.prim("gsmarena", fact, "https://www.gsmarena.com/whatsapp_esim-news-1.php", 2),
            ])
            self.assertNotIn("rumor", cl.flags, hedge)
        self.assertNotIn("rumor", self.item("Samsung Galaxy S25 could be banned in the US").flags)
        self.assertNotIn("rumor", self.item("Pixel may get a new feature").flags)


class NewsBoilerplateStemTests(PosterTestCase):
    """2026-12-18: rare-stem human dedupe collided on leak/reveal and on
    8+leak+pric. Those words are not a story. Sleep-apnea coverage still is."""

    def test_boilerplate_words_cannot_match_on_their_own(self) -> None:
        for word in ("leak", "leaks", "leaked", "reveal", "reveals", "revealed",
                     "rumor", "rumors", "rumour", "spec", "specs", "specification",
                     "tip", "tipped", "tipster", "price", "prices", "pricing"):
            self.assertIn(poster.stem(word), poster.NEWS_BOILERPLATE_STEMS, word)
        # report/launch/update never become rare stems. beta stays version noise.
        for word in ("report", "launch", "update"):
            self.assertEqual(poster.rare_stems(word), set(), word)
        self.assertEqual(poster.rare_stems("beta"), {"beta"})
        # Single digits stay. Beta 1 and Nano Banana 3 still use them, but a
        # single digit plus only boilerplate is not a match.
        self.assertIn("8", poster.rare_stems(SNAPDRAGON_PRICE))
        self.assertIn("3", poster.lead_stems("Google launches Nano Banana 3"))
        self.assertEqual(
            poster.rare_stem_overlap("Leak reveals the price", "Rumored specs tipped the price"),
            set(),
        )

    def test_nubia_colors_do_not_match_the_razr_flex_leak(self) -> None:
        self.assertEqual(poster.rare_stem_overlap(NUBIA_COLORS, RAZR_LEAK_HUMAN), set())
        self.assertEqual(poster.rare_stem_overlap(RAZR_LEAK_HUMAN, NUBIA_COLORS), set())

    def test_razr_us_price_does_not_match_the_snapdragon_price_leak(self) -> None:
        self.assertEqual(poster.rare_stem_overlap(RAZR_US_PRICE, SNAPDRAGON_PRICE), set())
        self.assertEqual(poster.rare_stem_overlap(SNAPDRAGON_PRICE, RAZR_US_PRICE), set())
        human = self.record(SNAPDRAGON_PRICE, by="Mustachius_Grumpius", post_id=50120533,
                            url="https://lemdro.id/post/50120533")
        incoming = poster.Cluster(items=[self.item(RAZR_US_PRICE, "authority-media")])
        self.assertIsNone(poster.community_hit(incoming, [human], ZeroSim(), 0.5, 0.8))

    def test_sleep_apnea_still_dedupes_against_the_human_post(self) -> None:
        shared = poster.rare_stem_overlap(SLEEP_APNEA_HUMAN, SLEEP_APNEA_OTHER)
        self.assertIn("sleep", shared)
        self.assertIn("apnea", shared)
        self.assertIn("detect", shared)
        self.assertLess(poster.title_jaccard(SLEEP_APNEA_HUMAN, SLEEP_APNEA_OTHER), 0.8)
        human = self.record(SLEEP_APNEA_HUMAN, by="Mustachius_Grumpius", post_id=50091874,
                            url="https://lemdro.id/post/50091874")
        incoming = poster.Cluster(items=[self.item(SLEEP_APNEA_OTHER, "authority-media")])
        hit = poster.community_hit(incoming, [human], ZeroSim(), 0.5, 0.8)
        self.assertIn("rare stems", hit)
        self.assertIn("50091874", hit)
        self.assertIn("apnea", hit)

    def test_a_real_subject_plus_a_leak_word_still_matches(self) -> None:
        a = "Samsung Galaxy Watch sleep apnea study shows detection in a new paper"
        b = "Study finds the Galaxy Watch detected moderate sleep apnea"
        shared = poster.rare_stem_overlap(a, b)
        self.assertIn("apnea", shared)
        self.assertIn("sleep", shared)
        self.assertTrue(shared)


class PromoDealExclusionTests(PlatformAndAttachCase):
    """2026-12-18: the Samsung Wallet cash-card promo (post 50101476) scored
    4.0 and posted, and PhoneArena's "Limited-time deal" on the Pixel Buds
    Pro 2 was not a deal (it only stayed out at score 2.0)."""

    def test_wallet_and_buds_promos_are_deals(self) -> None:
        titles = (
            WALLET_AP_TITLE,
            "Use the Samsung Wallet app and get a FREE $20 Samsung cash card",
            WALLET_AC_TITLE,
            "Samsung wants you to use its Wallet app and is willing to pay you USD20",
            "Samsung wants you to use its Wallet app and is willing to pay you $20",
            BUDS_DEAL_TITLE,
            "limited time deal makes the Pixel Buds Pro 2 a treat",
            "Buy a Pixel and get a $25 gift card",
            "Claim a Samsung Cash Card this week",
        )
        for title in titles:
            self.assertIn("deal", self.item(title).flags, title)

    def test_wallet_cluster_is_hard_excluded(self) -> None:
        ap = self.prim("androidpolice-news", WALLET_AP_TITLE, WALLET_AP_URL, 2)
        ac = self.prim("androidcentral", WALLET_AC_TITLE, WALLET_AC_URL, 1)
        self.assertIn("deal", ap.flags)
        self.assertIn("deal", ac.flags)
        cl = self.cluster([ap, ac])
        self.assertIn("deal", cl.flags)
        self.assertLess(cl.score, 3.0, cl.breakdown)
        self.assertFalse(cl.big)
        to_post, clusters = self.poll([ap, ac])
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        touched = [c for c in clusters if ap in c.items or ac in c.items]
        self.assertTrue(touched, self.explain(clusters, to_post))
        for c in touched:
            self.assertTrue((c.skip or "").startswith("excluded (deal)"), (c.skip, c.breakdown))

    def test_limited_time_buds_deal_is_excluded(self) -> None:
        it = self.prim("phonearena", BUDS_DEAL_TITLE,
                       "https://www.phonearena.com/news/pixel-buds-pro-2-limited-time-deal_id1", 2)
        self.assertRegex(it.flags["deal"], r"(?i)limited[- ]time deal")
        to_post, clusters = self.poll([it])
        self.assertEqual(to_post, [])
        self.assertTrue((clusters[0].skip or "").startswith("excluded (deal)"), clusters[0].skip)

    def test_feature_news_is_not_a_promo(self) -> None:
        for title in (
            "Samsung Wallet adds support for gift cards",
            "Google Wallet can now store a cash card",
            "Samsung Wallet now lets you store gift cards and a cash card",
            "Pixel 11 costs $20 more after the price hike",
            "The update is free for Pixel phones",
            "Samsung and Google sign a deal for Tensor chips",
            "Google licensing deal brings Gemini to Galaxy phones",
            "Pixel 11 camera gets a new low-light mode",
        ):
            self.assertNotIn("deal", self.item(title).flags, title)


class AntigravityLaunchDedupeTests(PosterTestCase):
    """2026-12-21: AndroidNews posted the same Antigravity launch twice.

    Post 50287913 at 09:00 PT, cluster c058:
    "Google releases Antigravity app on Android and iPhone"
    (9to5Google + Android Authority, score 5.0).
    Post 50296077 at 11:30 PT, cluster c125:
    "Google rolls out Antigravity mobile app for Android and iOS"
    (Android Authority + Android Headlines, score 5.0).

    After generic words are stripped the headlines share only the rare
    stem "antigravity", so rare-stem dedupe missed. Antigravity is not a
    named entity, so similarity sat near 0.25. The two Android Authority
    articles were different URLs (the morning write-up vs the later
    rollout), so URL dedupe missed too. PR #82 did not exempt the pair:
    the earlier post is a release, not a preview, and it was only 2.5 h
    old."""

    RELEASE = "Google releases Antigravity app on Android and iPhone"
    ROLLOUT = "Google rolls out Antigravity mobile app for Android and iOS"
    RELEASE_URL = "https://9to5google.com/2026/12/21/google-antigravity-android-iphone/"
    ROLLOUT_URL = "https://www.androidauthority.com/google-antigravity-mobile-app-3748845/"
    AH_URL = "https://www.androidheadlines.com/2026/12/google-antigravity-mobile-app-android-ios.html"
    FIRST_LOOK = "Here's your first look at the Antigravity app on Android and iPhone"
    LEAK = "Antigravity Android app leak shows the mobile dashboard"
    FEATURE = "Antigravity adds GitHub code review on Android phones"
    POST_ID = 50287913
    # 11:30 PT on 21 Dec 2026, when the second cluster posted.
    NOW = datetime(2026, 12, 21, 11, 30, tzinfo=poster.PT).astimezone(timezone.utc)

    def release_record(self, title: str | None = None, hours_ago: float = 2.5,
                       url: str | None = None) -> dict:
        rec = self.record(title or self.RELEASE, by="AndroidNews", post_id=self.POST_ID,
                          url=url or self.RELEASE_URL)
        rec["when"] = (self.NOW - timedelta(hours=hours_ago)).isoformat()
        rec["posted_at"] = rec["when"]
        rec["toks"] = poster.tokens(rec["title"])
        rec["evs"] = sorted(poster.events(rec["title"]))
        strong, weak = poster.entities(rec["title"])
        rec["strong"] = sorted(strong)
        rec["weak"] = sorted(weak)
        return rec

    def rollout_cluster(self) -> poster.Cluster:
        items = [
            self.item(self.ROLLOUT, "authority-media",
                      published=self.NOW - timedelta(minutes=40), url=self.ROLLOUT_URL),
            self.item("Google Launches Antigravity App on Android, iOS", "androidheadlines",
                      published=self.NOW - timedelta(minutes=25), url=self.AH_URL),
        ]
        cl = poster.Cluster(items=items)
        poster.score_cluster(cl, self.cfg, self.NOW)
        return cl

    def test_the_live_pair_misses_rare_stems_and_similarity(self) -> None:
        self.assertEqual(poster.rare_stems(self.RELEASE), {"antigravity"})
        self.assertEqual(poster.rare_stems(self.ROLLOUT), {"antigravity"})
        self.assertEqual(poster.rare_stem_overlap(self.RELEASE, self.ROLLOUT), set())
        self.assertLess(poster.title_jaccard(self.RELEASE, self.ROLLOUT), 0.8)
        self.assertEqual(poster.event_families(self.RELEASE), {"launch"})
        self.assertEqual(poster.event_families(self.ROLLOUT), {"launch"})
        self.assertFalse(poster.is_preview_framing(self.RELEASE))
        self.assertTrue(poster.ROLLOUT_LAUNCH_OFFICIAL_RE.search(self.ROLLOUT))
        self.assertEqual(poster.launch_stem_overlap(self.ROLLOUT, self.RELEASE), {"antigravity"})

        items = [
            self.item(self.RELEASE, "9to5", published=self.NOW - timedelta(hours=3),
                      url=self.RELEASE_URL),
            self.item(self.ROLLOUT, "authority-media",
                      published=self.NOW - timedelta(minutes=40), url=self.ROLLOUT_URL),
        ]
        sim = poster.prepare(items, self.cfg)
        score, why = sim.score(items[0], items[1])
        self.assertLess(score, float(self.cfg["clustering"]["dedupe_threshold"]), why)
        self.assertIn("ent=0.00", why)

    def test_the_rollout_cluster_is_deduped_against_the_morning_release(self) -> None:
        cl = self.rollout_cluster()
        rec = self.release_record()
        sim = poster.prepare(cl.items, self.cfg)
        hit = poster.dedupe_hit(cl, [rec], sim, 0.5, "we posted")
        self.assertIsNotNone(hit)
        self.assertIn("launch stems", hit)
        self.assertIn("antigravity", hit)
        community = poster.community_hit(cl, [rec], sim, 0.5, 0.8)
        self.assertIsNotNone(community)
        self.assertIn("launch stems", community)
        self.assertIn(str(self.POST_ID), community)

        # Different URLs: the later Android Authority article is not the
        # morning link, which is why URL dedupe did not catch the pair.
        self.assertNotEqual(poster.normalize_url(self.RELEASE_URL),
                            poster.normalize_url(self.ROLLOUT_URL))

    def test_a_later_poll_does_not_repost_the_antigravity_launch(self) -> None:
        release = self.item(self.RELEASE, "9to5",
                            published=self.NOW - timedelta(hours=3), url=self.RELEASE_URL)
        rollout = self.item(self.ROLLOUT, "authority-media",
                            published=self.NOW - timedelta(minutes=40), url=self.ROLLOUT_URL)
        ah = self.item("Google Launches Antigravity App on Android, iOS", "androidheadlines",
                       published=self.NOW - timedelta(minutes=25), url=self.AH_URL)
        rec = self.release_record()
        rec["cluster_urls"] = [poster.normalize_url(self.RELEASE_URL)]
        rec["norm_url"] = poster.normalize_url(self.RELEASE_URL)
        to_post, clusters = self.poll(
            [release, rollout, ah], posted=[rec], now=self.NOW, lemmy=[rec])
        why = self.explain(clusters, to_post)
        self.assertEqual(to_post, [], why)
        skipped = [c for c in clusters if any("Antigravity" in i.title for i in c.items)
                   and "rolls out" in c.items[0].title]
        self.assertTrue(skipped, why)
        for c in skipped:
            self.assertTrue(c.skip, why)
            self.assertIn("launch stems", c.skip, why)

    def test_preview_or_leak_then_rollout_still_posts(self) -> None:
        cl = self.rollout_cluster()
        for title in (self.FIRST_LOOK, self.LEAK):
            self.assertTrue(poster.is_preview_framing(title), title)
            self.assertEqual(poster.launch_stem_overlap(self.ROLLOUT, title), set(), title)
            rec = self.release_record(title=title, hours_ago=5,
                                      url="https://news.example/antigravity-preview")
            # Similarity would swallow the rollout; PR #82 still lets it through
            # because the earlier post is a preview or leak.
            self.assertIsNone(poster.community_hit(cl, [rec], TokSim(tok=0.33), 0.5, 0.8), title)
            self.assertIsNone(poster.dedupe_hit(cl, [rec], TokSim(tok=0.33), 0.5, "we posted"), title)

    def test_a_later_feature_story_is_not_the_launch(self) -> None:
        rec = self.release_record()
        cl = poster.Cluster(items=[
            self.item(self.FEATURE, "9to5", url="https://news.example/antigravity-review"),
        ])
        self.assertNotIn("launch", poster.event_families(self.FEATURE))
        self.assertEqual(poster.launch_stem_overlap(self.FEATURE, self.RELEASE), set())
        self.assertIsNone(poster.dedupe_hit(cl, [rec], ZeroSim(), 0.5, "we posted"))
        self.assertIsNone(poster.community_hit(cl, [rec], ZeroSim(), 0.5, 0.8))

    def test_a_single_non_launch_stem_still_does_not_match(self) -> None:
        self.assertEqual(
            poster.rare_stem_overlap("Quark result today", "Quark finding today"),
            set(),
        )
        self.assertEqual(
            poster.launch_stem_overlap("Quark result today", "Quark finding today"),
            set(),
        )


# Live titles from the 2026-12-22/23 false-dedupe window. The Exynos 2700
# flagship SoC launch (score 11 BIG, cluster c016) was skipped against post
# 50329097 on rare stems 2700, s27, upgrad. Three weaker pairs collided on
# chang+hom, camera+use, and s27+upgrad.
EXYNOS_MODEM_POST = (
    "Exynos Modem 2700 revealed, and it could bring big satellite upgrades "
    "for some Galaxy S27 phones"
)  # 50329097
EXYNOS_SOC_AC = (
    "Samsung's Exynos 2700 is official, and it's promising big upgrades "
    "for the Galaxy S27"
)
EXYNOS_SOC_AA = (
    "Samsung announces Exynos 2700: Here's what the chip expected in the "
    "Galaxy S27 brings"
)
EXYNOS_SOC_SAMMOBILE = (
    "Galaxy S27's Exynos 2700 chip goes official with up to 33% more powerful GPU"
)
EXYNOS_MODEM_AC = "Samsung's new Exynos Modem 2700 is good news for the Galaxy S27"
EXYNOS_MODEM_GSMARENA = (
    "Samsung's Exynos Modem 2700 is bringing AI to Galaxy S27 connectivity"
)
GOOGLE_HOME_HOLIDAY = "Google Home Gets Massive Holiday Update With 20+ Changes"
ANDROID_18_DST_POST = (
    "Android 18 could notify you about daylight saving time changes back home"
)  # 50342105
MOTO_AI_PIN_CAMERA = (
    "Leaked Motorola Moto AI Pin uses a physical cover to block the camera"
)
GRAPHENEOS_CAMERA_POST = (
    "Motorola phones with GrapheneOS can still use Motorola camera app, "
    "no alternatives needed"
)  # 50376095
S27_OCEAN_MODE = (
    "Galaxy S27 Ocean Mode Could Be a Big Upgrade for Divers and Snorkelers"
)


class WeakStemAndModemFalseDedupeTests(PosterTestCase):
    """2026-12-22/23: weak action stems and a modem-qualified chip caused
    four false rare-stem dedupes, including the Exynos 2700 BIG miss."""

    def test_weak_action_words_are_not_rare_stems(self) -> None:
        for word in ("upgrade", "upgrades", "upgraded", "upgrading",
                     "change", "changes", "changed", "changing",
                     "use", "uses", "using", "used"):
            self.assertIn(poster.stem(word), poster.WEAK_STEMS, word)
            self.assertEqual(poster.rare_stems(word), set(), word)

    def test_exynos_2700_soc_does_not_match_the_modem_post(self) -> None:
        self.assertEqual(
            poster.rare_stem_overlap(EXYNOS_SOC_AC, EXYNOS_MODEM_POST), set())
        self.assertEqual(
            poster.rare_stem_overlap(EXYNOS_MODEM_POST, EXYNOS_SOC_AC), set())
        self.assertTrue(poster.title_component_conflict(
            EXYNOS_SOC_AC, EXYNOS_MODEM_POST))
        modem = self.record(EXYNOS_MODEM_POST, by="AndroidNews", post_id=50329097,
                            url="https://lemdro.id/post/50329097")
        cluster = poster.Cluster(items=[
            self.item(EXYNOS_SOC_AC, "androidcentral",
                      url="https://news.example/exynos-2700-ac"),
            self.item(EXYNOS_SOC_AA, "authority-media",
                      url="https://news.example/exynos-2700-aa"),
            self.item(EXYNOS_SOC_SAMMOBILE, "sammobile",
                      url="https://news.example/exynos-2700-sm"),
        ])
        self.assertIsNone(poster.community_hit(cluster, [modem], ZeroSim(), 0.5, 0.8))
        self.assertIsNone(poster.dedupe_hit(cluster, [modem], ZeroSim(), 0.5, "we posted"))

    def test_two_exynos_2700_soc_articles_still_dedupe(self) -> None:
        shared = poster.rare_stem_overlap(EXYNOS_SOC_AC, EXYNOS_SOC_AA)
        self.assertIn("2700", shared)
        self.assertIn("s27", shared)
        shared = poster.rare_stem_overlap(EXYNOS_SOC_AA, EXYNOS_SOC_SAMMOBILE)
        self.assertTrue(shared)
        posted = self.record(EXYNOS_SOC_AA, by="AndroidNews", post_id=50329100,
                             url="https://news.example/exynos-soc-aa")
        incoming = poster.Cluster(items=[
            self.item(EXYNOS_SOC_AC, "androidcentral",
                      url="https://news.example/exynos-soc-ac"),
        ])
        hit = poster.dedupe_hit(incoming, [posted], ZeroSim(), 0.5, "we posted")
        self.assertIsNotNone(hit)
        self.assertIn("rare stems", hit)
        self.assertIn("2700", hit)

    def test_two_exynos_modem_2700_articles_still_dedupe(self) -> None:
        shared = poster.rare_stem_overlap(EXYNOS_MODEM_POST, EXYNOS_MODEM_AC)
        self.assertIn("modem", shared)
        self.assertIn("2700", shared)
        shared = poster.rare_stem_overlap(EXYNOS_MODEM_AC, EXYNOS_MODEM_GSMARENA)
        self.assertIn("modem", shared)
        self.assertIn("2700", shared)
        posted = self.record(EXYNOS_MODEM_POST, by="AndroidNews", post_id=50329097,
                             url="https://lemdro.id/post/50329097")
        incoming = poster.Cluster(items=[
            self.item(EXYNOS_MODEM_GSMARENA, "gsmarena",
                      url="https://news.example/exynos-modem-gsma"),
        ])
        hit = poster.dedupe_hit(incoming, [posted], ZeroSim(), 0.5, "we posted")
        self.assertIsNotNone(hit)
        self.assertIn("rare stems", hit)
        self.assertIn("modem", hit)

    def test_google_home_holiday_does_not_match_the_android_18_dst_post(self) -> None:
        self.assertEqual(
            poster.rare_stem_overlap(GOOGLE_HOME_HOLIDAY, ANDROID_18_DST_POST),
            set(),
        )
        self.assertEqual(
            poster.rare_stem_overlap(ANDROID_18_DST_POST, GOOGLE_HOME_HOLIDAY),
            set(),
        )
        dst = self.record(ANDROID_18_DST_POST, by="AndroidNews", post_id=50342105,
                          url="https://lemdro.id/post/50342105")
        incoming = poster.Cluster(items=[
            self.item(GOOGLE_HOME_HOLIDAY, "droidlife",
                      url="https://www.droid-life.com/2026/12/21/google-home-holiday/"),
        ])
        self.assertIsNone(poster.community_hit(incoming, [dst], ZeroSim(), 0.5, 0.8))

    def test_moto_ai_pin_camera_cover_does_not_match_grapheneos_camera_app(self) -> None:
        self.assertEqual(
            poster.rare_stem_overlap(MOTO_AI_PIN_CAMERA, GRAPHENEOS_CAMERA_POST),
            set(),
        )
        self.assertEqual(
            poster.rare_stem_overlap(GRAPHENEOS_CAMERA_POST, MOTO_AI_PIN_CAMERA),
            set(),
        )
        graphene = self.record(GRAPHENEOS_CAMERA_POST, by="AndroidNews",
                               post_id=50376095,
                               url="https://lemdro.id/post/50376095")
        incoming = poster.Cluster(items=[
            self.item(MOTO_AI_PIN_CAMERA, "9to5",
                      url="https://news.example/moto-ai-pin-camera"),
        ])
        self.assertIsNone(poster.community_hit(incoming, [graphene], ZeroSim(), 0.5, 0.8))

    def test_galaxy_s27_ocean_mode_does_not_match_the_modem_post(self) -> None:
        self.assertEqual(
            poster.rare_stem_overlap(S27_OCEAN_MODE, EXYNOS_MODEM_POST), set())
        self.assertEqual(
            poster.rare_stem_overlap(EXYNOS_MODEM_POST, S27_OCEAN_MODE), set())
        modem = self.record(EXYNOS_MODEM_POST, by="AndroidNews", post_id=50329097,
                            url="https://lemdro.id/post/50329097")
        incoming = poster.Cluster(items=[
            self.item(S27_OCEAN_MODE, "androidheadlines",
                      url="https://news.example/s27-ocean-mode"),
        ])
        self.assertIsNone(poster.community_hit(incoming, [modem], ZeroSim(), 0.5, 0.8))
        self.assertIsNone(poster.dedupe_hit(incoming, [modem], ZeroSim(), 0.5, "we posted"))


class ExynosComponentClusterSplitTests(PosterTestCase):
    """2026-12-23 live poll after #93: clustering still merged Exynos 2700
    SoC articles with Exynos Modem 2700 articles. Dedupe then matched the
    modem headlines against post 50329097 and skipped the whole cluster."""

    def _exynos_items(self) -> list[poster.Item]:
        rows = (
            (EXYNOS_SOC_AC, "androidcentral", "https://news.example/exynos-soc-ac", 5.0),
            (EXYNOS_SOC_AA, "authority-media", "https://news.example/exynos-soc-aa", 4.5),
            (EXYNOS_SOC_SAMMOBILE, "sammobile", "https://news.example/exynos-soc-sm", 4.0),
            (EXYNOS_MODEM_AC, "androidcentral", "https://news.example/exynos-modem-ac", 3.5),
            (EXYNOS_MODEM_GSMARENA, "gsmarena", "https://news.example/exynos-modem-gsma", 3.0),
        )
        return [
            self.item(title, outlet, published=self.now - timedelta(hours=hours), url=url)
            for title, outlet, url, hours in rows
        ]

    def _modem_post(self) -> dict:
        rec = self.record(
            EXYNOS_MODEM_POST, by="AndroidNews", post_id=50329097,
            url="https://lemdro.id/post/50329097",
        )
        strong, weak = poster.entities(EXYNOS_MODEM_POST)
        rec["strong"] = sorted(strong)
        rec["weak"] = sorted(weak)
        rec["evs"] = sorted(poster.events(EXYNOS_MODEM_POST))
        rec["posted_at"] = rec["when"]
        return rec

    def test_mixed_exynos_2700_soc_and_modem_articles_split_into_two_clusters(self) -> None:
        items = self._exynos_items()
        sim = poster.prepare(items, self.cfg)
        soc = next(it for it in items if it.title == EXYNOS_SOC_AC)
        modem = next(it for it in items if it.title == EXYNOS_MODEM_AC)
        self.assertTrue(poster.title_component_conflict(soc.title, modem.title))
        s, why = sim.score(soc, modem)
        self.assertIn("guard(component-conflict)", why, why)
        self.assertLess(s, self.cfg["clustering"]["threshold"], f"{s:.3f} {why}")
        self.assertIsNone(poster._pair_merge_why(
            soc, modem, timedelta(hours=float(self.cfg["clustering"]["window_hours"])), sim))

        clusters = poster.cluster_items(items, sim, self.cfg["clustering"])
        soc_titles = {EXYNOS_SOC_AC, EXYNOS_SOC_AA, EXYNOS_SOC_SAMMOBILE}
        modem_titles = {EXYNOS_MODEM_AC, EXYNOS_MODEM_GSMARENA}
        soc_cls = [cl for cl in clusters if any(it.title in soc_titles for it in cl.items)]
        modem_cls = [cl for cl in clusters if any(it.title in modem_titles for it in cl.items)]
        self.assertEqual(len(soc_cls), 1, [[it.title for it in cl.items] for cl in clusters])
        self.assertEqual(len(modem_cls), 1, [[it.title for it in cl.items] for cl in clusters])
        self.assertIsNot(soc_cls[0], modem_cls[0], "SoC and modem articles merged into one cluster")
        self.assertEqual({it.title for it in soc_cls[0].items}, soc_titles)
        self.assertEqual({it.title for it in modem_cls[0].items}, modem_titles)

    def test_modem_post_dedupes_the_modem_cluster_and_the_soc_cluster_posts(self) -> None:
        items = self._exynos_items()
        modem = self._modem_post()
        sim = poster.prepare(items, self.cfg)
        soc_cluster = poster.Cluster(items=[it for it in items if "Modem" not in it.title])
        modem_cluster = poster.Cluster(items=[it for it in items if "Modem" in it.title])

        # Real similarity, not ZeroSim: SoC vs the modem post sits above 0.5
        # unless the component-conflict guard fires.
        self.assertIsNone(poster.community_hit(soc_cluster, [modem], sim, 0.5, 0.8))
        self.assertIsNone(poster.dedupe_hit(soc_cluster, [modem], sim, 0.5, "we posted"))
        modem_hit = poster.dedupe_hit(modem_cluster, [modem], sim, 0.5, "we posted")
        self.assertIsNotNone(modem_hit)
        self.assertTrue(
            "50329097" in modem_hit or "rare stems" in modem_hit,
            modem_hit,
        )

        to_post, clusters = self.poll(items, lemmy=[modem], posted=[modem])
        soc_cls = [cl for cl in clusters if any(it.title == EXYNOS_SOC_AC for it in cl.items)]
        modem_cls = [cl for cl in clusters if any(it.title == EXYNOS_MODEM_AC for it in cl.items)]
        self.assertEqual(len(soc_cls), 1, self.explain(clusters, to_post))
        self.assertEqual(len(modem_cls), 1, self.explain(clusters, to_post))
        self.assertIsNot(soc_cls[0], modem_cls[0])
        self.assertTrue(modem_cls[0].skip, self.explain(clusters, to_post))
        self.assertIn("50329097", modem_cls[0].skip)
        self.assertFalse(soc_cls[0].skip, self.explain(clusters, to_post))
        self.assertIn(soc_cls[0], to_post, self.explain(clusters, to_post))
        self.assertNotIn(modem_cls[0], to_post)


# Live titles from the 2026-12-23/24 false rare-stem dedupe. The YouTube
# Music cover-art rollout (score 5) was skipped against post 50337732 on
# cover+pin. The headlines share no brand or product: cover art + pinning
# vs lens cover + AI Pin. YouTube is not an OEM brand, so the Xiaomi vs
# iPhone guard did not fire, and cover is 5+ characters.
YOUTUBE_MUSIC_COVER = (
    "YouTube Music rolling out fullscreen cover art and Library pinning"
)
YOUTUBE_MUSIC_COVER_OTHER = (
    "YouTube Music adds fullscreen cover art and Library pinning"
)
MOTO_AI_PIN_POST = (
    "Motorola's Moto AI Pin surfaces in two colors with an automatic "
    "lens cover for privacy"
)  # 50337732
MOTO_AI_PIN_OTHER = (
    "Motorola Moto AI Pin leak shows two colors and an automatic camera lens cover"
)
MOTO_AI_PIN_LAUNCH = (
    "Motorola launches Moto AI Pin with an automatic lens cover"
)


class YoutubeMusicMotoAiPinFalseDedupeTests(PosterTestCase):
    """2026-12-23/24: cover+pin glued a YouTube Music rollout to the Moto
    AI Pin post. Named-product families keep those stories apart."""

    def test_youtube_music_cover_art_does_not_match_the_moto_ai_pin_post(self) -> None:
        self.assertEqual(
            poster.rare_stems(YOUTUBE_MUSIC_COVER) & poster.rare_stems(MOTO_AI_PIN_POST),
            {"cover", "pin"},
        )
        self.assertEqual(
            poster.title_product_families(YOUTUBE_MUSIC_COVER), {"youtube music"})
        self.assertEqual(
            poster.title_product_families(MOTO_AI_PIN_POST), {"motorola"})
        self.assertTrue(poster.title_product_conflict(
            YOUTUBE_MUSIC_COVER, MOTO_AI_PIN_POST))
        # A 3-stem Android 18 assistant pair can still match across named
        # features; the live miss was the weak two-stem cover+pin path.
        self.assertEqual(
            poster.rare_stem_overlap(
                "Android 18 Could Open Circle to Search and App Control to Rival AI Assistants",
                "Android 18 Beta 1 lays the groundwork for rival AI assistants to get Gemini-like privileges",
            ),
            {"18", "rival", "assistant"},
        )
        self.assertEqual(
            poster.rare_stem_overlap(YOUTUBE_MUSIC_COVER, MOTO_AI_PIN_POST), set())
        self.assertEqual(
            poster.rare_stem_overlap(MOTO_AI_PIN_POST, YOUTUBE_MUSIC_COVER), set())
        self.assertEqual(
            poster.launch_stem_overlap(YOUTUBE_MUSIC_COVER, MOTO_AI_PIN_POST), set())
        self.assertEqual(
            poster.launch_stem_overlap(MOTO_AI_PIN_POST, YOUTUBE_MUSIC_COVER), set())
        self.assertEqual(
            poster.launch_stem_overlap(YOUTUBE_MUSIC_COVER, MOTO_AI_PIN_LAUNCH), set())
        self.assertEqual(
            poster.launch_stem_overlap(MOTO_AI_PIN_LAUNCH, YOUTUBE_MUSIC_COVER), set())

        moto = self.record(MOTO_AI_PIN_POST, by="AndroidNews", post_id=50337732,
                           url="https://lemdro.id/post/50337732")
        yt_cluster = poster.Cluster(items=[
            self.item(YOUTUBE_MUSIC_COVER, "9to5",
                      url="https://9to5google.com/youtube-music-cover-art/"),
            self.item(YOUTUBE_MUSIC_COVER_OTHER, "androidpolice",
                      url="https://www.androidpolice.com/youtube-music-cover-art/"),
        ])
        self.assertIsNone(poster.community_hit(yt_cluster, [moto], ZeroSim(), 0.5, 0.8))
        self.assertIsNone(poster.dedupe_hit(yt_cluster, [moto], ZeroSim(), 0.5, "we posted"))

        yt = self.record(YOUTUBE_MUSIC_COVER, by="AndroidNews", post_id=50338001,
                         url="https://lemdro.id/post/50338001")
        moto_cluster = poster.Cluster(items=[
            self.item(MOTO_AI_PIN_POST, "androidcentral",
                      url="https://www.androidcentral.com/moto-ai-pin-colors/"),
        ])
        self.assertIsNone(poster.community_hit(moto_cluster, [yt], ZeroSim(), 0.5, 0.8))
        self.assertIsNone(poster.dedupe_hit(moto_cluster, [yt], ZeroSim(), 0.5, "we posted"))

    def test_two_youtube_music_cover_art_headlines_still_dedupe(self) -> None:
        shared = poster.rare_stem_overlap(
            YOUTUBE_MUSIC_COVER, YOUTUBE_MUSIC_COVER_OTHER)
        self.assertIn("cover", shared)
        self.assertIn("youtub", shared)
        self.assertIn("music", shared)
        posted = self.record(YOUTUBE_MUSIC_COVER, by="AndroidNews", post_id=50338001,
                             url="https://9to5google.com/youtube-music-cover-art/")
        incoming = poster.Cluster(items=[
            self.item(YOUTUBE_MUSIC_COVER_OTHER, "androidpolice",
                      url="https://www.androidpolice.com/youtube-music-cover-art/"),
        ])
        hit = poster.dedupe_hit(incoming, [posted], ZeroSim(), 0.5, "we posted")
        self.assertIsNotNone(hit)
        self.assertIn("rare stems", hit)
        self.assertIn("cover", hit)
        community = poster.community_hit(incoming, [posted], ZeroSim(), 0.5, 0.8)
        self.assertIsNotNone(community)
        self.assertIn("rare stems", community)

    def test_two_moto_ai_pin_headlines_still_dedupe(self) -> None:
        shared = poster.rare_stem_overlap(MOTO_AI_PIN_POST, MOTO_AI_PIN_OTHER)
        self.assertIn("pin", shared)
        self.assertIn("cover", shared)
        posted = self.record(MOTO_AI_PIN_POST, by="AndroidNews", post_id=50337732,
                             url="https://lemdro.id/post/50337732")
        incoming = poster.Cluster(items=[
            self.item(MOTO_AI_PIN_OTHER, "androidheadlines",
                      url="https://www.androidheadlines.com/moto-ai-pin-colors/"),
        ])
        hit = poster.dedupe_hit(incoming, [posted], ZeroSim(), 0.5, "we posted")
        self.assertIsNotNone(hit)
        self.assertIn("rare stems", hit)
        self.assertIn("pin", hit)
        community = poster.community_hit(incoming, [posted], ZeroSim(), 0.5, 0.8)
        self.assertIsNotNone(community)
        self.assertIn("rare stems", community)

    def test_youtube_and_youtube_music_stay_one_product_family(self) -> None:
        self.assertFalse(poster.title_product_conflict(
            "YouTube rolling out fullscreen cover art and Library pinning",
            YOUTUBE_MUSIC_COVER_OTHER,
        ))
        self.assertTrue(poster.rare_stem_overlap(
            "YouTube rolling out fullscreen cover art and Library pinning",
            YOUTUBE_MUSIC_COVER_OTHER,
        ))


def _rss_item(inner: str) -> str:
    return (
        '<?xml version="1.0"?><rss version="2.0" '
        'xmlns:content="http://purl.org/rss/1.0/modules/content/" '
        'xmlns:media="http://search.yahoo.com/mrss/">'
        "<channel><item>"
        "<title>Pixel 11 launched</title>"
        "<link>https://example.com/pixel-11</link>"
        f"{inner}"
        "</item></channel></rss>"
    )


class FeedImageExtractionTests(PosterTestCase):
    """RSS/Atom article images used as Lemmy custom_thumbnail."""

    def image(self, xml: str) -> str:
        items = poster.parse_feed(xml)
        self.assertEqual(len(items), 1)
        return items[0].get("image") or ""

    def test_media_content_prefers_largest_width(self) -> None:
        xml = _rss_item(
            '<media:content url="https://cdn.example.com/small.jpg" '
            'medium="image" width="320"/>'
            '<media:content url="https://cdn.example.com/large.jpg" '
            'type="image/jpeg" width="1280"/>'
            '<media:thumbnail url="https://cdn.example.com/thumb.jpg"/>'
        )
        self.assertEqual(self.image(xml), "https://cdn.example.com/large.jpg")

    def test_aa_shaped_media_content_medium_image(self) -> None:
        xml = (
            '<?xml version="1.0"?><rss version="2.0" '
            'xmlns:media="https://search.yahoo.com/mrss/" '
            'xmlns:content="http://purl.org/rss/1.0/modules/content/">'
            "<channel><item>"
            "<title>Survey says Google Messages needs more inbox categories</title>"
            "<link>https://www.androidauthority.com/google-messages-inbox-categories-poll-results-3749108/</link>"
            "<description><![CDATA[Readers want more order and more options.]]></description>"
            '<media:content name="AndroidAuthority" '
            'url="https://www.androidauthority.com/wp-content/uploads/2026/11/google-messages-2026-redesign-hero-2-scaled.jpg" '
            'medium="image"/>'
            "<content:encoded><![CDATA[<p>Body without a hero img.</p>]]></content:encoded>"
            "</item></channel></rss>"
        )
        self.assertEqual(
            self.image(xml),
            "https://www.androidauthority.com/wp-content/uploads/2026/11/google-messages-2026-redesign-hero-2-scaled.jpg",
        )

    def test_media_thumbnail(self) -> None:
        xml = _rss_item(
            '<media:thumbnail url="https://cdn.example.com/thumb.jpg" width="640"/>'
            '<enclosure url="https://cdn.example.com/encl.jpg" type="image/jpeg"/>'
        )
        self.assertEqual(self.image(xml), "https://cdn.example.com/thumb.jpg")

    def test_enclosure_image_mime(self) -> None:
        xml = _rss_item(
            '<enclosure url="https://cdn.example.com/hero.webp" type="image/webp" length="12"/>'
            "<description><![CDATA[<img src=\"https://cdn.example.com/from-body.jpg\"/>]]></description>"
        )
        self.assertEqual(self.image(xml), "https://cdn.example.com/hero.webp")

    def test_img_in_content_encoded(self) -> None:
        xml = _rss_item(
            "<description><![CDATA[Short blurb with no image.]]></description>"
            "<content:encoded><![CDATA["
            '<p><img src="https://cdn.example.com/from-encoded.jpg?w=1600&amp;strip=all"/></p>'
            "]]></content:encoded>"
        )
        self.assertEqual(
            self.image(xml),
            "https://cdn.example.com/from-encoded.jpg?w=1600&strip=all",
        )

    def test_img_in_description_when_no_encoded(self) -> None:
        xml = _rss_item(
            '<description><![CDATA[<div class="feat-image">'
            '<img src="https://9to5google.com/wp-content/uploads/hero.jpg"/>'
            "</div>]]></description>"
        )
        self.assertEqual(self.image(xml), "https://9to5google.com/wp-content/uploads/hero.jpg")

    def test_atom_content_img(self) -> None:
        xml = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <title>Android Auto redesign starts rolling out</title>
            <link rel="alternate" href="https://www.theverge.com/tech/android-auto"/>
            <content type="html">&lt;figure&gt;&lt;img src="https://cdn.example.com/verge.jpg"/&gt;&lt;/figure&gt;</content>
          </entry>
        </feed>"""
        self.assertEqual(self.image(xml), "https://cdn.example.com/verge.jpg")

    def test_no_image(self) -> None:
        xml = _rss_item("<description><![CDATA[Just text, no picture.]]></description>")
        self.assertEqual(self.image(xml), "")

    def test_relative_and_non_http_urls_are_ignored(self) -> None:
        xml = _rss_item(
            '<media:content url="/relative.jpg" medium="image"/>'
            '<media:thumbnail url="ftp://cdn.example.com/thumb.jpg"/>'
            '<enclosure url="images/hero.jpg" type="image/jpeg"/>'
            '<description><![CDATA[<img src="/also-relative.jpg"/>'
            '<img src="https://cdn.example.com/ok.jpg"/>]]></description>'
        )
        self.assertEqual(self.image(xml), "https://cdn.example.com/ok.jpg")

    def test_non_image_media_content_is_skipped(self) -> None:
        xml = _rss_item(
            '<media:content url="https://cdn.example.com/clip.mp4" medium="video" type="video/mp4"/>'
            '<media:thumbnail url="https://cdn.example.com/thumb.jpg"/>'
        )
        self.assertEqual(self.image(xml), "https://cdn.example.com/thumb.jpg")


class ClusterThumbnailAndPostPayloadTests(PosterTestCase):
    def test_thumbnail_comes_from_the_chosen_link_article(self) -> None:
        aa = self.item(
            "Google Messages inbox categories poll results",
            "authority-media",
            url="https://www.androidauthority.com/google-messages-inbox-categories-poll-results-3749108/",
        )
        nine = self.item(
            "Google Messages inbox categories poll results",
            "9to5",
            url="https://9to5google.com/google-messages-inbox-categories/",
        )
        aa.image = "https://www.androidauthority.com/wp-content/uploads/aa-hero.jpg"
        nine.image = "https://9to5google.com/wp-content/uploads/9to5-hero.jpg"
        cl = self.cluster([aa, nine])
        cl.rep = aa
        cl.post_url, cl.post_title = aa.url, aa.title
        self.assertEqual(poster.cluster_thumbnail(cl), aa.image)
        cl.rep = nine
        cl.post_url, cl.post_title = nine.url, nine.title
        self.assertEqual(poster.cluster_thumbnail(cl), nine.image)

    def test_thumbnail_follows_post_url_when_rep_is_a_different_outlet(self) -> None:
        aa = self.item(
            "Google Messages inbox categories poll results",
            "authority-media",
            url="https://www.androidauthority.com/google-messages-inbox-categories-poll-results-3749108/",
        )
        nine = self.item(
            "Google Messages inbox categories poll results",
            "9to5",
            url="https://9to5google.com/google-messages-inbox-categories/",
        )
        aa.image = "https://www.androidauthority.com/wp-content/uploads/aa-hero.jpg"
        nine.image = "https://9to5google.com/wp-content/uploads/9to5-hero.jpg"
        cl = self.cluster([aa, nine])
        cl.rep = aa
        cl.post_url, cl.post_title = nine.url, nine.title
        self.assertEqual(poster.cluster_thumbnail(cl), nine.image)
        self.assertNotEqual(poster.cluster_thumbnail(cl), aa.image)

    def test_missing_image_on_chosen_article_does_not_borrow_another_outlet(self) -> None:
        aa = self.item(
            "Google Messages inbox categories poll results",
            "authority-media",
            url="https://www.androidauthority.com/google-messages-inbox-categories-poll-results-3749108/",
        )
        nine = self.item(
            "Google Messages inbox categories poll results",
            "9to5",
            url="https://9to5google.com/google-messages-inbox-categories/",
        )
        nine.image = "https://9to5google.com/wp-content/uploads/9to5-hero.jpg"
        cl = self.cluster([aa, nine])
        cl.rep = aa
        cl.post_url, cl.post_title = aa.url, aa.title
        self.assertEqual(poster.cluster_thumbnail(cl), "")

    def test_cited_primary_page_without_an_item_has_no_thumbnail(self) -> None:
        nine = self.item(
            "Android 18 beta is rolling out",
            "9to5",
            url="https://9to5google.com/android-18-beta/",
        )
        nine.image = "https://9to5google.com/wp-content/uploads/9to5-hero.jpg"
        cl = self.cluster([nine])
        cl.rep = None
        cl.post_url = "https://developer.android.com/about/versions/18"
        cl.post_title = "Android 18"
        self.assertEqual(poster.cluster_thumbnail(cl), "")

    def test_create_post_includes_custom_thumbnail_only_when_image_exists(self) -> None:
        lemmy = poster.Lemmy("https://lemdro.id/api/v3", "AndroidNewsBot/2.0")
        captured: dict = {}

        def fake_request(method, path, params=None, body=None):
            captured["method"] = method
            captured["path"] = path
            captured["body"] = dict(body or {})
            return {"post_view": {"post": {"id": 1}}}

        lemmy._request = fake_request  # type: ignore[method-assign]
        lemmy.create_post(7, "Pixel 11 launched", "https://example.com/pixel-11")
        self.assertEqual(captured["method"], "POST")
        self.assertEqual(captured["path"], "/post")
        self.assertNotIn("custom_thumbnail", captured["body"])
        self.assertEqual(captured["body"]["url"], "https://example.com/pixel-11")

        lemmy.create_post(
            7, "Pixel 11 launched", "https://example.com/pixel-11",
            custom_thumbnail="https://cdn.example.com/pixel-11.jpg",
        )
        self.assertEqual(
            captured["body"]["custom_thumbnail"],
            "https://cdn.example.com/pixel-11.jpg",
        )

        lemmy.create_post(
            7, "Pixel 11 launched", "https://example.com/pixel-11",
            custom_thumbnail="/relative.jpg",
        )
        self.assertNotIn("custom_thumbnail", captured["body"])


    def test_create_post_routes_android_authority_thumbnail_via_worker(self) -> None:
        lemmy = poster.Lemmy("https://lemdro.id/api/v3", "AndroidNewsBot/2.0")
        captured: dict = {}

        def fake_request(method, path, params=None, body=None):
            captured["body"] = dict(body or {})
            return {"post_view": {"post": {"id": 1}}}

        lemmy._request = fake_request  # type: ignore[method-assign]
        lemmy.create_post(
            7, "AA story", "https://www.androidauthority.com/story-1/",
            custom_thumbnail=(
                "https://www.androidauthority.com/wp-content/uploads/2026/11/"
                "google-messages-2026-redesign-hero-2-scaled.jpg"
            ),
        )
        self.assertEqual(
            captured["body"]["custom_thumbnail"],
            "https://androidnews-feed-proxy.corvettecole.workers.dev/aa-img/"
            "2026/11/google-messages-2026-redesign-hero-2-scaled.jpg",
        )

        # AA image the Worker route cannot serve: no custom_thumbnail.
        lemmy.create_post(
            7, "AA story", "https://www.androidauthority.com/story-1/",
            custom_thumbnail="https://www.androidauthority.com/wp-content/uploads/hero.svg",
        )
        self.assertNotIn("custom_thumbnail", captured["body"])


class AndroidAuthorityThumbnailProxyTests(PosterTestCase):
    """AA thumbnails are rewritten to the feed-proxy Worker image route."""

    WORKER = "https://androidnews-feed-proxy.corvettecole.workers.dev/aa-img/"

    def test_rewrites_www_and_bare_hosts(self) -> None:
        for host in ("www.androidauthority.com", "androidauthority.com"):
            self.assertEqual(
                poster.thumbnail_fetch_url(
                    f"https://{host}/wp-content/uploads/2025/09/E-Ink-Devices-Reading-scaled.jpg"
                ),
                self.WORKER + "2025/09/E-Ink-Devices-Reading-scaled.jpg",
            )

    def test_drops_query_string_and_keeps_allowed_extensions(self) -> None:
        self.assertEqual(
            poster.thumbnail_fetch_url(
                "https://www.androidauthority.com/wp-content/uploads/2026/11/a.jpg?resize=300"
            ),
            self.WORKER + "2026/11/a.jpg",
        )
        for ext in ("jpeg", "png", "webp", "gif", "avif"):
            self.assertEqual(
                poster.thumbnail_fetch_url(
                    f"https://www.androidauthority.com/wp-content/uploads/2026/01/a.{ext}"
                ),
                self.WORKER + f"2026/01/a.{ext}",
            )

    def test_unroutable_aa_urls_are_omitted(self) -> None:
        for url in (
            "https://www.androidauthority.com/wp-content/uploads/hero.jpg",
            "https://www.androidauthority.com/wp-content/uploads/2026/11/a.svg",
            "https://www.androidauthority.com/wp-content/uploads/2026/11/sub/a.jpg",
            "https://www.androidauthority.com/wp-content/uploads/2026/11/a%20b.jpg",
            "https://www.androidauthority.com/images/a.jpg",
            "https://cdn.androidauthority.com/wp-content/uploads/2026/11/a.jpg",
        ):
            if "cdn." in url:
                # Not an AA host we rewrite; left unchanged.
                self.assertEqual(poster.thumbnail_fetch_url(url), url)
            else:
                self.assertEqual(poster.thumbnail_fetch_url(url), "", url)

    def test_non_aa_urls_unchanged(self) -> None:
        for url in (
            "https://cdn.example.com/pixel-11.jpg",
            "https://www.androidpolice.com/wp-content/uploads/2026/11/a.jpg",
            "https://notandroidauthority.com/wp-content/uploads/2026/11/a.jpg",
        ):
            self.assertEqual(poster.thumbnail_fetch_url(url), url)
        self.assertEqual(poster.thumbnail_fetch_url(""), "")


WALMART_GOOGLE_PAY = (
    "Walmart adds Google Pay in apps following tap-to-pay rollout in stores"
)


class GooglePayRelevanceTests(PosterTestCase):
    """2026-12-27: 9to5Google cluster c046, "Walmart adds Google Pay in apps
    following tap-to-pay rollout in stores", was dropped as not Android-related.
    Google Wallet was already on the include lists; Google Pay was not.
    poster.NAMED is clustering only and does not decide relevance."""

    def test_the_walmart_google_pay_headline_is_relevant(self) -> None:
        it = self.item(WALMART_GOOGLE_PAY, "9to5")
        self.assertTrue(it.relevant, WALMART_GOOGLE_PAY)
        to_post, clusters = self.poll([it])
        self.assertTrue(clusters, self.explain(clusters, to_post))
        self.assertNotEqual(clusters[0].skip, "not Android-related",
                            self.explain(clusters, to_post))

    def test_google_pay_stories_are_relevant_like_google_wallet(self) -> None:
        for title in (
            WALMART_GOOGLE_PAY,
            "Google Pay is coming to more merchants",
            "Google-Pay support arrives at more retailers",
            "Google Wallet can now store a cash card",
        ):
            self.assertTrue(self.item(title).relevant, title)
        wallet_slug = self.item(
            "Walmart adds in-app checkout",
            url="https://9to5google.com/2026/12/27/walmart-google-wallet-apps/",
        )
        pay_slug = self.item(
            "Walmart adds in-app checkout",
            url="https://9to5google.com/2026/12/27/walmart-google-pay-apps/",
        )
        self.assertTrue(wallet_slug.relevant)
        self.assertTrue(pay_slug.relevant)

    def test_apple_pay_and_generic_tap_to_pay_stay_unrelated(self) -> None:
        for title in (
            "Walmart adds Apple Pay in apps following tap-to-pay rollout in stores",
            "Apple Pay expands to more US retailers",
            "Walmart adds tap-to-pay in stores",
            "Contactless payments expand at more grocery chains",
        ):
            self.assertFalse(self.item(title).relevant, title)
            to_post, clusters = self.poll([self.item(title)])
            self.assertEqual(to_post, [], self.explain(clusters, to_post))
            self.assertTrue(all(c.skip == "not Android-related" for c in clusters),
                            self.explain(clusters, to_post))

    def test_google_play_is_still_relevant(self) -> None:
        self.assertTrue(self.item("Google Play adds a new payments feature").relevant)


GEMINI_BREACH_9TO5 = (
    "Google suffers 'cyber intrusion' over Christmas, Gemini Carbon & Hydrogen code stolen"
)
GEMINI_BREACH_AH = (
    "Google Confirms an Attacker Stole Gemini 4 Hydrogen and Carbon Code in a Holiday Breach"
)
GEMINI_FEATURE_QUICK_SHARE = "Google Gemini could soon let you send files over Quick Share"


class GeminiBreachAiFeatureTests(PosterTestCase):
    """2026-12-29: c158 / c162. Bare Gemini took the ai_feature -2 on a
    code-theft story, and the two headlines stayed in separate clusters."""

    def test_security_incident_headlines_clear_ai_feature(self) -> None:
        for title in (GEMINI_BREACH_9TO5, GEMINI_BREACH_AH):
            it = self.item(title)
            self.assertNotIn("ai_feature", it.flags, title)
        for title in (
            "Hackers stole Gemini source code in a weekend breach",
            "Gemini app hacked; user chats compromised",
            "Google confirms a cyberattack leaked Gemini Carbon source code",
            "Data leak of Gemini source code after holiday intrusion",
        ):
            self.assertNotIn("ai_feature", self.item(title).flags, title)

    def test_ordinary_gemini_feature_headlines_still_take_ai_feature(self) -> None:
        for title in (
            GEMINI_FEATURE_QUICK_SHARE,
            "The Gemini app is now available on lower-memory Android devices",
            "Gemini Live now lets you type and talk in the same chat",
            "This Gemini hack lets you send files over Quick Share",
        ):
            flags = self.item(title).flags
            self.assertIn("ai_feature", flags, title)
            self.assertEqual(flags["ai_feature"].lower(), "gemini", title)
        fluff = self.cluster([self.item(GEMINI_FEATURE_QUICK_SHARE, "9to5")])
        self.assertIn("ai_feature", fluff.flags)
        self.assertEqual(fluff.flags["ai_feature"].lower(), "gemini")

    def test_the_two_breach_headlines_cluster_and_clear_the_floor(self) -> None:
        items = [
            self.item(GEMINI_BREACH_9TO5, "9to5", published=self.now - timedelta(hours=2)),
            self.item(GEMINI_BREACH_AH, "androidheadlines",
                      published=self.now - timedelta(hours=1.5)),
        ]
        sim = poster.prepare(items, self.cfg)
        clusters = poster.cluster_items(items, sim, self.cfg["clustering"])
        self.assertEqual(len(clusters), 1, [([it.title for it in cl.items], cl.outlets)
                                            for cl in clusters])
        poster.score_cluster(clusters[0], self.cfg, self.now)
        cl = clusters[0]
        self.assertEqual(sorted(cl.outlets), ["9to5", "androidheadlines"])
        self.assertNotIn("ai_feature", cl.flags)
        self.assertEqual(cl.score, 4.0)
        self.assertEqual(cl.breakdown[0], "2 outlet(s) x2.0")

    def test_unrelated_breach_and_theft_headlines_stay_split(self) -> None:
        items = [
            self.item("Pixel 11 data breach exposes user emails", "9to5"),
            self.item("Samsung Galaxy S26 stolen from a store display", "androidheadlines"),
            self.item("LastPass suffers a data breach affecting Android users", "authority-media"),
            self.item(GEMINI_BREACH_9TO5, "gsmarena"),
        ]
        sim = poster.prepare(items, self.cfg)
        clusters = poster.cluster_items(items, sim, self.cfg["clustering"])
        self.assertEqual(len(clusters), 4, [([it.title[:50] for it in cl.items]) for cl in clusters])


IPHONE_20_PRO_SAMSUNG_DISPLAYS = (
    "The Elec: The iPhone 20 Pro models will use next-gen Samsung displays"
)


class AppleOnlyRelevanceTests(PosterTestCase):
    """2026-12-30: GSMArena posted the iPhone 20 Pro / Samsung displays
    headline to !android at 3.0 because include matches Samsung. A user
    reported it as off-topic. Apple-only stories stay out; supplier names
    are not Android relevance. Comparisons, switching, cross-platform
    features, and Samsung/Google stories that mention Apple as a competitor
    still pass."""

    def test_the_iphone_20_pro_samsung_displays_headline_is_rejected(self) -> None:
        it = self.item(IPHONE_20_PRO_SAMSUNG_DISPLAYS, "gsmarena")
        self.assertFalse(it.relevant, IPHONE_20_PRO_SAMSUNG_DISPLAYS)
        to_post, clusters = self.poll([it])
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        self.assertTrue(all(c.skip == "not Android-related" for c in clusters),
                        self.explain(clusters, to_post))

    def test_apple_only_headlines_with_supplier_mentions_are_rejected(self) -> None:
        for title in (
            "Apple reportedly approves use of Samsung's next-gen M17 OLED display for iPhone 20 Pro",
            "Samsung-made OLED panels headed to iPhone 20 Pro",
            "Samsung Display to supply iPhone 20 Pro panels",
            "Apple Watch Series 12 uses a Samsung-made display",
            "iPhone 20 Pro will use TSMC 2nm chips",
            "iPhone 18 Pro to use a Qualcomm modem",
            "iPhone 20 Pro could use BOE OLED panels",
        ):
            self.assertFalse(self.item(title).relevant, title)
            to_post, clusters = self.poll([self.item(title)])
            self.assertEqual(to_post, [], self.explain(clusters, to_post))
            self.assertTrue(all(c.skip == "not Android-related" for c in clusters),
                            self.explain(clusters, to_post))

    def test_android_vs_iphone_comparisons_still_pass(self) -> None:
        for title in (
            "Pixel 11 vs iPhone 20: which flagship wins?",
            "Samsung Galaxy S26 vs iPhone 18 camera test",
        ):
            self.assertTrue(self.item(title).relevant, title)

    def test_switching_from_iphone_to_android_still_passes(self) -> None:
        title = "Why I plan to move from iPhone to Android this year"
        self.assertTrue(self.item(title).relevant, title)

    def test_cross_platform_features_still_pass(self) -> None:
        for title in (
            "RCS encryption now works between Android and iPhone",
            "Android Quick Share can now send files to iPhone AirDrop",
            "Google Find Hub will work with Apple Find My on Android",
            "Apple Music for Android gets a redesign",
            "Apple TV app for Android adds offline downloads",
        ):
            self.assertTrue(self.item(title).relevant, title)

    def test_samsung_and_google_stories_that_mention_apple_as_a_competitor_still_pass(self) -> None:
        for title in (
            "Google Pixel 11 takes aim at the iPhone 20",
            "Galaxy S27 Ultra leak hints at iPhone 18 Pro-like colors, February launch",
            "Samsung announces huge 200MP camera sensor, but Galaxy S27 Ultra might miss out",
        ):
            self.assertTrue(self.item(title).relevant, title)

    def test_android_googlebook_and_chromeos_are_not_apple_only(self) -> None:
        for title in (
            "Anthropic's device screening controversy extends to Claude's Android and iOS apps",
            "You can now dual boot Googlebook OS and macOS",
            "ChromeOS and macOS get the same password manager update",
            "Chromebook owners can now run the new iPad app",
        ):
            self.assertFalse(poster.is_apple_only_story(title), title)

    def test_widened_apple_only_headlines(self) -> None:
        for title in (
            "New Apple Accounts in California now come with age checks",
            "What Apple's iCloud link checks could mean for your security",
            "App Store search ads expand to more countries",
            "Apple Pay adds a new checkout button in Safari",
            "Siri can now read your notifications out loud",
            "HomePod mini gets a software update",
            "iMessage adds a new edit window",
            "FaceTime SharePlay comes to more apps",
            "Apple Wallet's Digital ID feature now more useful in these US states",
        ):
            self.assertTrue(poster.is_apple_only_story(title), title)
            self.assertFalse(self.item(title).relevant, title)

    def test_widened_cross_platform_headlines_are_not_apple_only(self) -> None:
        for title in (
            "Apple Music for Android gets a redesign",
            "iMessage vs RCS: which encryption wins?",
            "Apple TV app on Google TV adds offline downloads",
            "Apple Pay comes to Galaxy phones in more markets",
            "Siri vs Gemini on Pixel phones",
            "App Store rules now apply to Android sideloading too",
        ):
            self.assertFalse(poster.is_apple_only_story(title), title)


class BrandRouteTests(PosterTestCase):
    """Sub-!android stories can go to one brand community when routes_enabled."""

    def setUp(self) -> None:
        super().setUp()
        self.cfg["routes_enabled"] = True

    def poll_routes(self, items, posted=None, lemmy=None, route_records=None, now=None):
        now = now or self.now
        sim = poster.prepare(items, self.cfg)
        state = {"version": 2, "posted": posted or [], "first_seen": {}}
        return poster.decide(
            items, self.cfg, state, lemmy or [], now, sim,
            resolve_primary=False, route_records=route_records or {},
        )

    def brand_posts(self, community: str, n: int) -> list[dict]:
        when = self.now - timedelta(hours=3)
        posts = []
        for i in range(n):
            url = f"https://example.com/{community}/{i}"
            posts.append({
                "title": f"{community} filler {i}",
                "url": url,
                "norm_url": url,
                "cluster_urls": [url],
                "toks": [community, "filler", str(i)],
                "strong": [],
                "weak": [],
                "evs": [],
                "primary_links": [],
                "posted_at": when.isoformat(),
                "when": when.isoformat(),
                "by": "AndroidNews(v2)",
                "source": "v2",
                "community": community,
            })
        return posts

    def test_config_defaults_with_routes_on(self) -> None:
        raw = yaml.safe_load(CFG_PATH.read_text())
        self.assertTrue(raw.get("routes_enabled"))
        self.assertEqual(raw["route_defaults"]["min_score"], 2.0)
        self.assertEqual(raw["route_defaults"]["daily_cap"], 3)
        self.assertEqual(raw["route_defaults"]["rumor_penalty"], -1.0)
        self.assertEqual(raw["route_defaults"]["max_age_hours"], 12)
        self.assertEqual(raw["route_defaults"]["min_gap_minutes"], 90)
        by_id = {r["id"]: r for r in raw["routes"]}
        self.assertEqual(by_id["googlepixel"]["daily_cap"], 2)
        for name in ("oneplus", "motorola", "xiaomi", "nothing", "sony"):
            self.assertFalse(by_id[name]["enabled"], name)

    def test_iphone_supplier_story_routes_to_apple(self) -> None:
        items = [
            self.item(IPHONE_20_PRO_SAMSUNG_DISPLAYS, "9to5"),
            self.item(IPHONE_20_PRO_SAMSUNG_DISPLAYS, "yahoo"),
        ]
        to_post, clusters = self.poll_routes(items)
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))
        self.assertEqual(to_post[0].community, "apple")
        self.assertIn("apple", to_post[0].decision)
        self.assertFalse(any(i.relevant for i in to_post[0].items))

    def test_samsung_leak_below_android_floor_routes_to_samsung(self) -> None:
        title = "Galaxy S27 Ultra leak shows a new camera"
        items = [self.item(title, "9to5"), self.item(title, "yahoo")]
        to_post, clusters = self.poll_routes(items)
        self.assertEqual(len(clusters), 1, self.explain(clusters, to_post))
        self.assertLess(clusters[0].score, 3.0, self.explain(clusters, to_post))
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))
        self.assertEqual(to_post[0].community, "samsung")

    def test_pixel_feature_drop_routes_to_googlepixel_not_google(self) -> None:
        title = "Pixel Feature Drop leak shows new camera tools"
        items = [self.item(title, "9to5")]
        to_post, clusters = self.poll_routes(items)
        self.assertLess(clusters[0].score, 3.0, self.explain(clusters, to_post))
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))
        self.assertEqual(to_post[0].community, "googlepixel")
        self.assertNotEqual(to_post[0].community, "google")

    def test_google_app_update_routes_to_google(self) -> None:
        title = "Google Messages adds a quieter spam folder"
        items = [self.item(title, "9to5")]
        to_post, clusters = self.poll_routes(items)
        self.assertLess(clusters[0].score, 3.0, self.explain(clusters, to_post))
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))
        self.assertEqual(to_post[0].community, "google")

    def test_story_that_makes_android_posts_only_there(self) -> None:
        title = "Samsung launches Android 17 support"
        items = [self.item(title, "9to5")]
        to_post, clusters = self.poll_routes(items)
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))
        self.assertGreaterEqual(to_post[0].score, 3.0)
        self.assertEqual(to_post[0].community, "android")
        self.assertIn("!android only", to_post[0].route_decision)

    def test_per_route_daily_cap(self) -> None:
        title = "Galaxy S27 Ultra leak shows a new camera"
        items = [self.item(title, "9to5"), self.item(title, "yahoo")]
        to_post, clusters = self.poll_routes(items, posted=self.brand_posts("samsung", 3))
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        self.assertIn("daily cap", clusters[0].route_decision)

    def test_dedupe_against_human_post_in_target_community(self) -> None:
        title = "Galaxy S27 Ultra leak shows a new camera"
        url = "https://example.com/samsung-leak"
        items = [
            self.item(title, "9to5", url=url),
            self.item(title, "yahoo", url=url + "/b"),
        ]
        human = self.record(title, post_id=42, url=poster.normalize_url(url))
        to_post, clusters = self.poll_routes(items, route_records={"samsung": [human]})
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        self.assertIn("already in !samsung", clusters[0].route_decision)

    def test_disabled_route_is_ignored(self) -> None:
        title = "Motorola leak shows a new Razr hinge"
        items = [self.item(title, "9to5"), self.item(title, "yahoo")]
        to_post, clusters = self.poll_routes(items)
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        self.assertTrue(
            "no matching route" in (clusters[0].route_decision or "")
            or "no brand route" in (clusters[0].route_decision or ""),
            self.explain(clusters, to_post),
        )

    def test_routes_enabled_false_makes_no_brand_posts(self) -> None:
        self.cfg["routes_enabled"] = False
        items = [
            self.item(IPHONE_20_PRO_SAMSUNG_DISPLAYS, "9to5"),
            self.item(IPHONE_20_PRO_SAMSUNG_DISPLAYS, "yahoo"),
        ]
        to_post, clusters = self.poll_routes(items)
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        self.assertTrue(all(c.skip == "not Android-related" for c in clusters),
                        self.explain(clusters, to_post))

    def test_comparison_stays_out_of_brand_routes(self) -> None:
        title = "Pixel 11 vs iPhone 20 camera leak"
        items = [self.item(title, "9to5")]
        to_post, clusters = self.poll_routes(items)
        android = [c for c in to_post if (c.community or "android") == "android"]
        brand = [c for c in to_post if (c.community or "android") != "android"]
        if clusters[0].score >= 3.0:
            self.assertEqual(len(android), 1, self.explain(clusters, to_post))
            self.assertEqual(brand, [])
        else:
            self.assertEqual(brand, [], self.explain(clusters, to_post))
            self.assertIn("ambiguous", clusters[0].route_decision)

    def test_stale_brand_story_is_not_routed(self) -> None:
        title = "Galaxy S27 Ultra leak shows a new camera"
        old = self.now - timedelta(hours=13)
        items = [
            self.item(title, "9to5", published=old),
            self.item(title, "yahoo", published=old),
        ]
        to_post, clusters = self.poll_routes(items)
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        self.assertIn("stale", clusters[0].route_decision)

    def test_brand_min_gap_from_state(self) -> None:
        title = "Galaxy S27 Ultra leak shows a new camera"
        items = [self.item(title, "9to5"), self.item(title, "yahoo")]
        recent = self.brand_posts("samsung", 1)
        recent[0]["posted_at"] = (self.now - timedelta(minutes=30)).isoformat()
        recent[0]["when"] = recent[0]["posted_at"]
        to_post, clusters = self.poll_routes(items, posted=recent)
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        self.assertIn("min gap", clusters[0].route_decision)

    def test_one_brand_post_per_community_per_poll(self) -> None:
        a = "Galaxy S27 Ultra leak shows a new camera"
        b = "One UI 9.5 leak shows a new lock screen"
        items = [
            self.item(a, "9to5"), self.item(a, "yahoo"),
            self.item(b, "9to5"), self.item(b, "yahoo"),
        ]
        to_post, clusters = self.poll_routes(items)
        samsung = [c for c in to_post if c.community == "samsung"]
        self.assertEqual(len(samsung), 1, self.explain(clusters, to_post))
        held = [c for c in clusters if c not in to_post and "one brand post" in (c.route_decision or "")]
        self.assertTrue(held, self.explain(clusters, to_post))

    def test_mixed_android_ios_story_does_not_route_to_apple(self) -> None:
        title = "Anthropic's device screening controversy extends to Claude's Android and iOS apps"
        self.assertFalse(poster.is_apple_only_story(title), title)
        to_post, clusters = self.poll_routes([self.item(title, "9to5")])
        self.assertFalse(any(c.community == "apple" for c in to_post),
                         self.explain(clusters, to_post))

    def test_googlebook_macos_dual_boot_is_not_apple_only(self) -> None:
        title = "You can now dual boot Googlebook OS and macOS"
        self.assertFalse(poster.is_apple_only_story(title), title)
        to_post, clusters = self.poll_routes([self.item(title, "9to5")])
        self.assertFalse(any(c.community == "apple" for c in to_post),
                         self.explain(clusters, to_post))

    def test_pixel_sale_is_excluded_from_googlepixel(self) -> None:
        title = "Google Pixel sale brings boosted trade-ins and 12 months of financing"
        it = self.item(title, "9to5")
        self.assertIn("deal", it.flags, title)
        to_post, clusters = self.poll_routes([it])
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        self.assertIn("excluded (deal)", clusters[0].route_decision)


class AppleSourceAndSamMobileTests(PosterTestCase):
    """9to5Mac and MacRumors feed only !apple. SamMobile corroborates !android."""

    def setUp(self) -> None:
        super().setUp()
        self.cfg["routes_enabled"] = True

    def poll_routes(self, items, posted=None, lemmy=None, route_records=None, now=None):
        now = now or self.now
        sim = poster.prepare(items, self.cfg)
        state = {"version": 2, "posted": posted or [], "first_seen": {}}
        return poster.decide(
            items, self.cfg, state, lemmy or [], now, sim,
            resolve_primary=False, route_records=route_records or {},
        )

    def src_item(self, source_id: str, title: str, url: str | None = None,
                 hours_ago: float = 4) -> poster.Item:
        src = next(s for s in self.cfg["sources"] if s["id"] == source_id)
        it = poster.make_item(
            src, title, url or f"https://example.com/{source_id}/{title[:24]}",
            self.now - timedelta(hours=hours_ago),
        )
        self.clf.classify(it)
        return it

    def test_apple_source_generic_headline_never_posts_to_android(self) -> None:
        title = "Google Messages adds a quieter spam folder"
        for source_id in ("9to5mac", "macrumors"):
            it = self.src_item(source_id, title, url=f"https://example.com/{source_id}/generic")
            self.assertFalse(it.relevant, source_id)
            self.assertFalse(poster.item_feeds_android(it), source_id)
            to_post, clusters = self.poll([it])
            self.assertEqual(to_post, [], self.explain(clusters, to_post))
            self.assertTrue(all(c.skip == "not Android-related" for c in clusters),
                            self.explain(clusters, to_post))
            to_post, clusters = self.poll_routes([it])
            self.assertEqual(to_post, [], self.explain(clusters, to_post))
            self.assertFalse(any(c.community in ("android", "apple", "google") for c in to_post),
                             self.explain(clusters, to_post))

    def test_apple_source_apple_only_headline_routes_to_apple(self) -> None:
        title = "New Apple Accounts in California now come with age checks"
        items = [
            self.src_item("9to5mac", title, url="https://9to5mac.com/apple-accounts/"),
            self.src_item("macrumors", title, url="https://www.macrumors.com/apple-accounts/"),
        ]
        self.assertTrue(all(i.apple_only and not i.relevant for i in items))
        to_post, clusters = self.poll_routes(items)
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))
        self.assertEqual(to_post[0].community, "apple")
        self.assertEqual(sorted(to_post[0].outlets), ["9to5", "macrumors"])

    def test_apple_source_mixed_headline_never_reaches_android(self) -> None:
        title = "Apple Music for Android gets a redesign"
        it = self.src_item("9to5mac", title, url="https://9to5mac.com/apple-music-android/")
        self.assertFalse(poster.is_apple_only_story(title), title)
        self.assertFalse(it.relevant, title)
        to_post, clusters = self.poll_routes([it])
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        android = [c for c in to_post if (c.community or "android") == "android"]
        self.assertEqual(android, [])

    def test_apple_source_does_not_corroborate_android_cluster(self) -> None:
        title = "Samsung launches Android 17 support"
        google = self.src_item("9to5google", title, url="https://9to5google.com/android-17/")
        mac = self.src_item("macrumors", title, url="https://www.macrumors.com/android-17/")
        self.assertTrue(google.relevant, title)
        self.assertFalse(mac.relevant, title)
        to_post, clusters = self.poll([google, mac])
        android_clusters = [c for c in clusters if any(i.source_id == "9to5google" for i in c.items)]
        self.assertEqual(len(android_clusters), 1, self.explain(clusters, to_post))
        cl = android_clusters[0]
        self.assertEqual(cl.outlets, ["9to5"], self.explain(clusters, to_post))
        self.assertFalse(any(i.source_id == "macrumors" for i in cl.items),
                         self.explain(clusters, to_post))
        mac_clusters = [c for c in clusters if any(i.source_id == "macrumors" for i in c.items)]
        self.assertEqual(len(mac_clusters), 1, self.explain(clusters, to_post))
        self.assertEqual(mac_clusters[0].skip, "not Android-related")

    def test_sammobile_clusters_with_other_outlets(self) -> None:
        title = "Samsung launches Android 17 support"
        items = [
            self.src_item("9to5google", title, url="https://9to5google.com/sammobile-cluster/"),
            self.src_item("sammobile", title, url="https://www.sammobile.com/sammobile-cluster/"),
        ]
        self.assertTrue(all(i.relevant for i in items), [i.relevant for i in items])
        to_post, clusters = self.poll(items)
        self.assertEqual(len(clusters), 1, self.explain(clusters, to_post))
        self.assertEqual(sorted(clusters[0].outlets), ["9to5", "sammobile"])
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))
        self.assertEqual(to_post[0].community or "android", "android")

    def test_sammobile_samsung_leak_can_route_to_samsung(self) -> None:
        title = "Galaxy S27 Ultra leak shows a new camera"
        items = [
            self.src_item("sammobile", title, url="https://www.sammobile.com/s27-leak/"),
            self.src_item("9to5google", title, url="https://9to5google.com/s27-leak/"),
        ]
        to_post, clusters = self.poll_routes(items)
        self.assertEqual(len(clusters), 1, self.explain(clusters, to_post))
        self.assertEqual(sorted(clusters[0].outlets), ["9to5", "sammobile"])
        self.assertLess(clusters[0].score, 3.0, self.explain(clusters, to_post))
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))
        self.assertEqual(to_post[0].community, "samsung")

    def test_widened_apple_only_from_android_outlet_routes_to_apple(self) -> None:
        title = "What Apple's iCloud link checks could mean for your security"
        items = [
            self.item(title, "9to5"),
            self.item(title, "yahoo"),
        ]
        self.assertTrue(all(poster.is_apple_only_story(i.title) for i in items))
        to_post, clusters = self.poll_routes(items)
        self.assertEqual(len(to_post), 1, self.explain(clusters, to_post))
        self.assertEqual(to_post[0].community, "apple")


META_MUSE = ("Meta's Muse AI read private Signal messages without permission, "
             "lawsuit claims")
HRV_PAIR = ("Galaxy Watch HRV readings drop after the One UI 9 Watch update",
            "Galaxy Watch HRV readings drop after the One UI 9 Watch update")
RAZR_PAIR = ("Motorola Razr Flex 27 case shows a redesigned hinge",
             "Motorola Razr Flex 27 case shows a redesigned hinge")
GMAIL_PAIR = ("Gmail settings on Android add a new inbox control",
              "Gmail settings on Android add a new inbox control")


class MetaPrivacyCapOverflowTests(PosterTestCase):
    """2026-12-31: Meta Muse / Signal (androidheadlines, privacy, score 6.0)
    queued behind the 8/24h rolling cap and went stale. Lower-ranked two-outlet
    stories posted via cap bypass. Reserved slots already accept a privacy
    flag; overflow did not, so a single-outlet privacy story scoring 5+ could
    not post once the cap was full. A cap bypass still yields to that story."""

    def setUp(self) -> None:
        super().setUp()
        sched = self.cfg["schedule"]
        self.cap = int(sched["rolling_cap_24h"])
        self.hard = self.cap + int(sched["big_overflow"])
        self.assertEqual((self.cap, self.hard), (8, 10))
        self.assertEqual(self.cfg["scoring"]["privacy_overflow_min_score"], 5.0)

    two_outlet = ScheduleTests.two_outlet

    def meta(self, hours: float = 4.5) -> poster.Item:
        return self.item(META_MUSE, "authority-media",
                         published=self.now - timedelta(hours=hours))

    def pair(self, titles: tuple[str, str], hours: float) -> list[poster.Item]:
        items = self.two_outlet(titles[0], ("authority-media", "androidheadlines"),
                                hours=hours)
        items[1].title = titles[1]
        return items

    def cluster_titled(self, clusters, title: str) -> poster.Cluster:
        hits = [c for c in clusters if any(i.title == title for i in c.items)]
        self.assertEqual(len(hits), 1, title)
        return hits[0]

    def test_meta_scores_six_with_privacy_and_lawsuit(self) -> None:
        cl = self.cluster([self.meta()])
        self.assertIn("privacy", cl.flags)
        self.assertAlmostEqual(cl.score, 6.0, places=2)
        self.assertEqual(cl.outlets, ["authority-media"])

    def test_privacy_score_five_can_take_a_reserved_slot(self) -> None:
        privacy = self.item("Android privacy feature limits ad tracking", "9to5",
                            published=self.now - timedelta(hours=4))
        cl = self.cluster([privacy])
        self.assertIn("privacy", cl.flags)
        self.assertAlmostEqual(cl.score, 5.0, places=2)
        to_post, clusters = self.poll([privacy], self.v2_posts(self.cap - 1))
        why = self.explain(clusters, to_post)
        self.assertEqual(len(to_post), 1, why)
        self.assertIn("reserved slot", to_post[0].decision)

    def test_single_outlet_privacy_score_six_overflows_the_rolling_cap(self) -> None:
        meta = self.meta()
        to_post, clusters = self.poll([meta], self.v2_posts(self.cap))
        why = self.explain(clusters, to_post)
        self.assertEqual(len(to_post), 1, why)
        self.assertEqual(to_post[0].items[0].title, META_MUSE, why)
        self.assertIn("privacy", to_post[0].flags)
        self.assertIn("cap bypass", to_post[0].decision)

        blocked, clusters = self.poll([self.meta()], self.v2_posts(self.hard))
        self.assertEqual(blocked, [], self.explain(clusters, blocked))
        self.assertIn(f"hard cap {self.hard}/24h", clusters[0].skip)

    def test_privacy_overflow_still_waits_out_the_min_gap(self) -> None:
        to_post, clusters = self.poll([self.meta()], self.v2_posts(self.cap, hours_ago=0.5))
        why = self.explain(clusters, to_post)
        self.assertEqual(to_post, [], why)
        self.assertIn("min gap", clusters[0].skip)

    def test_non_privacy_single_outlet_still_cannot_overflow(self) -> None:
        one = [self.item("Samsung launches Android 17 support", "9to5",
                         published=self.now - timedelta(hours=4))]
        to_post, clusters = self.poll(one, self.v2_posts(self.cap))
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        self.assertIn(f"rolling cap {self.cap}/24h", clusters[0].skip)

    def test_privacy_below_five_still_cannot_overflow(self) -> None:
        # One outlet (+2), privacy (+3), Gemini ai_feature (-2) = 3.0.
        privacy = self.item("Samsung privacy tool for Gemini", "samsung",
                            published=self.now - timedelta(hours=10))
        cl = self.cluster([privacy])
        self.assertIn("privacy", cl.flags)
        self.assertLess(cl.score, 5.0)
        to_post, clusters = self.poll([privacy], self.v2_posts(self.cap))
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        self.assertIn(f"rolling cap {self.cap}/24h", clusters[0].skip)

    def test_meta_posts_ahead_of_lower_ranked_cap_bypass_candidates(self) -> None:
        # Cap full, gap elapsed: Meta is queued only by the cap. HRV, Razr and
        # Gmail are two-outlet bypass candidates ranked below Meta.
        meta = self.meta(hours=4.5)
        hrv = self.pair(HRV_PAIR, hours=2)
        razr = self.pair(RAZR_PAIR, hours=2)
        gmail = self.pair(GMAIL_PAIR, hours=2)
        posted = self.v2_posts(self.cap)
        to_post, clusters = self.poll([meta] + hrv + razr + gmail, posted)
        why = self.explain(clusters, to_post)
        meta_cl = self.cluster_titled(clusters, META_MUSE)
        self.assertAlmostEqual(meta_cl.score, 6.0, places=2, msg=why)
        self.assertGreater(poster_rank(meta_cl, self.cfg, self.now),
                           poster_rank(self.cluster_titled(clusters, HRV_PAIR[0]),
                                       self.cfg, self.now), why)
        self.assertEqual(len(to_post), 1, why)
        self.assertEqual(to_post[0].items[0].title, META_MUSE, why)
        self.assertIn("privacy", to_post[0].flags)
        for title in (HRV_PAIR[0], RAZR_PAIR[0], GMAIL_PAIR[0]):
            held = self.cluster_titled(clusters, title)
            self.assertGreaterEqual(len(held.outlets), 2, why)
            self.assertGreaterEqual(held.score, 4.0, why)
            self.assertTrue((held.skip or "").startswith("queued"), why)
            self.assertIn("one ordinary post per poll", held.skip, why)
            self.assertNotIn("POST", held.decision or "", why)

    def test_gap_bypass_does_not_jump_meta_while_the_cap_is_full(self) -> None:
        meta = self.meta(hours=4.5)
        hrv = self.pair(HRV_PAIR, hours=2)
        posted = self.v2_posts(self.cap, hours_ago=0.5)
        to_post, clusters = self.poll([meta] + hrv, posted)
        why = self.explain(clusters, to_post)
        self.assertEqual(len(to_post), 1, why)
        self.assertEqual(to_post[0].items[0].title, META_MUSE, why)
        self.assertIn("bypass slot over", to_post[0].decision)
        held = self.cluster_titled(clusters, HRV_PAIR[0])
        self.assertIn("bypass slot went to higher-ranked", held.skip, why)

    def test_privacy_overflow_still_posts_to_android_when_routes_are_on(self) -> None:
        self.cfg["routes_enabled"] = True
        meta = self.meta()
        to_post, clusters = self.poll([meta], self.v2_posts(self.cap))
        why = self.explain(clusters, to_post)
        self.assertEqual(len(to_post), 1, why)
        self.assertEqual(to_post[0].community, "android", why)
        self.assertEqual(to_post[0].items[0].title, META_MUSE, why)


HRV_TITLE = ("Galaxy Watch reading incorrect HRV for some because of a "
             "confirmed bug, fix coming")
HRV_URL = ("https://9to5google.com/2026/12/30/"
           "galaxy-watch-reading-incorrect-hrv-for-some-because-of-a-confirmed-bug-fix-coming/")
QUANTUM_AA_TITLE = ("Not just Android 18: Google brings quantum-resistant "
                    "encryption to Android 12+ phones as well")
QUANTUM_AA_URL = ("https://www.androidauthority.com/"
                  "android-quantum-resistant-encryption-update-3750818/")
QUANTUM_9TO5_TITLE = ("Google is updating devices as far back as Android 12 "
                      "to improve security")
QUANTUM_9TO5_URL = ("https://9to5google.com/2026/12/30/"
                    "android-quantum-era-security-updates/")
QUANTUM_NEG_TITLE = "Google patches a critical Android 12 vulnerability"
QUANTUM_NEG_URL = "https://www.androidpolice.com/google-patches-android-12-vulnerability/"


class BrandAndroidDedupeTests(PosterTestCase):
    """2026-12-30: !android ignored our own brand-community posts, so the
    Galaxy Watch HRV link went to !samsung (50714604) and later to !android
    (50720003). Cap, gap, and topic fatigue still count !android only."""

    def setUp(self) -> None:
        super().setUp()
        self.cfg["routes_enabled"] = True

    def poll_routes(self, items, posted=None, lemmy=None, route_records=None, now=None):
        now = now or self.now
        sim = poster.prepare(items, self.cfg)
        state = {"version": 2, "posted": posted or [], "first_seen": {}}
        return poster.decide(
            items, self.cfg, state, lemmy or [], now, sim,
            resolve_primary=False, route_records=route_records or {},
        )

    def own_post(self, title: str, url: str, community: str, hours_ago: float = 2.5,
                 primary: list[str] | None = None) -> dict:
        when = self.now - timedelta(hours=hours_ago)
        norm = poster.normalize_url(url)
        strong, weak = poster.entities(title)
        return {
            "title": title,
            "url": url,
            "norm_url": norm,
            "cluster_urls": [norm],
            "toks": poster.tokens(title),
            "strong": sorted(strong),
            "weak": sorted(weak),
            "evs": sorted(poster.events(title)),
            "primary_links": list(primary or []),
            "posted_at": when.isoformat(),
            "when": when.isoformat(),
            "by": "AndroidNews(v2)",
            "source": "v2",
            "community": community,
        }

    def hrv_items(self, outlets: tuple[str, ...], hours: float = 4) -> list[poster.Item]:
        when = self.now - timedelta(hours=hours)
        return [self.item(HRV_TITLE, outlet, published=when, url=HRV_URL if i == 0
                          else f"{HRV_URL}?o={outlet}")
                for i, outlet in enumerate(outlets)]

    def test_brand_post_blocks_later_ordinary_android_repost(self) -> None:
        # Live path: first poll routes the single-outlet HRV story to !samsung.
        first, clusters = self.poll_routes(self.hrv_items(("9to5",)))
        self.assertEqual(len(first), 1, self.explain(clusters, first))
        self.assertEqual(first[0].community, "samsung")
        posted = [self.own_post(HRV_TITLE, HRV_URL, "samsung")]
        # Later two outlets clear the !android floor, but the story is not BIG.
        later = self.hrv_items(("9to5", "yahoo"))
        to_post, clusters = self.poll_routes(later, posted=posted)
        why = self.explain(clusters, to_post)
        android = [c for c in to_post if (c.community or "android") == "android"]
        self.assertEqual(android, [], why)
        self.assertTrue(any("duplicate url" in (c.skip or "") for c in clusters), why)

    def test_big_story_may_still_go_to_android_after_a_brand_post(self) -> None:
        posted = [self.own_post(HRV_TITLE, HRV_URL, "samsung")]
        items = self.hrv_items(("9to5", "yahoo", "androidheadlines"))
        to_post, clusters = self.poll_routes(items, posted=posted)
        why = self.explain(clusters, to_post)
        self.assertEqual(len(to_post), 1, why)
        self.assertTrue(to_post[0].big, why)
        self.assertEqual(to_post[0].community, "android", why)
        self.assertIn("already posted to !samsung", to_post[0].decision, why)
        self.assertIn("allowed on !android because big", to_post[0].decision, why)
        self.assertIn("already posted to !samsung", poster.describe(to_post[0]))

    def test_brand_posts_do_not_count_toward_android_cap_gap_or_fatigue(self) -> None:
        brand = self.own_post(HRV_TITLE, HRV_URL, "samsung", hours_ago=0.5)
        # Cap: 5 !android posts + 1 brand post. Slot 6 is still general; counting
        # the brand post would reach the reserved high-priority slots.
        posted = self.v2_posts(5) + [brand]
        low = self.item("Motorola launches a new handset", "motorola",
                        published=self.now - timedelta(hours=3))
        to_post, clusters = self.poll_routes([low], posted=posted)
        why = self.explain(clusters, to_post)
        self.assertEqual(len(to_post), 1, why)
        self.assertEqual(to_post[0].community, "android", why)
        self.assertNotIn("rolling cap", clusters[0].skip or "", why)

        # Gap: a brand post 30 min ago must not hold the !android ordinary gap.
        android_old = self.v2_posts(1, hours_ago=3)
        gap_items = [self.item("Samsung launches Android 17 support", "9to5",
                               published=self.now - timedelta(hours=4))]
        to_post, clusters = self.poll_routes(gap_items, posted=android_old + [brand])
        why = self.explain(clusters, to_post)
        self.assertEqual(len(to_post), 1, why)
        self.assertNotIn("min gap", clusters[0].skip or "", why)

        # Topic fatigue: a Galaxy brand post must not dock a later !android
        # Galaxy story. Fatigue only reads !android posts.
        galaxy = [self.item("Samsung launches Android 17 support", "9to5",
                            published=self.now - timedelta(hours=4))]
        to_post, clusters = self.poll_routes(galaxy, posted=[brand])
        why = self.explain(clusters, to_post)
        self.assertEqual(len(to_post), 1, why)
        self.assertFalse(any("topic_fatigue" in b for b in clusters[0].breakdown), why)

    def test_stale_brand_source_blocks_ordinary_android_link(self) -> None:
        official = "https://developer.android.com/blog/posts/the-first-beta-of-android-18"
        rec = self.own_post("Google rolling out Android 18 Beta 1 for Pixel",
                            "https://9to5google.com/2026/12/04/android-18-beta-1-pixel/",
                            "google", hours_ago=65, primary=[official])
        src = {"id": "android-developers", "name": "Android Developers Blog",
               "outlet": "google", "official": True, "role": "post", "priority": 3}
        official_item = poster.make_item(
            src, "The first beta of Android 18", official,
            self.now - timedelta(hours=70),
        )
        self.clf.classify(official_item)

        def citing(title: str, outlet: str, hours_ago: float) -> poster.Item:
            self._n += 1
            cite_src = {"id": f"{outlet}-{self._n}", "name": outlet, "outlet": outlet,
                        "official": False, "role": "corroborate", "priority": 1}
            body = f'<p>Details in <a href="{official}">the developer blog</a>.</p>'
            it = poster.make_item(cite_src, title, f"https://example.com/{outlet}/{self._n}",
                                  self.now - timedelta(hours=hours_ago), body)
            self.clf.classify(it)
            return it

        items = [
            citing("Android 18 Release Date and Beta Timeline for Pixel Phones",
                   "androidheadlines", 2.6),
            citing("Android 18 beta lands early: who gets it and what it brings",
                   "future", 1.3),
            official_item,
        ]
        to_post, clusters = self.poll_routes(items, posted=[rec])
        why = self.explain(clusters, to_post)
        self.assertEqual([c for c in to_post if (c.community or "android") == "android"],
                         [], why)
        self.assertTrue(any((c.skip or "").startswith("duplicate source") for c in clusters),
                        why)

    def test_reverse_global_guard_blocks_brand_route_after_android_post(self) -> None:
        posted = [self.own_post(HRV_TITLE, HRV_URL, "android")]
        # Score stays under the !android floor, so the cluster is a brand-route
        # candidate. The global guard must still see the !android post.
        to_post, clusters = self.poll_routes(self.hrv_items(("9to5",)), posted=posted)
        why = self.explain(clusters, to_post)
        self.assertEqual(to_post, [], why)
        self.assertTrue(
            any("duplicate" in ((c.skip or "") + (c.route_decision or ""))
                or "already posted" in (c.route_decision or "")
                for c in clusters),
            why,
        )


class BrandAttachedLinkDedupeTests(PlatformAndAttachCase):
    """attached_link_hit must see a brand-community post of the attached URL."""

    AA_TITLE = PrimaryOriginalAttachTests.AA_TITLE
    AA_URL = PrimaryOriginalAttachTests.AA_URL
    PA_TITLE = PrimaryOriginalAttachTests.PA_TITLE
    PA_URL = PrimaryOriginalAttachTests.PA_URL
    AH_TITLE = PrimaryOriginalAttachTests.AH_TITLE
    AH_URL = PrimaryOriginalAttachTests.AH_URL

    def test_attached_primary_url_already_on_a_brand_community_is_skipped(self) -> None:
        when = self.now - timedelta(hours=2)
        rec = {
            "title": self.AA_TITLE,
            "url": self.AA_URL,
            "norm_url": poster.normalize_url(self.AA_URL),
            "cluster_urls": [poster.normalize_url(self.AA_URL)],
            "toks": poster.tokens(self.AA_TITLE),
            "strong": [], "weak": [], "evs": [],
            "primary_links": [],
            "posted_at": when.isoformat(),
            "when": when.isoformat(),
            "by": "AndroidNews(v2)",
            "source": "v2",
            "community": "google",
        }
        items = [
            self.prim("androidauthority-news", self.AA_TITLE, self.AA_URL, hours_ago=11),
            self.prim("phonearena", self.PA_TITLE, self.PA_URL, hours_ago=6),
            self.prim("androidheadlines", self.AH_TITLE, self.AH_URL, hours_ago=4),
        ] + self.fillers()
        to_post, clusters = self.poll(items, posted=[rec])
        cl = next(c for c in clusters if any(i.source_id == "phonearena" for i in c.items))
        why = self.explain(clusters, to_post)
        self.assertNotIn(cl, to_post, why)
        self.assertIn("duplicate url", cl.skip or "", why)


class QuantumAndroid12DedupeTests(PosterTestCase):
    """2026-12-30: AA quantum-resistant / Android 12+ and 9to5 quantum-era
    slug were posted separately (50703237, 50712072)."""

    def quantum_items(self) -> list[poster.Item]:
        return [
            self.item(QUANTUM_AA_TITLE, "authority-media",
                      published=self.now - timedelta(hours=4), url=QUANTUM_AA_URL),
            self.item(QUANTUM_9TO5_TITLE, "9to5",
                      published=self.now - timedelta(hours=1), url=QUANTUM_9TO5_URL),
        ]

    def test_live_pair_misses_title_only_stems_without_the_slug_rule(self) -> None:
        self.assertEqual(poster.rare_stem_overlap(QUANTUM_AA_TITLE, QUANTUM_9TO5_TITLE),
                         set())
        self.assertLess(poster.title_jaccard(QUANTUM_AA_TITLE, QUANTUM_9TO5_TITLE), 0.5)
        self.assertTrue(poster.mentions_android_12(QUANTUM_AA_TITLE))
        self.assertTrue(poster.mentions_android_12(QUANTUM_9TO5_TITLE))
        self.assertTrue(poster.mentions_quantum_topic(QUANTUM_AA_TITLE, QUANTUM_AA_URL))
        self.assertFalse(poster.mentions_quantum_topic(QUANTUM_9TO5_TITLE, ""))
        self.assertTrue(poster.mentions_quantum_topic(QUANTUM_9TO5_TITLE, QUANTUM_9TO5_URL))
        self.assertTrue(poster.quantum_android12_same_story(
            QUANTUM_AA_TITLE, QUANTUM_AA_URL, QUANTUM_9TO5_TITLE, QUANTUM_9TO5_URL))
        self.assertIn("android12", poster.strong_entities(QUANTUM_AA_TITLE))
        self.assertIn("12", poster.tokens(QUANTUM_AA_TITLE))
        self.assertNotIn("12+", poster.tokens(QUANTUM_AA_TITLE))

    def test_live_pair_clusters_and_dedupes(self) -> None:
        items = self.quantum_items()
        sim = poster.prepare(items, self.cfg)
        clusters = poster.cluster_items(items, sim, self.cfg["clustering"])
        self.assertEqual(len(clusters), 1, [([it.title for it in cl.items]) for cl in clusters])

        rec = self.record(QUANTUM_AA_TITLE, by="AndroidNews", post_id=50703237,
                          url=QUANTUM_AA_URL)
        rec["url"] = QUANTUM_AA_URL
        rec["norm_url"] = poster.normalize_url(QUANTUM_AA_URL)
        rec["cluster_urls"] = [rec["norm_url"]]
        later = poster.Cluster(items=[items[1]])
        hit = poster.dedupe_hit(later, [rec], sim, 0.5, "we posted")
        self.assertIsNotNone(hit)
        self.assertIn("quantum android-12", hit)
        community = poster.community_hit(later, [rec], sim, 0.5, 0.8)
        self.assertIsNotNone(community)
        self.assertIn("quantum android-12", community)

        posted = [{
            **rec,
            "posted_at": (self.now - timedelta(hours=4)).isoformat(),
            "when": (self.now - timedelta(hours=4)).isoformat(),
            "source": "v2",
            "community": "android",
        }]
        to_post, clusters = self.poll([items[1]], posted=posted)
        self.assertEqual(to_post, [], self.explain(clusters, to_post))
        self.assertIn("quantum android-12", clusters[0].skip or "")

    def test_unrelated_android_12_security_headline_does_not_match(self) -> None:
        self.assertFalse(poster.quantum_android12_same_story(
            QUANTUM_AA_TITLE, QUANTUM_AA_URL, QUANTUM_NEG_TITLE, QUANTUM_NEG_URL))
        self.assertFalse(poster.quantum_android12_same_story(
            QUANTUM_9TO5_TITLE, QUANTUM_9TO5_URL, QUANTUM_NEG_TITLE, QUANTUM_NEG_URL))
        rec = self.record(QUANTUM_AA_TITLE, by="AndroidNews", post_id=50703237,
                          url=QUANTUM_AA_URL)
        rec["url"] = QUANTUM_AA_URL
        incoming = poster.Cluster(items=[
            self.item(QUANTUM_NEG_TITLE, "androidpolice",
                      published=self.now - timedelta(hours=3), url=QUANTUM_NEG_URL),
        ])
        sim = poster.prepare(incoming.items, self.cfg)
        self.assertIsNone(poster.dedupe_hit(incoming, [rec], sim, 0.5, "we posted"))
        items = self.quantum_items() + [
            self.item(QUANTUM_NEG_TITLE, "androidpolice",
                      published=self.now - timedelta(hours=2), url=QUANTUM_NEG_URL),
        ]
        sim = poster.prepare(items, self.cfg)
        clusters = poster.cluster_items(items, sim, self.cfg["clustering"])
        quantum = [c for c in clusters if any("quantum" in (i.url or "") for i in c.items)]
        neg = [c for c in clusters if any(i.title == QUANTUM_NEG_TITLE for i in c.items)]
        self.assertEqual(len(quantum), 1)
        self.assertEqual(len(neg), 1)
        self.assertIsNot(quantum[0], neg[0])
        self.assertFalse(any(i.title == QUANTUM_NEG_TITLE for i in quantum[0].items))


# ---------------------------------------------------------------------------
# 2026-12-31: time/duration words are not story stems
# ---------------------------------------------------------------------------

PIXEL_DATA_TILE_BUG = (
    "Months later, Google still hasn't killed Pixel's vanishing Mobile data tile bug"
)
PIXEL_SCROLLING_BUG = (
    "Pixel 11 users are still struggling with a scrolling bug that Google acknowledged months ago"
)
PIXEL_DATA_TILE_BUG_REWRITE = (
    "Google still hasn't fixed Pixel's vanishing Mobile data tile bug"
)


class TimeWordRareStemTests(PosterTestCase):
    """Live false dedupe: two different Pixel bug stories shared month+bug.
    month is 5+ characters, so the two-stem rule treated them as the same
    story. Time words are not story evidence."""

    def test_time_words_are_not_rare_stems(self) -> None:
        for word in ("month", "months", "year", "years", "day", "days",
                     "hour", "hours", "later", "ago", "still", "week"):
            self.assertEqual(poster.rare_stems(word), set(), word)

    def test_different_pixel_bug_headlines_do_not_match_on_month_and_bug(self) -> None:
        self.assertEqual(
            poster.rare_stem_overlap(PIXEL_DATA_TILE_BUG, PIXEL_SCROLLING_BUG),
            set(),
        )
        self.assertEqual(
            poster.rare_stem_overlap(PIXEL_SCROLLING_BUG, PIXEL_DATA_TILE_BUG),
            set(),
        )
        self.assertNotIn("month", poster.rare_stems(PIXEL_DATA_TILE_BUG))
        self.assertNotIn("later", poster.rare_stems(PIXEL_DATA_TILE_BUG))
        self.assertNotIn("ago", poster.rare_stems(PIXEL_SCROLLING_BUG))
        self.assertIn("bug", poster.rare_stems(PIXEL_DATA_TILE_BUG))
        self.assertIn("bug", poster.rare_stems(PIXEL_SCROLLING_BUG))

    def test_same_pixel_data_tile_bug_story_still_matches(self) -> None:
        shared = poster.rare_stem_overlap(
            PIXEL_DATA_TILE_BUG, PIXEL_DATA_TILE_BUG_REWRITE)
        self.assertIn("bug", shared)
        self.assertTrue(shared)
        self.assertNotIn("month", shared)
        self.assertNotIn("later", shared)

