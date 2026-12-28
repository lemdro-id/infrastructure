#!/bin/sh
# Historical: source-level TopDay → TopWeek edit for stock Photon v2.4.3 (no default-sort setting).
# Not used by current builds. ansible/scripts/build-photon.sh builds lemdro-id/photon @ 95ea9f3
# with PUBLIC_DEFAULT_COMMUNITY_SORT=TopWeek. Run from the root of a stock Photon v2.4.3 checkout.
set -eu
f=src/routes/explore/+layout.ts
grep -q "TopDay" "$f" || { echo "TopDay not found in $f: upstream changed, review by hand" >&2; exit 1; }
sed -i 's/TopDay/TopWeek/g' "$f"
grep -n "TopWeek" "$f"
