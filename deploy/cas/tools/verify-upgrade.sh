#!/usr/bin/env bash
# Verify the CAS wrapper against Turbo EA code before an upgrade.
#
# Usage:
#   ./deploy/cas/tools/verify-upgrade.sh [--source REPO] [--image-only] [BACKEND_IMAGE]
#
# Defaults:
#   BACKEND_IMAGE  ghcr.io/vincentmakes/turbo-ea/backend:latest
#   --source       this checkout, when backend/app exists
#   --image-only   ignore the checkout and use the image's own app
#
# Source mode mounts <REPO>/backend/app over /app/app inside the image, so the
# wrapper is tested against the latest repository code, not only the published
# image. Image mode is the canary for the next release.
#
# Any failure is a hard gate: do not deploy. The script prints the adaptation
# steps; the full procedure is in deploy/cas/UPGRADE.md.
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: verify-upgrade.sh [--source REPO] [--image-only] [BACKEND_IMAGE]

  BACKEND_IMAGE   Turbo EA backend image (default: .../backend:latest)
  --source REPO   mount REPO/backend/app over the image's app (latest source)
  --image-only    test the image's own app, never the checkout

With no --source and no --image-only, a repository checkout uses its own
backend/app; a package-only checkout tests the image.

Exit code 0 = compatibility and tests passed. Any failure is a hard gate:
do not deploy; adapt deploy/cas and rerun. See deploy/cas/UPGRADE.md.
EOF
}

IMAGE=""
SOURCE=""
IMAGE_ONLY=0

while [ $# -gt 0 ]; do
  case "$1" in
    --source)
      [ $# -ge 2 ] || { echo "--source needs a path" >&2; exit 2; }
      SOURCE="$2"
      shift 2
      ;;
    --image-only)
      IMAGE_ONLY=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    -*)
      echo "unknown option: $1" >&2
      exit 2
      ;;
    *)
      IMAGE="$1"
      shift
      ;;
  esac
done

IMAGE="${IMAGE:-ghcr.io/vincentmakes/turbo-ea/backend:latest}"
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

if [ "$IMAGE_ONLY" -eq 0 ] && [ -z "$SOURCE" ] && [ -d "$ROOT/backend/app" ]; then
  SOURCE="$ROOT"
fi

MOUNTS=(-v "$CAS:/opt/cas:ro")
if [ -n "$SOURCE" ]; then
  [ -d "$SOURCE/backend/app" ] || {
    echo "ERROR: $SOURCE/backend/app not found" >&2
    exit 1
  }
  MOUNTS+=(-v "$SOURCE/backend/app:/app/app:ro")
  echo "mode:  source ($SOURCE/backend/app mounted over /app/app)"
else
  echo "mode:  image (the image's own app)"
fi
echo "image: $IMAGE"

fail() {
  echo
  echo "ADAPTATION REQUIRED: $1"
  echo "Do NOT deploy this image."
  echo "1. Read the failing check above (compat_check prints one JSON object per check)."
  echo "2. Compare backend/app/api/v1/auth.py and frontend/nginx.conf with the CAS baseline."
  echo "3. Adapt deploy/cas/src/turboea_cas/ (or deploy/cas/config/frontend-nginx.conf),"
  echo "   add tests, and rebuild the CAS package."
  echo "See deploy/cas/UPGRADE.md section 6."
  exit 1
}

echo "== 1/3 compatibility check"
docker run --rm "${MOUNTS[@]}" "$IMAGE" \
  python /opt/cas/tests/spike/compat_check.py \
  || fail "compatibility check failed"

echo "== 2/3 unit/API suite"
docker run --rm "${MOUNTS[@]}" "$IMAGE" \
  python -m unittest discover -s /opt/cas/tests -t /opt/cas \
  || fail "the CAS test suite failed"

echo "== 3/3 static checks"
NGINX="$CAS/config/frontend-nginx.conf"
grep -Fq 'return 302 /api/v1/auth/cas/login.html?next=$uri;' "$NGINX" \
  || fail "marker redirect missing in $NGINX"
echo "marker redirect: OK"

if grep -R "TURBO_EA_CAS_SERVICE_URL" "$CAS/config" >/dev/null 2>&1; then
  fail "old TURBO_EA_CAS_SERVICE_URL still present in $CAS/config"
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
echo "GATE PASSED. Deploy, then run the startup self-check and smoke tests in"
echo "deploy/cas/UPGRADE.md. With TURBO_EA_CAS_REQUIRED=true, /api/health must"
echo "return 200 and cas.config.loaded must report available=true."
