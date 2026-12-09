#!/usr/bin/env bash
# scripts/release/cut in a throwaway repository, with gh stood in for: the
# branch it pushes is the one tag-release.yml tags, and its commit sets the
# version, names the changelog's section for it and raises MIN_NATIVE_VERSION
# after a native change. A second cut of the same version is refused.

set -euo pipefail

cut="$(cd "$(dirname "$0")" && pwd)/cut"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

git init --quiet --bare --initial-branch=dev "$work/origin.git"
git init --quiet --initial-branch=dev "$work/repo"
cd "$work/repo"
git config user.name test
git config user.email test@example.invalid
git remote add origin "$work/origin.git"

mkdir -p apps/demo/frontend
echo 1.2.3 >apps/demo/VERSION
echo 1.0.0 >apps/demo/MIN_NATIVE_VERSION
echo '{}' >apps/demo/native.json
echo one >apps/demo/frontend/capacitor.config.ts
printf '# Changelog\n\n## [Unreleased]\n\n## [1.2.3] - 2026-01-01\n\n- Old.\n' >apps/demo/CHANGELOG.md
git add -A
git commit --quiet -m one
git tag demo-v1.2.3
echo two >apps/demo/frontend/capacitor.config.ts
printf '# Changelog\n\n## [Unreleased]\n\n### Added\n\n- New.\n\n## [1.2.3] - 2026-01-01\n\n- Old.\n' >apps/demo/CHANGELOG.md
git commit --quiet -am two
git push --quiet origin dev --tags

mkdir "$work/bin"
printf '#!/bin/sh\necho https://example.invalid/pull/1\n' >"$work/bin/gh"
chmod +x "$work/bin/gh"

PATH="$work/bin:$PATH" "$cut" demo minor >/dev/null

[[ "$(git branch --show-current)" == dev ]] || fail "cut did not return to dev"
ref=origin/release/demo-v1.3.0
git rev-parse --quiet --verify "$ref" >/dev/null || fail "no $ref on origin"
[[ "$(git show "$ref:apps/demo/VERSION")" == 1.3.0 ]] || fail "VERSION is not 1.3.0"
[[ "$(git show "$ref:apps/demo/MIN_NATIVE_VERSION")" == 1.3.0 ]] || fail "MIN_NATIVE_VERSION was not raised"
expected="$(printf '## [Unreleased]\n\n## [1.3.0] - %s\n\n### Added\n\n- New.\n\n## [1.2.3]' "$(date +%F)")"
[[ "$(git show "$ref:apps/demo/CHANGELOG.md")" == *"$expected"* ]] || fail "the changelog's section is not named 1.3.0"
[[ "$(git log -1 --format=%s "$ref")" == "Release demo 1.3.0" ]] || fail "the commit is not 'Release demo 1.3.0'"

if PATH="$work/bin:$PATH" "$cut" demo minor >/dev/null 2>&1; then
  fail "a second cut of 1.3.0 was not refused"
fi

echo "ok: cut pushes release/demo-v1.3.0 with its version, changelog and native floor"
