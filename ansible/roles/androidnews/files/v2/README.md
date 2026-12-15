# AndroidNews v2 (lemdro.id !android)

This bot posts Android news headlines and links to `!android` throughout the day, as stories become important. It uses each original headline and link only, with no generated summaries (the same rule as v1).

v1 posted its 5/day cap right after the 00:00 PT reset, oldest candidates first. That meant it posted 1–2-day-old stories in one burst and then went quiet. See `replay.md`.

## What it does each poll (cron every 15 min)

1. **Fetch** 21 feeds (`config.yaml → sources`): official Google, Android Developers, Android Studio, LineageOS, Samsung Newsroom and the security bulletins, plus news outlets. Each source has:
   - `outlet`: the owner group. Same owner counts as one outlet: Android Police and XDA are both Valnet.
   - `role`: `post` (may be the linked source) or `corroborate` (only counts toward coverage).
2. **Classify** each article:
   - Relevance (the include regexes; Samsung Newsroom has its own mobile filter). **OEM PC filter (2026-12-09):** a headline that names an OEM (Samsung, Motorola, Lenovo, Xiaomi, OnePlus, Nothing, ...; `filters.oem_pc.oems`) and says laptop, notebook, PC, monitor or Windows is not Android, unless it also says Android, phone/smartphone, tablet, Chromebook or Wear OS, or names a phone model ("OnePlus 15"). Title only. Exceptions to the PC words: Gemini Notebook / NotebookLM / notebook app / notebook-style; "monitor" after heart rate, sleep, health, ... or used as a verb; "PC unlocking". "Tablet" counts as an Android signal only when it comes before the laptop/PC word, so "Motorola's Pantone partnership is expanding to Lenovo laptops, tablets, and desktop PCs" is dropped. The bypass never skips this: a cluster with no relevant item is dropped before any schedule check. TV hardware is Android (2026-12-15): NVIDIA Shield / Shield TV / Shield Pro, Chromecast, onn. 4K / Google TV boxes, alongside Android TV and Google TV (the Shield TV successor stories c201 and c205 were dropped as not Android-related); "shield" alone is an ordinary word and does not count. Nothing, CMF and Essential count as Android brands: CMF bare, "Nothing" and "Essential" only as the capitalised brand beside a product or company verb ("Nothing Ear", "Nothing announces", "Essential Space"), so the ordinary words do not match.
   - Keyword bonuses. `fine` counts only as a regulatory penalty (`fined`, `fines`, a currency amount plus `fine`, `antitrust fine`, `fine of/for/against`, `faces/issued/levied … fine`), not "works fine" or "fine-tune". Developer and Play policy phrases (`developer address|identity|verification`, `play store|console policy|requirements|rules`) and AI-training phrases (`AI training`, `opt out`, `data training`) are keywords. Those AI-training phrases are also privacy terms.
   - Penalty categories: deal, sponsored, how-to, opinion/first-person, listicle, roundup/poll, rumor, review, ai_feature. Privacy is a bonus.
3. **Cluster** the same story across feeds with layered matching. The time window is 6 h, or 36 h for layer 1.
   1. *Shared primary link.* Two articles that link the same official page (blog.google, developer.android.com, news.samsung.com, source.android.com, …), or where one article *is* the other's cited source, are the same story. A small headline-overlap floor guards against old background links.
   2. *Entity Jaccard.* Product lines and versions are extracted ("Galaxy Z Fold 8", "Razr Flex", "One UI 9.5", "Android 17 QPR2", model codes like S26 or Raptor27), plus named apps and services and numbers. Company names alone are ignored, and sharing only an app name counts half.
   3. *IDF-weighted headline cosine.* Headline filler is removed as stopwords, and a tiny stemmer plus a `synonyms` map are applied (e.g. "app verification" = "sideloading").
   - **Launch-day guard:** if two headlines share a product or version but share little else, they are *different* stories unless both are the same event type (release, announce, security, price, leak, kill, legal). Generic leftover words (`missing`, `important`, `part`) do not count as that leftover overlap. For example, "One UI 9.5 beta is rolling out" stays separate from "One UI 9.5 adds app lock", and a GrapheneOS Pixel 11 security story stays separate from a Pixel 11 delivery story that only shares "11" and "missing".
   - A deal headline and a news headline about the same phone get a penalty, so they don't merge.
