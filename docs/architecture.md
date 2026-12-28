# lemdro.id architecture (as of 2026-12-28)

Fly.io was retired on 2026-11-19; the old configs are in git history. Photon hostnames `p.`, `nu.` and `photon.` moved from Cloudflare Worker `lemdroid-photon` onto the backend server on 2026-12-28.

Everything now runs on one backend server behind Cloudflare.

## Overview
```
User / fediverse ──► Cloudflare (zone lemdro.id, Free plan)
   │
   ├─ m. / a. / alexandrite.lemdro.id
   │     └─► Cloudflare Workers static assets (Voyager, Alexandrite). No origin; DNS is proxied AAAA 100::
   │
   └─ lemdro.id / l. / old. / p. / nu. / photon.lemdro.id
         └─► Cloudflare Tunnel `lemdroid-ovh` (outbound-only cloudflared on the server)
               └─► Backend server (OVH, Debian 13)
                     ├─ nginx (Docker, host network, 127.0.0.1:8088)       box/frontends/nginx.conf
                     │    ├─ lemdro.id: /api, /pictrs, /feeds, nodeinfo, .well-known,
                     │    │   /(u|c)/:name/inbox, ActivityPub Accept and every non-GET ──► Lemmy 127.0.0.1:8080
                     │    │   browser GET/HEAD /inbox and everything else ──► Photon (/srv/photon, 127.0.0.1:8089)
                     │    ├─ p. / nu. / photon.lemdro.id ──► Photon (/srv/photon, 127.0.0.1:8089)
                     │    ├─ l.lemdro.id   ──► lemmy-ui 127.0.0.1:1234 (/api → Lemmy)
                     │    └─ old.lemdro.id ──► mlmym 127.0.0.1:8081
                     ├─ Lemmy 0.19.22 fork (Docker Compose, host network, 127.0.0.1:8080)
                     ├─ pict-rs 0.5 (Docker Compose, 127.0.0.1:8180) ──► Backblaze B2
                     └─ PostgreSQL 16 (native; lemmy + pictrs DBs)
```

## Cloudflare
- **DNS:** `lemdro.id`, `l.`, `old.`, `p.`, `nu.` and `photon.` are proxied CNAMEs to the tunnel (`31b26b72-69ab-47f8-9220-a7c7253d1f3f.cfargotunnel.com`).
  The remaining Worker hosts are proxied `AAAA 100::`; `a.` is a CNAME to `alexandrite.`.
  `staging.lemdro.id` is separate (outside this setup).
- **Tunnel `lemdroid-ovh`:** remotely managed (id `31b26b72-69ab-47f8-9220-a7c7253d1f3f`, config version 6 as of 2026-12-28). Ingress: `lemdro.id`, `l.lemdro.id`, `old.lemdro.id`, `p.lemdro.id`, `nu.lemdro.id` and `photon.lemdro.id` go to `http://127.0.0.1:8088`; everything else gets 404.
  The server runs it as systemd unit `cloudflared-lemdroid` (`box/frontends/cloudflared-lemdroid.service`, metrics on
  `127.0.0.1:20241`). The token lives only on the server in a root-only file. There are no inbound firewall openings.
- **Workers (static assets only, no script, free):** `lemdroid-voyager` (m.), `lemdroid-alexandrite` (a., alexandrite.).
  Each is attached by zone routes `host/*`. SPA fallback, `_headers` for caching.
  Worker `lemdroid-photon` is still in the account with **no** zone routes (rollback of the old `p.` / `nu.` / `photon.` hosting). Those three hostnames are tunnel hosts as of 2026-12-28.
- **Security:** a custom WAF rule puts a Managed Challenge on `old.` and `l.`; another challenges a known signup-bot
  fingerprint on `/api/v3/user/register`. Config rules: Rocket Loader off for l./a.; relaxed security for lemmy.world's
  current address. SSL Full (strict) applies to the Worker hosts; tunnel hosts need no origin certificate.
  These Cloudflare rules are documented in [PATCHES.md](PATCHES.md) and are not managed from this repo.
- **Real client IP:** Cloudflare sends `CF-Connecting-IP`; box nginx trusts it from loopback (cloudflared) and passes
  `X-Forwarded-For`/`X-Real-IP` to Lemmy, which rate-limits per client. mlmym talks to `lemdro.id` itself, so all
  old. users share one rate-limit bucket. Photon on `p.` / `nu.` / `photon.` is a static SPA; API calls go to `lemdro.id` (`PUBLIC_INSTANCE_URL`).

## Backend server (not yet fully managed in this repo)
- Debian 13, 16 threads, 31 GB RAM. Frontends compose project: `box/frontends/` (nginx, lemmy-ui, mlmym; images pinned by digest).
- **Photon:** `lemdro-id/photon` fork `95ea9f3` (`photon-v2.4.3-lemdroid-95ea9f3`) static build in `/srv/photon`, from `ansible/scripts/build-photon.sh`. Explore default sort is TopWeek (`PUBLIC_DEFAULT_COMMUNITY_SORT` in `/_app/env.js`). See [PATCHES.md](PATCHES.md) section 3.
- **Lemmy 0.19.22 fork** (`ghcr.io/lemdro-id/lemmy:0.19.22-lemdroid-42f4491`) via Docker Compose (host networking), bound to `127.0.0.1:8080` only. Its `config.hjson` (secrets) isn't stored here. The two source patches in that image are listed in [PATCHES.md](PATCHES.md).
- **pict-rs 0.5** via Docker Compose (`pictrs/`), `127.0.0.1:8180`; Lemmy proxies `/pictrs` to it. Metadata in the `pictrs` database, media in Backblaze B2.
- **PostgreSQL 16** (native), local only.
- Federation: inbound comes through the tunnel at `/inbox`; outbound leaves from the server directly.

## Backups
- PostgreSQL: a nightly logical `pg_dump` of `lemmy` and `pictrs` (9 PM Pacific), pulled to an off-site server (operator-run). That server's own backups are copied offsite weekly.
- pict-rs media: Backblaze B2.

## Not yet captured here (roadmap)
1. Server configuration as code (OS, Postgres, Lemmy compose, cloudflared, nftables), likely via Ansible.
2. Cloudflare as code (DNS, tunnel ingress, Worker routes, WAF/config rules) and the Worker asset build scripts.
3. CI: config validation and a drift report.
4. Per-PR staging.
