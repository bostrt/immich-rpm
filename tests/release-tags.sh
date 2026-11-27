#!/usr/bin/env bash
# Exercise the COPR tag gate without installing build tools or publishing.
set -euo pipefail
repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
git init -q "$work"
cd "$work"
git config user.name 'Release test'
git config user.email 'release-test@example.invalid'
git config commit.gpgsign false
git config tag.gpgsign false
expected=immich-3.4.0-1
check=(bash "$repo/.copr/check-server-tag.sh" "$expected")

reject() {
  if "${check[@]}" > check.log 2>&1; then
    echo 'FAIL: accepted a tagged commit without the expected server tag' >&2
    exit 1
  fi
  grep -q "Tagged commit must include the server release tag $expected" check.log
}

git commit --allow-empty -qm 'Untagged development commit'
"${check[@]}"
git tag immich-3.3.6-1
reject
echo 'PASS: untagged development builds allowed; stale server tag rejected'

git commit --allow-empty -qm 'ML release only'
git tag -a immich-machine-learning-3.4.0-1 -m 'ML release'
reject
git tag immich-3.4.0-2
reject
echo 'PASS: ML tag alone or with a mismatched server tag rejected'

git commit --allow-empty -qm 'Both releases on one commit'
GIT_COMMITTER_DATE=2026-11-27T12:00:00Z git tag -a "$expected" -m 'Server release'
GIT_COMMITTER_DATE=2026-11-27T12:01:00Z git tag -a immich-machine-learning-3.4.0-2 -m 'Newer ML release'
[[ $(git describe --tags --exact-match HEAD) == immich-machine-learning-3.4.0-2 ]]
"${check[@]}"
echo 'PASS: matching server tag accepted alongside a newer ML tag'

git commit --allow-empty -qm 'Lightweight release tag'
git tag immich-3.4.0-3
bash "$repo/.copr/check-server-tag.sh" immich-3.4.0-3
echo 'PASS: matching lightweight server tag accepted'

git commit --allow-empty -qm 'Development after tagged releases'
"${check[@]}"
echo 'PASS: tags on ancestor commits do not affect development builds'
