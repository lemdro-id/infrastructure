#!/usr/bin/env bash
# Build the Photon static site that box nginx serves for lemdro.id, p., nu. and photon. (/srv/photon).
# Source is the lemdro-id/photon fork of Photon v2.4.3 at 95ea9f3 (photon-v2.4.3-lemdroid-95ea9f3):
# PUBLIC_DEFAULT_COMMUNITY_SORT and applicant email / email_verified on registration applications.
# Recipe: bun 1.4.4, ADAPTER=static, PUBLIC_INSTANCE_URL=lemdro.id, PUBLIC_DEFAULT_COMMUNITY_SORT=TopWeek.
# Output is functionally identical but not byte-identical across rebuilds: the build timestamp
# (_app/version.json) changes some chunk hashes.
# Needs Docker and git on the build machine (not the server). Usage: scripts/build-photon.sh [out-dir]
set -euo pipefail
PHOTON_REPO="${PHOTON_REPO:-https://github.com/lemdro-id/photon}"
PHOTON_COMMIT="${PHOTON_COMMIT:-95ea9f3ab089f010f09d8efc536740bf1c27675e}"
PHOTON_BUILD_ID="${PHOTON_BUILD_ID:-v2.4.3-lemdroid-95ea9f3}"
BUN_IMAGE="${BUN_IMAGE:-oven/bun:1.4.4}"
OUT="$(cd "${1:-.}" && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

git clone --quiet "$PHOTON_REPO" "$WORK/photon"
git -C "$WORK/photon" checkout --quiet "$PHOTON_COMMIT"
got="$(git -C "$WORK/photon" rev-parse HEAD)"
[ "$got" = "$PHOTON_COMMIT" ] || { echo "checkout is $got, expected $PHOTON_COMMIT" >&2; exit 1; }

docker run --rm -v "$WORK/photon:/app" -w /app \
  -e ADAPTER=static \
  -e PUBLIC_INSTANCE_URL=lemdro.id \
  -e PUBLIC_DEFAULT_COMMUNITY_SORT=TopWeek \
  -e PUBLIC_SSR_ENABLED=false \
  -e PUBLIC_RANDOM_PLACEHOLDERS=false \
  -e PUBLIC_MIGRATE_COOKIE=true \
  -e PUBLIC_DOCK_PANEL=true \
  -e PUBLIC_DOCK_TOP=true \
  "$BUN_IMAGE" sh -c 'bun install --frozen-lockfile && bun run build'

grep -q 'PUBLIC_INSTANCE_URL:"lemdro.id"' "$WORK/photon/build/_app/env.js"
grep -q 'PUBLIC_DEFAULT_COMMUNITY_SORT:"TopWeek"' "$WORK/photon/build/_app/env.js"
tar -C "$WORK/photon/build" -czf "$OUT/photon-$PHOTON_BUILD_ID.tar.gz" .
echo "$OUT/photon-$PHOTON_BUILD_ID.tar.gz ($(find "$WORK/photon/build" -type f | wc -l) files)"
