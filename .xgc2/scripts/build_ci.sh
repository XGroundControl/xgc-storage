#!/usr/bin/env bash
set -euo pipefail
arch="$(dpkg --print-architecture)"
test "$arch" = "${EXPECTED_ARCH:-$arch}"
test "$(git rev-parse HEAD)" = "${GITHUB_SHA:?}"
XGC2_PREPARE_ACTION="${XGC2_PREPARE_ACTION-release}"
XGC2_APT_OVERLAY_URL="${XGC2_APT_OVERLAY_URL:-}"
XGC2_DEPENDENCY_SET_DIGEST="${XGC2_DEPENDENCY_SET_DIGEST:-}"
# There are no internal APT edges in this product. A nonempty lock
# needs a real dependency resolver before this worker can prepare it.
empty_digest="$(printf '[]' | sha256sum | cut -d' ' -f1)"
if [[ -n "$XGC2_DEPENDENCY_SET_DIGEST" && "$XGC2_DEPENDENCY_SET_DIGEST" != "$empty_digest" ]]; then
  echo "Unexpected APT dependency set for this product" >&2
  exit 1
fi
case "$XGC2_PREPARE_ACTION" in
  release|compatibility-verify) ;;
  *) echo "Unsupported prepare_action" >&2; exit 1 ;;
esac
case "$XGC2_APT_OVERLAY_URL" in
  ""|https://apt.xgroundcontrol.com|https://apt.xgroundcontrol.com/) ;;
  *) echo "Only the published package index is supported." >&2; exit 2 ;;
esac
if [[ "$XGC2_PREPARE_ACTION" == compatibility-verify ]]; then
  test "$XGC2_DEPENDENCY_SET_DIGEST" = "$empty_digest"
fi
root="$(pwd)"
out="${RUNNER_TEMP:?}/storage-${GITHUB_RUN_ID:?}-${arch}"
mkdir -p "$out"
export GOWORK=off
python3 -m unittest discover -s scripts -p 'test_*.py'
go test -mod=readonly ./modules/coredata ./cmd/storage-admin -run 'Upgrade|Thirteen' -timeout 5m
version="$(awk -F': *' '/^version:/ {print $2;exit}' .xgc2/product.yml)"
for suite in focal jammy noble; do
  deb="$out/$suite/debs"
  mkdir -p "$deb"
  package="$deb/xgc-storage_${version}~${suite}_${arch}.deb"
  python3 scripts/build-package.py --architecture "$arch" --distribution "$suite" --output "$package"
  python3 .xgc2/scripts/xgc2_artifact_manifest.py build --deb-dir "$deb" --output-dir "$out/$suite/manifests" --product xgc-storage --product-version "$version" --distribution "$suite" --architecture "$arch" --source-sha "$GITHUB_SHA" --ci-run-id "$GITHUB_RUN_ID" --ci-workflow "$GITHUB_WORKFLOW" --ci-workflow-ref "$GITHUB_WORKFLOW_REF"
  dpkg-deb -x "$package" "$out/$suite/installed"
  "$out/$suite/installed/usr/bin/xgc-storage" --help
  copyright="$out/$suite/installed/usr/share/doc/xgc-storage/copyright"
  test -f "$copyright" && test -s "$copyright" && test ! -L "$copyright"
  ! LC_ALL=C grep -q $'\r' "$copyright"
  grep -Fxq 'Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/' "$copyright"
  ! grep -Eiq '(^|[^A-Za-z0-9_])(PENDING|TODO|FIXME)([^A-Za-z0-9_]|$)|MISSING LICENSE|DO NOT PUBLISH|VERIFY BEFORE' "$copyright"
  grep -Fq 'SPDX-License-Identifier: LicenseRef-XGC-NonCommercial-1.0' "$copyright"
  grep -Fq 'github.com/XGroundControl/xgc-xrpc/go' "$copyright"
  grep -Fq 'modernc.org/sqlite' "$copyright"
  grep -Fq 'google.golang.org/grpc' "$copyright"
  if [[ "$XGC2_PREPARE_ACTION" == release ]]; then
    mkdir -p "$root/.ci/artifacts/$suite"
    cp -a "$deb" "$out/$suite/manifests" "$root/.ci/artifacts/$suite/"
  fi
done
