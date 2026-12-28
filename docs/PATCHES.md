# lemdro.id local patches

Deviations from stock Lemmy 0.19.22, Photon v2.4.3, and the roles in this repository, as they run on the backend server (lemdroid-ovh). The Lemmy container is the fork image in section 0 (`ghcr.io/lemdro-id/lemmy:0.19.22-lemdroid-42f4491`). Photon is the `lemdro-id/photon` fork build in section 3 (`95ea9f3`, `photon-v2.4.3-lemdroid-95ea9f3`).

Last updated 28 December 2026. The server clock is UTC.

Check everything that lives on the server with `sudo lemdroid-patch-check` (read-only; exits non-zero if anything has drifted). Cloudflare-only items are documented here and are **not** installed, updated, or checked by Ansible or by that script. Change them in the Cloudflare dashboard or API.

The `lemmy` role pins the fork image in section 0. The `lemdroid_patches` role installs sections 1 and 2: the SQL and scripts, logrotate, the checker, and — only when `lemdroid_start_services` is true — the cron jobs, plus a one-shot apply of the now() fix. The Photon fork (section 3) is built by `ansible/scripts/build-photon.sh` and unpacked by the `photon` role; `ansible/roles/lemdroid_patches/photon/` keeps the 20 November 2026 hand-patch as a historical record. AndroidNews v2 and the Valnet feed-proxy Worker source (sections 4 and 5) are managed by the `androidnews` role.

Before any Lemmy upgrade, read sections 0, 1 and 2 and remove or refresh those hooks so they do not run against a new schema.

---

## 0. Lemmy 0.19.22 fork image (container, managed by the lemmy role)

