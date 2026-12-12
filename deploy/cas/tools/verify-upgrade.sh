#!/usr/bin/env bash
# Verify the CAS wrapper against a Turbo EA backend image before an upgrade.
#
# Usage:
#   ./deploy/cas/tools/verify-upgrade.sh [BACKEND_IMAGE]
#
# Default image: ghcr.io/vincentmakes/turbo-ea/backend:latest
#
# Runs, in order:
#   1. tests/spike/compat_check.py inside the image (wrapper dependencies);
#   2. the full unittest suite inside the image (no env needed);
#   3. static checks on the frontend nginx copy and the old variable.
#
# Exit code 0 means the static checks and the suite passed. It does NOT start
# a server: continue with the startup self-check and smoke tests in UPGRADE.md.
set -euo pipefail

IMAGE="${1:-ghcr.io/vincentmakes/turbo-ea/backend:latest}"
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
CAS="$ROOT/deploy/cas"

command -v docker >/dev/null 2>&1 || {
  echo "ERROR: docker is required" >&2
  exit 1
}
[ -d "$CAS" ] || {
  echo "ERROR: $CAS not found (run from the repository checkout)" >&2
  exit 1
}

echo "== 1/3 compatibility check: $IMAGE"
docker run --rm -v "$CAS:/opt/cas:ro" "$IMAGE" \
  python /opt/cas/tests/spike/compat_check.py

echo "== 2/3 unit/API suite: $IMAGE"
docker run --rm -v "$CAS:/opt/cas:ro" "$IMAGE" \
  python -m unittest discover -s /opt/cas/tests -t /opt/cas

echo "== 3/3 static checks"
NGINX="$CAS/config/frontend-nginx.conf"
grep -Fq 'return 302 /api/v1/auth/cas/login.html?next=$uri;' "$NGINX" || {
  echo "ERROR: marker redirect missing in $NGINX" >&2
  exit 1
}
echo "marker redirect: OK"

if grep -R "TURBO_EA_CAS_SERVICE_URL" "$CAS/config" >/dev/null 2>&1; then
  echo "ERROR: old TURBO_EA_CAS_SERVICE_URL still present in $CAS/config" >&2
  exit 1
fi
echo "old service-url variable: absent"

if [ -f "$ROOT/frontend/nginx.conf" ]; then
  echo "--- diff: upstream frontend/nginx.conf vs the CAS copy ---"
  echo "    (merge upstream changes into the copy, keep the marker block)"
  diff -u "$ROOT/frontend/nginx.conf" "$NGINX" || true
else
  echo "upstream frontend/nginx.conf not present (package-only checkout): skip diff"
fi

echo
echo "OK: compatibility and tests passed."
echo "Next: deploy, then follow the startup self-check and smoke tests in UPGRADE.md."
