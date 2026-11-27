#!/usr/bin/env bash
set -euo pipefail
# Called from the source checkout with the tag derived from immich.spec.
expected=${1:?Expected server release tag is required}
tags=$(git tag --points-at HEAD)
if [[ -z $tags ]]; then
  echo 'Untagged commit: preparing a development source RPM.'
  exit 0
fi

# Server and ML releases can tag the same commit. git describe chooses only
# one tag (usually the newest annotated tag), which may be the ML release.
while IFS= read -r tag; do
  if [[ $tag == "$expected" ]]; then
    echo "Validated server release tag: $expected"
    exit 0
  fi
done <<< "$tags"

printf 'Tagged commit must include the server release tag %s; found:\n%s\n' "$expected" "$tags" >&2
exit 1
