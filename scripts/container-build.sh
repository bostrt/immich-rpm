#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=scripts/build-common.sh
source "$(dirname "${BASH_SOURCE[0]}")/build-common.sh"
init_package immich.spec

pnpm_archive=$(rpmspec -P "$spec" | awk '/^Source12:/ { sub(/.*\//, "", $2); print $2 }')
download_verified "$pnpm_archive" "https://registry.npmjs.org/pnpm/-/$pnpm_archive"
pnpm_native_archive=$(rpmspec -P "$spec" | awk '/^Source13:/ { sub(/.*\//, "", $2); print $2 }')
download_verified "$pnpm_native_archive" "https://registry.npmjs.org/@pnpm/exe.linux-x64/-/$pnpm_native_archive"
# COPR may prepare the x86_64 SRPM on an ARM host. Only the x86_64
# executable is shipped in the SRPM; source preparation uses the host binary.
case $(uname -m) in
  x86_64) pnpm_host_archive=$pnpm_native_archive ;;
  aarch64)
    pnpm_host_archive=${pnpm_native_archive/linux-x64/linux-arm64}
    download_verified "$pnpm_host_archive" "https://registry.npmjs.org/@pnpm/exe.linux-arm64/-/$pnpm_host_archive"
    ;;
  *) echo "Unsupported pnpm host architecture: $(uname -m)" >&2; exit 1 ;;
esac
mkdir -p .work/tools/pnpm-package
tar -xzf "sources/$pnpm_archive" -C .work/tools/pnpm-package --strip-components=1
tar -xOf "sources/$pnpm_host_archive" package/pnpm > .work/tools/pnpm-package/pnpm-native
chmod 755 .work/tools/pnpm-package/pnpm-native
chmod 755 .work/tools/pnpm-package/bin/pnpm.mjs
ln -sfn pnpm-package/bin/pnpm.mjs .work/tools/pnpm
export PATH="$repo/.work/tools:$PATH"
download_verified extism-js-x86_64-linux-v1.7.0.gz \
  https://github.com/extism/js-pdk/releases/download/v1.7.0/extism-js-x86_64-linux-v1.7.0.gz

if [[ ! -f sources/immich-geodata.tar.gz ]]; then
  mkdir -p .work/geodata
  for name in cities500.zip admin1CodesASCII.txt admin2Codes.txt countryInfo.txt; do
    curl -fL --retry 3 "https://download.geonames.org/export/dump/$name" -o ".work/geodata/$name"
  done
  curl -fL --retry 3 https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/ne_10m_admin_0_countries.geojson -o .work/geodata/ne_10m_admin_0_countries.geojson
  unzip -o .work/geodata/cities500.zip -d .work/geodata
  date -u +%FT%TZ > .work/geodata/geodata-date.txt
  tar --exclude='*.zip' -czf sources/immich-geodata.tar.gz.part -C .work geodata
  mv sources/immich-geodata.tar.gz{.part,}
fi

# Changes to the fetch procedure, lockfile patch or package manager invalidate
# the archive, including caches prepared before cross-architecture fetching.
cache="sources/immich-$version-fedora-pnpm-store.tar.gz"
store_parent="$repo/.work/server-$version"
inputs=$(sha256sum "sources/immich-$version.tar.gz" "sources/$pnpm_archive" "sources/$pnpm_native_archive" patches/*.patch scripts/container-build.sh)
if [[ ! -f $cache || ! -f $cache.inputs ]] || [[ $(cat "$cache.inputs") != "$inputs" ]]; then
  mkdir -p .work/fetch-fedora
  tar -xzf "sources/immich-$version.tar.gz" -C .work/fetch-fedora
  (
    cd ".work/fetch-fedora/immich-$version"
    patch -p1 < "$repo/patches/0001-sharp-use-fedora-libvips.patch"
    patch -p1 < "$repo/patches/0002-disable-futo-backups.patch"
    patch -p1 < "$repo/patches/0003-use-fedora-postgresql-tools.patch"
    # COPR may prepare this x86_64 SRPM on an ARM source builder. Fetch for the
    # binary target and defer native install scripts until the RPM build.
    # pnpm 12's fetch command no longer accepts target-platform flags.
    # An install with scripts disabled populates the same offline store.
    pnpm --store-dir "$store_parent/pnpm-store" --filter 'immich...' --filter 'immich-web...' --filter '@immich/plugin-core...' install --frozen-lockfile --cpu=x64 --os=linux --libc=glibc --ignore-scripts
  )
  tar -czf "$cache.part" -C "$store_parent" pnpm-store
  mv "$cache.part" "$cache"
  printf '%s\n' "$inputs" > "$cache.inputs"
fi
cp patches/*.patch README.md "sources/immich-$version.tar.gz" "$cache" \
  sources/immich-geodata.tar.gz sources/extism-js-x86_64-linux-v1.7.0.gz \
  "sources/$pnpm_archive" "sources/$pnpm_native_archive" "$top/SOURCES/"
build_package
sha256sum "sources/immich-$version.tar.gz" "$cache" sources/immich-geodata.tar.gz \
  sources/extism-js-x86_64-linux-v1.7.0.gz "sources/$pnpm_archive" "sources/$pnpm_native_archive" > results/immich-SOURCES.sha256