- **What:** `/root/lemmy/docker-compose.yml` runs `ghcr.io/lemdro-id/lemmy:0.19.22-lemdroid-42f4491` (`linux/amd64`) instead of stock `dessalines/lemmy:0.19.22`. The image is built from [lemdro-id/lemmy](https://github.com/lemdro-id/lemmy) at `42f44914f9eb6df60d612ddfcc07a5a53e5d3ace` on top of upstream `0.19.22` (`12c347a8a1d9b18918d2fd960fdcfb94b0853e1b`). Source: [lemdro-id/lemmy PR #2](https://github.com/lemdro-id/lemmy/pull/2). The package is public on GHCR, so the host does not need a registry login. `box/frontends/docker-compose.yml` still runs stock `dessalines/lemmy-ui:0.19.22`.
- **Patches in the image:**
  1. `fetch_link_metadata` skips non-2xx HTTP responses, so Cloudflare 403 challenge pages cannot store `"Just a moment..."` as `embed_title`, `embed_description`, or `embed_video_url`. Callers already treat a failed fetch as missing metadata. Posts that already stored a challenge title are not rewritten.
  2. `r.community_aggregates_activity` and `r.site_aggregates_activity` use `now()::timestamp` instead of `'now'::timestamp` in `utils.sql`, plus migration `2026-12-27-180000_fix_aggregates_activity_now` so Lemmy reapplies schema `r` on the first start of this image. That is the same change as section 1. The patched `md5(prosrc)` values are unchanged, so `reapply-now-fix.sh` and `lemdroid-patch-check` keep treating the functions as patched.
- **Why:** Stock 0.19.22 stores challenge-page titles as link previews, and still ships the frozen `'now'::timestamp` bodies. The database hook in section 1 already patched the live functions; the fork makes both fixes part of the binary and schema that Lemmy itself applies.
- **Checker:** `lemdroid-patch-check` does not inspect the Docker image name. Confirm the running image with `docker compose images` in `/root/lemmy`. Section 1's function checksums still apply after this image recreates schema `r`.
- **Hook:** Keep the section 1 reapply cron. After this image starts, the migration recreates schema `r` from the patched `utils.sql`, so the hook should see `patched` and do nothing. If schema `r` is later recreated from unpatched stock SQL, the hook still restores `now()::timestamp`.
- **Undo:** Point `ansible/roles/lemmy/files/docker-compose.yml` back at `dessalines/lemmy:0.19.22` and redeploy the `lemmy` role. Rolling back is not only an image-tag change: this fork records migration `2026-12-27-180000_fix_aggregates_activity_now`, which stock 0.19.22 does not know about. Plan the Diesel migration table before starting the stock image. Link-preview titles already stored from challenge pages stay until those posts are edited or metadata is refetched.
- **Obsolete when:** Upstream Lemmy ships both fixes (or equivalent) and this instance moves back to a stock image.

## 1. Lemmy activity functions use now() instead of a frozen 'now' (database, on the server)

- **What:** `r.community_aggregates_activity(text)` and `r.site_aggregates_activity(text)` (owner `lemmy`). The only change is `'now'::timestamp` → `now()::timestamp` in eight places; types and casts are unchanged. The original and patched bodies are in `/usr/local/lib/lemdroid/now-fix/` (and in this repo under the role's `files/now-fix/`).
- **Why:** In plpgsql, `'now'::timestamp` is folded into the cached plan on the first call per database session, so Lemmy's pooled connections compute "active users" over windows anchored at whenever that connection first ran the job. That made `users_active_*` wrong (inflated, and sometimes day greater than week) and fought the active-zero cron in section 2. Confirmed 20 November 2026 with auto_explain: the old version froze at the first call's time; the patched one uses `now()`.
- **Applied:** 20 November 2026, 15:39 CET (Europe/Berlin).
- **Checksums** (`md5(prosrc)`):
  - community: original `93ae0ba6935c865ab791417ba06fdbd7` → patched `a60f33a66c248ded16263a07bb6a6016`
  - site: original `313d8fa49e71e75cc096708aa8f16ce6` → patched `fa67565ed015aafda650835f706a7387`
- **Reapply hook:** `/etc/cron.d/lemdroid-now-fix` (every 5 minutes, user `postgres`, flock) runs `/usr/local/lib/lemdroid/reapply-now-fix.sh`, logging to `/var/log/lemdroid-now-fix.log` (logrotate: `/etc/logrotate.d/lemdroid-now-fix`). If the body is already patched, it does nothing. If it matches the original checksum, it reapplies. Anything else writes a `!!!ALERT!!!` line to the log and syslog (tag `lemdroid-now-fix`), exits 2, and does not apply. `reapply-now-fix.sh status` is read-only.
- **When Lemmy reverts it:** Lemmy 0.19.21 and stock 0.19.22 re-create schema `r` only when there are pending migrations (an upgrade that ships one), not on a plain restart. Stock 0.19.22 ships no migrations and `replaceable_schema/utils.sql` is byte-identical to 0.19.21, so the 0.19.22 upgrade did not touch this patch. The fork image in section 0 ships migration `2026-12-27-180000_fix_aggregates_activity_now` and patched `utils.sql`, so the first start of that image recreates schema `r` with `now()::timestamp` already in place. The reapply hook stays: patched checksums match, so it no-ops; original checksums would still be reapplied. A container restart on 20 November 2026 at 15:45 CET kept the patch. A simulated revert at 15:46 CET was re-fixed by the cron at 15:50 CET.
- **Undo:**

      sudo rm /etc/cron.d/lemdroid-now-fix /etc/logrotate.d/lemdroid-now-fix
      sudo cp /root/backup-explore-fix-20261120/restore-orig.sql /tmp/ && sudo chmod 644 /tmp/restore-orig.sql
      sudo -u postgres psql -d lemmy -X -f /tmp/restore-orig.sql

  The restore script reads the `.orig.sql` files in `/usr/local/lib/lemdroid/now-fix`. Optionally then remove `/usr/local/lib/lemdroid/now-fix`, `reapply-now-fix.sh`, and the log. To stop Ansible putting them back, remove this role from the playbook.
- **Obsolete when:** Lemmy upstream stops using `'now'::timestamp` in these functions (check `utils.sql` of the new version; 1.0 rewrote this area, but as of 1.0 beta 3 the frozen-timestamp bug was still present). The fork image in section 0 already carries this SQL change; keep the hook until the instance can no longer recreate schema `r` from an unpatched body. After an upgrade the hook will ALERT if the body is unknown: compare, then either delete the hook or regenerate the `.patched.sql` files and checksums for the new body.

## 2. Hourly zeroing of stale community `users_active_*` (database and cron, on the server)

- **What:** `/etc/cron.d/lemdroid-explore-active-zero`, hourly at minute 17, user `postgres`, flock, runs `/usr/local/lib/lemdroid/zero-stale-active.sql` and logs to `/var/log/lemdroid-explore-active-zero.log`. It sets `users_active_{day,week,month,half_year}` to 0 for **local** communities only, and only where Lemmy's own definition (a non-bot post, comment, post vote, or comment vote in the window) finds nothing. It never writes a non-zero value. A run takes about 0.2 seconds.
- **Why:** Lemmy's scheduled job only updates communities that had activity, so quiet ones kept old counts forever (for example `!sony` showed 17 with no posts since April 2026) and floated up Explore's Top sorts.
- **Applied:** one-time run 20 November 2026, 14:56 CET (Europe/Berlin) (54 values across 24 communities); cron from 14:57 CET.
- **Backup:** `/root/backup-explore-fix-20261120/community_aggregates_active_before.csv` and `undo-explore-active.sql`.
- **Undo:**

      sudo rm /etc/cron.d/lemdroid-explore-active-zero /etc/logrotate.d/lemdroid-explore-active-zero /usr/local/lib/lemdroid/zero-stale-active.sql

  To restore the old values (optional, after removing the cron):

      sudo cp /root/backup-explore-fix-20261120/{community_aggregates_active_before.csv,undo-explore-active.sql} /tmp/
      sudo chmod 644 /tmp/community_aggregates_active_before.csv /tmp/undo-explore-active.sql
      sudo -u postgres psql -d lemmy -X -f /tmp/undo-explore-active.sql

- **Not covered:** remote communities keep stale counts. Active and Hot community sorts are still a `hot_rank = 0` tie (a Lemmy 0.19 bug).
- **Obsolete when:** Lemmy writes zeros for quiet communities itself (this was fixed in the 1.0 betas but not backported to 0.19). Remove the cron before any schema-changing upgrade. The script stops on error, so it will not write bad data, but it will log errors every hour until removed.

## 3. Photon fork: Explore default sort TopWeek and applicant email (static build on the server)

- **What:** `/srv/photon` is a static build of [lemdro-id/photon](https://github.com/lemdro-id/photon) at `95ea9f3ab089f010f09d8efc536740bf1c27675e` (`photon-v2.4.3-lemdroid-95ea9f3`), based on upstream Photon v2.4.3 (`6609371`). Source: [lemdro-id/photon PR #1](https://github.com/lemdro-id/photon/pull/1), merged into `upstream-v2.4.3` on 28 December 2026. Built with `ADAPTER=static`, `PUBLIC_INSTANCE_URL=lemdro.id` and `PUBLIC_DEFAULT_COMMUNITY_SORT=TopWeek`. Two source patches in the fork:
  1. Configurable Explore / Communities default sort (`PUBLIC_DEFAULT_COMMUNITY_SORT`). Unset, Photon still defaults to `TopDay`. The lemdro.id build sets `TopWeek`, which appears in `/_app/env.js` as `PUBLIC_DEFAULT_COMMUNITY_SORT:"TopWeek"`.
  2. Registration applications show the applicant email (`creator_local_user.email`) and a Verified / Unverified badge from `email_verified`.
- **Why:** With honest activity counts, TopWeek puts busy communities first. TopDay was dominated by stale or quiet ones; Active is broken on 0.19.21 (see the notes at the end of section 2). Showing applicant email and verification status lets admins spot unverified or alias accounts.
- **Where:** `/srv/photon` on lemdroid-ovh, served by frontends-nginx on 127.0.0.1:8089. Box nginx on 127.0.0.1:8088 proxies `lemdro.id` (browser UI), `p.lemdro.id`, `nu.lemdro.id` and `photon.lemdro.id` to that static build. Those four hostnames reach the box through Cloudflare Tunnel `lemdroid-ovh` (`31b26b72-69ab-47f8-9220-a7c7253d1f3f`, config v6). Deployed 28 December 2026.
- **Checker:** `lemdroid-patch-check` (`photon-topweek`) fetches `https://$h/_app/env.js` for `lemdro.id`, `p.lemdro.id`, `photon.lemdro.id` and `nu.lemdro.id`, requires HTTP 200 and a `javascript` content-type, and requires the body to contain `PUBLIC_DEFAULT_COMMUNITY_SORT:"TopWeek"`.
- **Build:** `ansible/scripts/build-photon.sh` clones the fork, checks out `95ea9f3`, and fails if `_app/env.js` lacks `PUBLIC_INSTANCE_URL:"lemdro.id"` or `PUBLIC_DEFAULT_COMMUNITY_SORT:"TopWeek"`. The `photon` role unpacks the tarball only when `/srv/photon` is empty.
- **Undo:** rebuild without `PUBLIC_DEFAULT_COMMUNITY_SORT=TopWeek` (Explore falls back to `TopDay`) or check out a different fork commit, then replace `/srv/photon`. Routing `p.` / `nu.` / `photon.` back to Worker `lemdroid-photon` would also need the deleted zone routes, the previous DNS records, and tunnel ingress restored in Cloudflare; the unrouted Worker script was left in the account as rollback of that old hosting.
- **Obsolete when:** upstream Photon ships `PUBLIC_DEFAULT_COMMUNITY_SORT` (or equivalent) and applicant email on registration applications, and this instance moves back to a stock build.
- **Historical (20 November 2026):** until 28 December 2026, TopWeek was a hand-patch of the stock static bundle (`|| "TopDay"` → `|| "TopWeek"`), which renamed chunk `5.CXr6ZXrI.js` to `5.CXr6ZXtw.js` and entry `app.BN6IQGoV.js` to `app.BN6IQGtw.js`. Bare `lemdro.id` served that build from `/srv/photon` (installed 20 November 2026, 15:00 CET). `p.`, `nu.` and `photon.` were Cloudflare Worker `lemdroid-photon` version `1f4c2b54-c99b-46d1-a4db-e44eb3bf06d3` (deployed 20 November 2026, 14:58 CET); previous Worker version `f8c14a68-15cb-48f6-9bce-b9cb2143c3dd`. The unified diff and `source-patch.sh` for that hand-patch remain in `ansible/roles/lemdroid_patches/photon/`. Backup of the pre-patch `/srv/photon`: `/root/backup-explore-fix-20261120/srv-photon-before.tgz`.

## 4. Valnet feed proxy for AndroidNews (Cloudflare Worker and bot config)

- **What:** Cloudflare Worker `androidnews-feed-proxy` (paths `/androidpolice` and `/xda` only, 10-minute cache), reached at `https://androidnews-feed-proxy.corvettecole.workers.dev/`. Source lives in this repo at `ansible/roles/androidnews/worker/feed-proxy.js`. Ansible does not deploy the Worker. AndroidNews v2's `config.yaml` points the androidpolice-news and xda-news URL fields at it.
- **Why:** Android Police and XDA (Valnet) drop every request from the server's egress IP, regardless of user agent.
- **Undo:** point those two `url` fields in `config.yaml` back at the sites (`https://www.androidpolice.com/feed/news/` and `https://www.xda-developers.com/feed/news/`) and delete the Worker in Cloudflare. The feeds will fail from this server again until Valnet unblocks the server's egress IP (test with a fetch of those feeds from the box) or the sources are dropped.

## 5. AndroidNews v2 (server cron; managed by the androidnews role)

- **What:** `/etc/cron.d/android-news-bot` runs `*/15 * * * * androidnews /opt/android-news-bot/v2/run.sh`. v1 files stay under `/opt/android-news-bot/` for rollback. This is now the `androidnews` role in this repository, not a local deviation. Live since 20 November 2026, 13:21 CET (Europe/Berlin).
- **Note:** on the server, `v2/run.sh` is currently owned by `androidnews`; the role installs it as `root:root`. The next playbook run of `androidnews` will correct the ownership. Only one version of the bot may ever run (double posts). The cron is installed only when `lemdroid_start_services` is true.

## 6. Cloudflare WAF custom rules (Cloudflare only; not managed here)

- **Signup-bot challenge:** a Managed Challenge on `POST /api/v3/user/register` that matches a known signup-bot fingerprint. Added 20 November 2026, 10:25 CET (Europe/Berlin). Obsolete when the bot stops or changes its fingerprint (watch firewall events and register POST volume).
- **Managed Challenge on `old.lemdro.id` and `l.lemdro.id`:** challenges all public traffic to mlmym and lemmy-ui. Added 13 November 2026 against bots that ran up a former host's bill. Obsolete when it is decided this is no longer needed (that host is gone; the current server absorbs the load).
- **Undo:** disable or delete the corresponding custom WAF rules in the Cloudflare dashboard for the lemdro.id zone. Ansible does not manage them.

## 7. Cloudflare config rules (Cloudflare only; not managed here)

- **Rocket Loader off** for `l.` and `a.`, because Rocket Loader breaks those UIs.
- **Relaxed security for lemmy.world:** an allowlisted address for lemmy.world is given a lower security level (and some features such as Rocket Loader are turned off) so its federation is not challenged. This is tied to that instance's current address: if lemmy.world changes IP, its federation may be challenged again.
- **Undo:** disable or delete the corresponding configuration rules in the Cloudflare dashboard. Ansible does not manage them.

## 8. Other static-frontend build patches (Cloudflare Workers, from the Fly retirement on 19 November 2026)

- `lemdroid-alexandrite`: Alexandrite revision 452a180 (live 0.8.20) plus an `adapter-static` patch to `svelte.config.js` so it can build as static files (upstream has no static adapter). Removed by any Alexandrite rebuild without that patch.
- `lemdroid-voyager`: stock Voyager 2.49.1 files plus `_config` with `customServers: ["lemdro.id"]` (normal config, listed for completeness).
- Both remaining frontend Workers have hand-written `_headers` (immutable `/_app` or `/assets`; no-cache for index, env, version, and the service worker).
- Photon is no longer a Worker: since 28 December 2026, `p.`, `nu.` and `photon.` are tunnel hosts served from `/srv/photon` (section 3). Worker `lemdroid-photon` remains in the Cloudflare account with no zone routes.
- None of the Worker builds, routes, or rules are managed by Ansible yet (a "Cloudflare as code" follow-up).

## 9. Server leftovers from the Fly retirement (not active; safe to delete when convenient)

- `/etc/wireguard/fly0.conf` (`wg-quick@fly0` is disabled; the Fly peer was deleted), plus copies under `/root/fly-retire-backup-20261119/`.
- Other backup folders on the server: `/root/fly-retire-backup-20261119/`, `/root/lemdroid-prep-backup`, `/root/lemdroid-setup-backup`, `/root/d13-backup`.

## Data notes (one-off database edits; nothing to undo automatically)

- 20 November 2026: `local_user` 11281 `email_verified` set false → true by hand (Lemmy 0.19 has no admin "mark verified"; the user proved control of the address via support@). `accepted_application` left as-is. Undo: `UPDATE local_user SET email_verified = false WHERE id = 11281;`
- 20 November 2026, 11:38–11:45 CET (Europe/Berlin): accounts from a signup bot were deleted (9,647 `local_user`/`person` rows and dependants). A dump is at `/root/backup-bp-cleanup-20261120/`.
- 20 November 2026, 14:56 CET: `users_active_*` zeroing (section 2); the CSV backup is listed there.