4. **Score** each cluster:
   - 2.0 per independent outlet.
   - +2.0 if an official source is in it.
   - +1 per keyword class, max +2.
   - Framing penalties (deal, listicle, opinion, and the rest) come from the median article.
   - **Rumor (−2.5):** soft hedges (`could soon`, `reportedly`, `is working on`) apply only when every title in the cluster is a rumor. If any outlet reports the story as fact, a "Could Soon" headline does not penalize the cluster, and the story can still be big. Hard leak terms (`leak`/`leaks`/`leaked`, `rumor(ed)`, `unconfirmed`, `allegedly`, `teardown`, `renders`, `prototype`) apply when any title matches, so a second outlet covering the same leak without the word "leak" does not drop the −2.5. Matching is case-insensitive. `could be hiding`, `may debut` / `could debut` / `might debut` (up to two plain words may sit between, as in "could also debut"; the same hedge also stops the headline earning the debut +1 keyword), and `could face` (except legal "could face a ban/lawsuit/patent ruling") also count. `memory leak` and `data leak` do not. Bare `could`, `may`, and `might` do not (`could be banned`, `may get`). **Privacy (+3) and ai_feature (−2) still apply when any title matches.** Hardware screen phrases (`privacy display`, `privacy screen`, `privacy filter`, `privacy glass`, `privacy protector`, plurals included) do not count as the word privacy. A separate privacy term in the same title (GrapheneOS, end-to-end encryption, encrypted messaging, another `privacy`) still does. `privacy mode` / `privacy modes` are hardware phrases too. When any title in a cluster names `privacy display`, `privacy screen`, or `privacy mode`, the whole cluster gets no privacy +3 (2026-12-14). Explainer and how-to titles (starting `what's the difference`, `what is`, `how to`) do not contribute a privacy hit. `ai_feature` also matches "AI upgrade", "AI features", "AI agents", and "Galaxy AI" / "Moto AI"; bare "AI" and "AI training" do not. Gemini mentioned only as the competitor being displaced (ChatGPT vs Gemini) does not count.
   - −2.0 per recent post on the same product in the last 36 h (`topic_fatigue`, applied for up to two posts; big stories are exempt).
   - **Topic fatigue and reserved/overflow slots (Sleeper 2026-12-10).** Once `topic_fatigue` fired on a cluster, it needs `scoring.topic_fatigue_slot_min_score` (3.5) to take a reserved slot or an overflow (rolling-cap bypass) slot, even if it has a privacy flag. Scores are unchanged (the privacy boost still counts), and general slots and the min-gap bypass are unchanged.
   - **Solo-outlet penalty (−1).** An ordinary (non-BIG) cluster whose only news outlet is GSMArena (`scoring.solo_outlet_penalty`, outlet id `gsmarena`) loses 1.0 point. A second independent outlet drops the penalty. Official sources are not outlets, so official + GSMArena still counts as gsmarena-only. BIG clusters are exempt (and a single outlet cannot be BIG under the current thresholds).
   - **Google-platform bonus (+1, 2026-12-14).** A cluster with at most one independent outlet gets +1 when a primary outlet's own headline is about the Google platform (`scoring.google_platform_bonus`). Primary outlets are `primary_outlets.sources`: Android Authority, 9to5Google and the blog.google feeds (AP has no feed, so it is listed but matches nothing today). Google-platform means Android apps on other platforms ("run Android apps on a Mac"), Play policy, new Android OS features (an "Android 18 ... adds/gets/lets/support/feature/setting" headline) and Gemini app features. Deal, sponsored, how-to, listicle, roundup and opinion headlines, and headlines that name an accessory (case, charger, adapter, dock, earbuds, ...), never get it. Two or more independent outlets are already corroborated, so no bonus. It does not touch BIG, and it does not cancel penalties: "Gemini Live now lets you type and talk" gets +1 but the `ai_feature` -2 still keeps it at 1.0. "X is building / working on / testing Y" no longer counts as a rumor when the same title says you can try it now ("you can try it now", "available now", "rolling out now"); any other rumor term in the title still applies.
   - **Big** = 3 or more independent outlets and a score of 6 or more. Rumors and how-tos are never big. Deals and sponsored posts are never posted (`hard_exclude`), including `flash sale`, `cuts the price` / `cuts price`, `lowest price` / `lowest-ever price`, `20% off`, and `deal`/`deals`. Also `cheapest` / `at its cheapest`, `all-time low`, `new low` (not `new low-light`), and `$N off` (2026-12-14). A title framed as a deal does not earn the +1 `price` keyword. Word boundaries keep `ideal` and `dealing` from matching.
