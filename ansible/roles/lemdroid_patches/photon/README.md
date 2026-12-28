# Photon Explore default sort (historical hand-patch, 20 November 2026)

These files record the **20 November 2026** hand-patch of the stock Photon v2.4.3 static build. They are **not** the current production method. Ansible does **not** deploy them.

As of **28 December 2026**, `/srv/photon` on lemdroid-ovh is the `lemdro-id/photon` fork build `95ea9f3` (`photon-v2.4.3-lemdroid-95ea9f3`). Explore defaults to TopWeek through `PUBLIC_DEFAULT_COMMUNITY_SORT=TopWeek` in `/_app/env.js`. The same build is served for `lemdro.id`, `p.lemdro.id`, `nu.lemdro.id` and `photon.lemdro.id` through the Cloudflare Tunnel. See [docs/PATCHES.md](../../../../docs/PATCHES.md) section 3 and `ansible/scripts/build-photon.sh`.

## Live state on 20 November 2026, 14:58–15:00 CET (Europe/Berlin)

- Cloudflare Worker `lemdroid-photon` (routes `p.`, `photon.`, `nu.lemdro.id`), version `1f4c2b54-c99b-46d1-a4db-e44eb3bf06d3`. Previous version, for rollback at that time: `f8c14a68-15cb-48f6-9bce-b9cb2143c3dd` (redeploy at 100%). Those Worker routes were deleted on 28 December 2026; the unrouted Worker script remains in Cloudflare as rollback of the old static-asset hosting.
- `/srv/photon` on the backend server for bare `lemdro.id`. Rollback of that hand-patch: `sudo tar -C /srv -xzf /root/backup-explore-fix-20261120/srv-photon-before.tgz photon/index.html photon/service-worker.js`.

## Files

- `photon-v2.4.3-explore-topweek.diff`: unified diff of the 20 November 2026 deployed build (before vs after) for `index.html` (new entry and CSP sha256 for the inline boot script), `service-worker.js` (new file names and cache name `cache-1795088067009-tw1`), `nodes/5.CXr6ZXrI.js` → `5.CXr6ZXtw.js` (`||"TopDay"` → `||"TopWeek"`) and `entry/app.BN6IQGoV.js` → `app.BN6IQGtw.js` (import of the new chunk). That hand-patched bundle is not what `/srv/photon` serves after the 28 December 2026 fork deploy.
- `source-patch.sh`: the same change at source level against stock Photon v2.4.3, which had no setting for this default. Current builds use the fork's `PUBLIC_DEFAULT_COMMUNITY_SORT` instead; `ansible/scripts/build-photon.sh` does not run this script.
