# lemdroid_patches

Records and installs the local band-aid patches that run on the backend server (lemdroid-ovh) until upstream Lemmy or Photon fixes land. The full inventory, including Cloudflare items this role does **not** manage, is [docs/PATCHES.md](../../../docs/PATCHES.md).

The Lemmy container image is the 0.19.22 fork pinned by the `lemmy` role (`ghcr.io/lemdro-id/lemmy:0.19.22-lemdroid-42f4491`). That image already ships the `now()::timestamp` bodies, so after it recreates schema `r` this role's reapply hook should see the patched checksums and no-op. Keep the hook: `reapply-now-fix.sh` and `lemdroid-patch-check` still key off those `md5(prosrc)` values, and neither inspects the Docker image name.

Photon is the `lemdro-id/photon` fork build in `/srv/photon` (`95ea9f3`, `photon-v2.4.3-lemdroid-95ea9f3`), served by box nginx for `lemdro.id`, `p.`, `nu.` and `photon.`. Explore TopWeek is `PUBLIC_DEFAULT_COMMUNITY_SORT:"TopWeek"` in `/_app/env.js`. This role installs the checker for that setting. The `photon/` directory keeps the 20 November 2026 hand-patched bundle as a historical record.

## What this role installs

| path | what |
|---|---|
| `files/now-fix/*.sql` | Original and patched bodies of `r.community_aggregates_activity` and `r.site_aggregates_activity` (`'now'::timestamp` → `now()::timestamp`). Installed under `/usr/local/lib/lemdroid/now-fix/`. |
| `files/reapply-now-fix.sh` | Idempotent hook: no-op if already patched, reapplies if the body matches the original checksum, alerts and does nothing if a Lemmy upgrade changed the body. |
| `files/zero-stale-active.sql` | Hourly job: sets `users_active_*` to 0 for local communities with no activity in the window. Never writes a non-zero value. |
| `files/lemdroid-patch-check` | Read-only checker (`/usr/local/bin/lemdroid-patch-check`). Check `photon-topweek` fetches `/_app/env.js` on all four Photon hosts and requires `PUBLIC_DEFAULT_COMMUNITY_SORT:"TopWeek"`. |
| `files/*.cron`, `files/*.logrotate` | Cron and logrotate for the two jobs. |
| `docs/PATCHES.md` (repo root) | Copied to `/usr/local/lib/lemdroid/PATCHES.md`. |
| `photon/` | Historical 20 November 2026 Explore TopWeek unified diff and `source-patch.sh`. **Not deployed** by this role. Current builds use the fork. |

Scripts, SQL, logrotate, log files and the checker are always installed. The cron jobs, and a one-shot run of `reapply-now-fix.sh`, happen only when `lemdroid_start_services` is true — the same guard the `androidnews` role uses, so a configuration-only playbook run cannot start these jobs.

## Undo and when this becomes obsolete

- **now() fix:** remove the cron and logrotate, restore the original function bodies from `/root/backup-explore-fix-20261120/restore-orig.sql` (or the `.orig.sql` files). Drop or refresh the hook after a Lemmy upgrade; 1.0 rewrote this area, but as of 1.0 beta 3 the frozen-timestamp bug was still present.
- **Active-zero cron:** remove the cron, logrotate and SQL. Lemmy 1.0 already writes zeros for quiet communities, so this job can go once the server is on 1.0. Remove it before any schema-changing upgrade.
- **Photon TopWeek:** rebuild with `ansible/scripts/build-photon.sh` from `lemdro-id/photon` at `95ea9f3` (or a later fork commit that still honours `PUBLIC_DEFAULT_COMMUNITY_SORT`) and deploy the tarball to `/srv/photon`. A rebuild that omits `PUBLIC_DEFAULT_COMMUNITY_SORT=TopWeek` falls back to Photon's `TopDay` default. The 20 November 2026 `/srv/photon` tarball and the unrouted `lemdroid-photon` Worker script are historical rollback artifacts for the old hand-patch and Worker hosting, not the current undo path.

Cloudflare WAF and config rules, remaining Worker deployments (Voyager, Alexandrite, AndroidNews feed proxy, status page), and tunnel DNS/ingress are documented in `docs/PATCHES.md` and `docs/architecture.md` only. This role does not manage them.