5. **Dedupe (48 h):**
   - By normalized URL (host + path) and by story similarity (title Jaccard 0.8 on !android, clustering similarity 0.5).
   - **Rare headline stems.** Generic Android-news words, company or product-line words (`galaxy`, `ultra`, `pixel`, `android`, `google`, `samsung`, `phone`, `app`, `update`, and the other product-line names), and weak leftovers (`important`, `missing`, `part`, `support`) are ignored, so an S26 Ultra deal does not match S27 Ultra news and two Pixel 11 headlines do not match on `11`+`important`. Two titles match when they share 3 or more rare stems, or 2 or more and at least one distinctive (non-hardware, non-numeric) stem is 5 or more characters (`developer`+`address`, `privat`+`cloud`, `trad`+`secret`, `11`+`hilight`). A bare model number plus a generic word is not enough. A match on exactly 3 shared stems also needs those stems to sit in the first 3 rare stems (the lead subject) of both headlines: "Google launches Nano Banana 3" is not the same story as "Gemini Notebook can now turn your notes into comics with Nano Banana 3". A number plus a generic hardware word (`camera`, `display`, `screen`, `battery`, `charg*`, `design`, `price`) is also not enough unless the titles share a brand family, so two Xiaomi 18 camera stories still match. Titles that name disjoint brand families (Xiaomi vs iPhone/Oppo) never rare-stem match.
   - **Version noise is not a subject (2026-12-15).** Bare numbers, version codes (`9.5`, `qpr3`, `dp2`) and release-stage words (`beta`, `alpha`, `canary`, `preview`, `stable`) say which build a headline is about, not which story. A rare-stem match made only of them holds only when one headline is a bare release headline with no rare stem of its own ("Google rolling out Android 18 Beta 1 for Pixel" still matches "Android 18 Beta 1 is available for Pixel phones months early"). AA's "Android 18 Beta 1 lays the groundwork for rival AI assistants ..." (c199) was dropped against "Android 18 Beta 1 makes it clearer which apps cannot see your precise location" (post 49952552) on `1`+`18`+`beta`; that no longer matches, while "Android 18 Could Make Location Permissions ..." still matches it on `18`+`location`. Idioms are weak stems too (`lays/laying the groundwork`, `paves the way`, `long-awaited`), so c199 does not match "Android 18 Beta 1 is laying the groundwork for AV2 video support" either.
   - **Human posts on the same new product (2026-12-15).** A cluster is skipped when a human !android post names the same product as anchor + one rare word ("Gemini agent", also "Gemini's new Agent") and was made no more than `clustering.human_entity_hours` (12) before the story's first article, or any time since (within the 48 h window). Anchors are product words (Gemini, Pixel, Galaxy, Android, YouTube, WhatsApp, Fitbit), not company names. The word must be a rare stem (not generic, weak, hardware or version noise), alphabetic, 4+ characters, in at most max(20, 4%) of the poll's articles, and not filler ("Pixel owners", "Pixel-style"); established names that recur in unrelated stories (Android Auto, Android Studio, Gemini Live, Gemini Nano, YouTube Music, ...) never count. Our own posts are not checked here. Bot post 49955994 ("Meet the new Gemini agent", blog.google, 13:45 PST 12-14) went up 89 min after human post 49952605 (9to5Google, 12:16 PST): the headlines shared only `agent` as a rare stem and their similarity was 0.2-0.4. The log line is `already in !android (post N): human post on gemini agent (time), '...' by ...`.
   - The stem check runs against `state-v2.json` and against every !android post from the last 48 h, human or bot.
   - **Stale source link (14 d memory, URL only).** `state-v2.json` keeps our own posts for `state_retain_hours` (336 h). A post that left the 48 h window still blocks a cluster whose chosen link equals one of the old post's `cluster_urls`, `norm_url` or `primary_links` (`duplicate source ...` in poster.log). That is how a fresh article that cites an official page from days ago (OFFICIAL_INDEX has no age limit) used to repost a story we had already covered (Android 18 Beta 1, post 49581909, Dec 7). No title or similarity matching past 48 h.
   - **New event on the same device is a follow-up.** The similarity check (0.5) is skipped for an earlier post when the cluster reports an event family the post did not (`price`, `launch` = release/announce, `kill`, `legal`, `security`; carried by at least a third of the cluster's headlines), they share none, and the earlier post was itself an event or a leak. `leak` is framing, not an event, so an S27 price/January-launch leak no longer dedupes against the earlier S27 Privacy Display leak (post 49390579, Dec 4). Same URL, title Jaccard, and rare stems still apply, and a plain earlier headline ("Introducing Gemini 4 Live") still dedupes its "rolls out" coverage. Clustering is unchanged.
   - **A rollout is not a duplicate of an earlier preview.** The similarity check is also skipped when the cluster is BIG or a headline says rollout, launch, or official, and the earlier post is a preview, leak, teardown, first look, or rumor, or is more than 24 h older than the cluster's first item. Token cosine at or above 0.6 still blocks a near-identical headline. Same URL, title Jaccard, and rare stems still apply. That is how the Android Auto redesign rollout (c160, Dec 11, sim 0.63, ent 1.00, tok 0.33) was swallowed by the Dec 9 APK-teardown first look (post 49704306, ~36 h earlier). "release" and "available" do not open this gate on their own. Clustering is unchanged.
6. **Schedule:**
   - Big stories post on this poll, any time of day, up to the hard cap of 10.
   - A single-outlet ordinary story waits 45 min so another outlet can pick it up. An ordinary story with 2 or more independent outlets posts on this poll. Ordinary stories then go to a queue that drains **one post at a time, best first**, with at least **90 min** between posts.
   - A story with **2 or more independent outlets and score ≥ 4** also **skips that 90 min gap**, whether or not the rolling cap is already full.
   - **A bypass never posts past a higher-ranked queued story.** When a story would post only through the gap or cap bypass, the best-ranked story held back by that gap or cap takes the slot instead (once the rolling cap is full, only a score ≥ 4 or privacy story can take it). The bypass story stays queued behind it. `poster.log` shows `bypass slot over cNNN` on the story that posted and `bypass slot went to higher-ranked cNNN` on the one that waited. Quiet hours, the hard cap, one ordinary post per poll and the link and duplicate checks still apply.
   - No ordinary posts 00:00–06:00 PT. Quiet hours still block that bypass.
   - Rolling cap of **8 per 24 h** (not reset at midnight). The last **2** of those 8 slots are reserved for stories with score ≥ 4 or a privacy flag.
   - After those 8 posts, the same 2-outlet score ≥ 4 stories may bypass the rolling cap, up to the hard cap of **10**. The hard cap and **one ordinary post per poll** still apply. A big story posted on this poll still blocks the ordinary post. Big stories themselves can still post more than once in a poll, up to the hard cap, including during quiet hours.
   - Stories go stale 12 h after their newest article (24 h for big stories).
   - **Fill mode is off** (`fill_after_hours: 0`). Quiet days stay quiet.
7. **Link choice:**
   - **A major outlet's article first (2026-12-15).** When the cluster has a clean (unpenalised) article from a `role: post`, non-official source with priority 2 or more (9to5Google, Android Authority, Android Police, The Verge, Ars Technica), it is linked instead of the official post or a cited primary page (`link_choice`; `prefer_outlet_over_official: false` restores the old order). blog.google posts have an all-time median score of 3.5 (n=6), and the LineageOS wiki link scored 7 vs 29 for 9to5Google's article on the same story. `poster.log` shows `link: outlet article <source> preferred over the official page` (or `cited primary page`). The official page is used only when no such article is in the cluster:
   - First, the official post, preferring the one most cited by the outlets in the cluster. This includes an official-feed post that outlets link to.
   - Then a primary page cited by 2 or more outlets, if its title can be read. **Page-template titles are never posted (2026-12-15).** A scraped title is rejected when it is a page template: it starts with "Info about", ends in "| ... Wiki", or is a bare one-word codename. LineageOS device pages (`wiki.lineageos.org/devices/<codename>`) only have a template <title> ("Info about RPDuo | LineageOS Wiki"), so their headline is built from the page's h1 and its "Current version" row: "LineageOS 24.0 (Android 17) now officially supports the Retroid Pocket Duo". If that can't be built, the cited page is skipped and the cluster falls back to its earliest clean article; with none, it is dropped and the `dropped:` line says "no postable link (only corroborating sources; cited page <url> has no usable title)". Post 49952553 went out with the raw title on 2026-12-14 12:15 PST.
   - Otherwise, the most "central" clean headline from a preferred outlet, earliest first.
   - **Primary original (2026-12-14).** A cluster with 2 or more independent outlets in which every item is `role: corroborate` (so there is no postable link) may link a primary outlet's original that did not join the cluster (`primary_attach`). The candidate must be a `role: post`, relevant, non-deal item from `primary_outlets.sources`, published from 36 h before the cluster's first article to 6 h after its last, and share at least 4 distinctive words with ONE cluster article. Words come from the headline and the URL slug (`android-18-sbc-dual-channel-bluetooth-audio` gives sbc, dual, channel, bluetooth, audio). Distinctive means not a bare number and in at most max(20, 4% of the poll's articles) articles, so android, pixel, galaxy, beta and version numbers never count. Words are never pooled across articles, so two stories in one cluster cannot add up to a match. An outlet original beats an official one (blog.google is a primary-outlet source), then most shared words wins, earliest on ties. Only the link and headline change; score, outlet count and BIG are untouched. The attached link goes through the same duplicate checks as any link (our own posts and !android), and `poster.log` shows `link: primary original ...` under the post.

Every poll logs each cluster's score breakdown and why it was posted, queued, or skipped. **Every considered cluster that is neither posted nor held (queued, dwelling) gets exactly one line under `dropped:` (2026-12-14)**: `[cluster] score outlets | reason | headline (+N more)`. That covers single-outlet stories under the 3.0 floor (with the score breakdown in brackets, so the penalty that sank it is visible), not-Android-related drops, hard excludes, stale, no postable link, and dedupe hits. BIG clusters still appear in `considered:` with the full breakdown, and `-v` shows every cluster. A cluster is logged once, not on every poll: live runs keep `drops-seen.json` beside `state-v2.json` (drop key = the cluster's article URLs plus the kind of reason; entries are forgotten after 72 h). A new article joining the cluster, or a different reason, logs it again. Dry runs have no memory and print every drop. If the file is missing or unreadable the worst case is one repeated batch. Volume: about 0.6 lines (100 bytes) per run on average over the 168 h replay, and about 140 lines (22 KB) in the busiest recent 24 h; the first run after the change logs the current backlog once.
## Files

This document is the README for Ansible role `androidnews` in `lemdro-id/infrastructure` (`ansible/roles/androidnews`) and is also installed at `/opt/android-news-bot/v2/README.md`.

| path | what |
|---|---|
| `files/poster.py`, `files/config.yaml`, `files/run.sh`, `files/README.md` | v1, still installed under `/opt/android-news-bot/` for rollback. Uses the stdlib plus PyYAML and python-dateutil. |
| `files/v2/poster.py`, `files/v2/config.yaml`, `files/v2/run.sh`, `files/v2/README.md` | v2, installed under `/opt/android-news-bot/v2/`. Same Python dependencies as v1; no new packages. |
| `files/v2/test_poster.py` | Unit tests. Kept in git. The role copies an explicit file list (`poster.py`, `config.yaml`, `README.md`), so this file is not installed on the server. |
| `files/android-news-bot.cron` | `*/15` job pointing at `/opt/android-news-bot/v2/run.sh`. |
| `tasks/main.yml` | Creates the user and directories, installs v1 and v2, writes the password from the vault to `/opt/android-news-bot/.password`, and installs cron only when `lemdroid_start_services` is true. |
| `tools/replay.py` | Simulation and replay against cached or live feeds and the Lemmy API. It never posts. `--embed` adds an optional embedding-model comparison and needs `fastembed`; it is not a dependency of the bot. |
| `docs/replay.md` | Report: v1 measured from the server log versus v2 simulated, the cluster list, embedding side-by-side and feed health. |

## Usage

```bash
python3 poster.py                 # dry run (default): prints decisions, writes nothing
python3 poster.py -v              # dry run, every cluster with its score and join reasons
python3 -m unittest test_poster.py -v   # unit tests (not installed on the server)
python3 replay.py --hours 48 --poll 15 --offline        # re-run the simulation on feeds-live/
ANDROIDNEWS_PASSWORD=... python3 poster.py --post        # real posting (needs the env var; never printed)
```

## Deploy (Ansible role `androidnews`)

This role installs v1 under `/opt/android-news-bot/` (left in place for rollback) and v2 under `/opt/android-news-bot/v2/`, and points `/etc/cron.d/android-news-bot` at v2:

```
*/15 * * * * androidnews /opt/android-news-bot/v2/run.sh
```

`files/v2/run.sh` follows v1's wrapper: it `cd`s to `/opt/android-news-bot/v2`, takes a flock on `/opt/android-news-bot/v2/.lock`, reads `/opt/android-news-bot/.password` into `ANDROIDNEWS_PASSWORD` (never echoed), runs `poster.py --post`, and appends output to `/opt/android-news-bot/v2/poster.log`. The password file is created from the Ansible vault (`vault_androidnews_password`) and is never in git.

v2 has been live on lemdroid-ovh since 2026-11-20 13:21 CET (Europe/Berlin), with `fill_after_hours: 0`. Applying the role with `lemdroid_start_services=true` should match that layout. The cron job is installed only when that flag is set, so v1 and v2 never run together (that would double-post).

v2 starts with an empty `state-v2.json` (mode 600). That is safe: it reads AndroidNews's last 48 h of !android posts, so v1's posts count toward the rolling cap and the dedupe.

Watch `v2/poster.log`. A poll takes about 7–10 s; most of that is fetching feeds.

## Roll back to v1

1. In `/etc/cron.d/android-news-bot`, restore the v1 line and remove the v2 line:

```
*/30 * * * * androidnews /opt/android-news-bot/run.sh
```

   On lemdroid-ovh a pre-cutover copy was also saved as `/root/android-news-bot.cron.bak-20261120`.

2. That's all. v1's `poster.py`, `config.yaml`, `state.json` and `run.sh` are left untouched by a v2 deploy.

   v1 doesn't read Lemmy for its cap. On the day of the rollback it may post up to 5 more, but its URL dedupe against !android stops reposts.

## Feeds checked 2026-11-27 and 2026-11-28

Live audit of the Google and Android Developers feeds, plus additions:

| source | result |
|---|---|
| `keyword-android` | Canonical `https://blog.google/products-and-platforms/platforms/android/rss/` returns 200. Newest item is still 18 Nov 2026 17:00 UTC (The Gemini app on lower-memory Android devices). Broader blog.google feeds have newer posts, but they are Search/Photos/Workspace, not Android. `stale_hours` is 336 (14 days). |
| `keyword-devices` | `https://blog.google/products-and-platforms/devices/rss/` returned 200 with no redirect. Unchanged. `stale_hours` stays 336. |
| `android-developers` | Canonical `https://developer.android.com/static/blog/atom.xml` returns 200. Newest *published* entry is 2026-11-19T00:00:00Z (18 Nov 16:00 PST). Feed-level `<updated>` of 27 Nov is a document touch, not a new post. `stale_hours` is 336. |
| `android-studio` | Added `https://androidstudio.googleblog.com/feeds/posts/default` (official). Fetch on 28 Nov 2026 returned items newer than 18 Nov; newest was Android Studio Stingray 1 Canary 4 (26 Nov 20:54 PST). Canary titles are excluded via `require_pattern`; stable, RC, and patch posts can still post. |
| `lineageos` | Added `https://lineageos.org/feed.xml` as an official source with `stale_hours: 2160` (90 days). This is a proposal: set `enabled: false`, or drop the source. |

## Tuning notes

- The over-merge and under-merge knobs are in `clustering`:
  - `threshold` (0.42)
  - `tok_min` (0.18)
  - `tok_alone` (0.55)
  - `resid_min` (0.12), `guard_tok_max` (0.5)
  - `event_bonus`
  - `lead_merge` (true): a second pass re-joins split clusters. Both headlines must lead with the same specific product or app, never a company or product line (Samsung, Apple, Google, Android Auto, Galaxy*, Pixel, One UI, Gemini, ...). They must also share 2+ key nouns of 4+ characters, not counting the lead, filler, versions or model numbers.
    - Pairs never merge across different model numbers, when either cluster's median framing is deal, opinion or listicle, or when the same-product/different-story guard fires.
    - A merged cluster is BIG only if one of its parts already had 2+ outlets or scored 6 or more on its own.
    - Set `false` to turn the pass off.
- Re-run `replay.py` after changes and read the cluster list in `replay.md`.
- Add `synonyms` when outlets word the same topic differently.
- Embedding comparison (bge-small, cosine 0.84) on 328 articles: 83 same-story pairs layered, 74 by embedding, 59 shared.
  - Embeddings mostly add deal-to-deal merges, which don't matter because deals are excluded, and catch a few rewordings.
  - The layered matcher catches link-based merges that embeddings miss.
  - Embeddings are not needed for the bot.
