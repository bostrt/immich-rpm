# Building and developing the Immich RPMs

This guide covers local builds, validation, packaging decisions, and COPR
publication. For installation and day-to-day administration, see the
[user guide](README.md).

Commands below run from the repository root. Examples use the current specs:
Immich server `3.4.2-1` and machine learning `3.4.2-1`.

- [Build locally](#build-without-installing-build-tools-on-the-host)
- [Install local RPMs](#install-locally-built-rpms)
- [Prepare and check source RPMs](#prepare-source-rpms-for-copr)
- [Run smoke tests](#test-in-a-disposable-container)
- [Prepare the 3.4.2-1 release](#prepare-the-342-1-release)
- [Publish server releases](#publish-releases-through-git-tags)
- [Publish machine learning releases](#optional-ml-publication)
- [Understand dependency choices](#dependency-choices-and-limits)
- [Repository and installed code layout](#repository-and-installed-code-layout)

## Build without installing build tools on the host

With rootless Podman already available:

```bash
./scripts/build.sh
```

Use `./scripts/build.sh --server-only` to omit ML. RPMs are written to `results/`,
source RPMs to `results/SRPMS/`, downloads to `sources/`, and temporary build
files to `.work/`. Local builder images default to Fedora 44.
Set `FEDORA_VERSION=45` to build for Fedora 45. Use `--ml-only` to build just
the optional ML package without building the server:

```bash
FEDORA_VERSION=45 ./scripts/build.sh --ml-only
```

ML dependency caches and build directories are separate for each Fedora release
and architecture. Always prepare an ML source RPM on its intended target release.
The first build needs network access for Fedora packages, upstream sources, and
locked npm/Python dependencies. Subsequent RPM builds reuse those caches.
Budget approximately 15 GB of free disk space and 6 GB of available memory.

All `dnf`, Node.js, Python dependency installation, compilers, and `rpmbuild`
commands run inside Fedora containers. The host only needs the container engine,
Bash, and standard file utilities. `CONTAINER_ENGINE=docker` selects Docker for
the build instead. The shared `:z` mount label permits concurrent build containers
on SELinux systems.

`immich.spec` builds TypeScript, the Svelte web UI, and the core WASM plugin from
source. It compiles Sharp and bcrypt against Fedora headers. The source RPMs
include the dependency caches, geodata snapshot, and pinned pnpm 12.15.0 needed
to rebuild without the original builder image. The upstream-pinned Extism
compiler 1.7.0 is a build-only binary. Both build tools and the Immich release
archive are checked against `sources/SHA256SUMS`.
pnpm 12 uses a native executable: the SRPM includes the checked x86_64 binary
alongside its Node.js wrapper and node-gyp support files. ARM source builders
use a separately checked ARM64 executable during preparation.
Source preparation runs pnpm's registry policy checks while online. The RPM
build uses `--offline --frozen-lockfile --trust-lockfile` so it does not need the
preparer's private registry-metadata cache; store integrity checks remain enabled.

## Install locally built RPMs

Use explicit filenames so you install the intended release:

```bash
sudo dnf install ./results/immich-3.4.2-1.fc44.x86_64.rpm
# Optional:
sudo dnf install ./results/immich-machine-learning-3.4.2-1.fc44.x86_64.rpm
```

Then follow the [database and service setup](README.md#initialize-the-database)
in the user guide. Building or testing RPMs does not install them on your host.

## Prepare source RPMs for COPR

```bash
./scripts/build.sh --srpm-only
```

This downloads/prepares dependencies and runs `rpmbuild -bs` inside Podman;
it does not compile the server or install build tools on the host. It produces
`results/SRPMS/immich-3.4.2-1.fc44.src.rpm`. The SRPM contains everything needed
for an offline RPM build. COPR uses its own Mock buildroot and the spec's
`BuildRequires`, not this repository's Containerfile.

Verify the SRPM locally before uploading:

```bash
./scripts/check-srpm.sh results/SRPMS/immich-3.4.2-1.fc44.src.rpm
```

The checker defaults to Fedora 44; set `FEDORA_VERSION=45` when checking a
Fedora 45 source RPM. It installs RPM build tooling and only the
SRPM's declared build dependencies, then rebuilds as an unprivileged user with
`--network=none`. It writes the binary RPM and rebuild log to `results/`. This
catches dependencies accidentally supplied by the convenience builder, but it
is not a full reproduction of COPR's Mock configuration. Check work directories
and images remain available for debugging under `.work/check-srpm.*` and
`localhost/immich-rpm-check:*`.

With your COPR credentials configured, the manual submission commands are:

```bash
# Once, for a new project:
copr-cli create immich --chroot fedora-44-x86_64 --chroot fedora-45-x86_64 --enable-net off
# Upload this source RPM, not the bare spec or a prebuilt binary RPM:
copr-cli build immich results/SRPMS/immich-3.4.2-1.fc44.src.rpm \
  --chroot fedora-44-x86_64 --chroot fedora-45-x86_64 --enable-net off
```

Replace `immich` with your project name. The local build scripts do not create
projects, upload sources, or publish packages. Only x86_64 is supported.

## Test in a disposable container

After building both packages, select the exact RPMs to test:

```bash
./scripts/test.sh results/immich-3.4.2-1.fc44.x86_64.rpm \
  results/immich-machine-learning-3.4.2-1.fc44.x86_64.rpm
```

The test defaults to a clean Fedora 44 container; set `FEDORA_VERSION=45`
when testing Fedora 45 RPMs. It installs the packages, initializes a fresh
PostgreSQL cluster, runs database setup twice, starts the services' executables
as their service users, and checks the UI/API, administrator login, photo upload,
thumbnail generation, metadata extraction, shared links, job-status filters,
database backup creation/download, the optional CSP headers and component style
hashes, Prometheus endpoints, ML health, ONNX telemetry disabled by default, and
a small ONNX CPU inference. It also verifies unit syntax, RPM
file integrity, and native library linkage. Logs go to `results/`.
This does not test a booted systemd host, SELinux policy for runtime services,
every media format, downloaded model inference, or GPU acceleration.

For a server-only COPR build, use
`./scripts/test.sh --server-only results/immich-3.4.2-1.fc44.x86_64.rpm`.
To additionally test installation with RPM Fusion FFmpeg already installed:

```bash
IMMICH_TEST_FFMPEG=rpmfusion ./scripts/test.sh --server-only \
  results/immich-3.4.2-1.fc44.x86_64.rpm
```

This explicitly enables RPM Fusion only inside the disposable test container,
installs its FFmpeg first, and checks that Immich preserves it. The default test
uses Fedora repositories and checks that `ffmpeg-free` supplies both commands.

The server-only test skips ML installation and checks while exercising the
database, UI, upload, thumbnail, and metadata paths. You can use explicit paths
to RPMs downloaded from COPR, too. With no paths, the test accepts only one RPM
per requested package in `results/`; it refuses to guess between releases left
by earlier builds.

The initial Fedora 44 build passed these checks. The dependency-cache rebuild
was also verified in a container with networking disabled. Detailed service logs
and the test result are included in `results/` after running the test.

The `3.4.2-1` server passed offline SRPM rebuilds and clean container smoke tests
on Fedora 44 and 45. These included CSP headers and component style hashes,
both Prometheus endpoints, upload and image processing, shared-link covers and
public thumbnails, job-status filters, and creation/download of a valid
PostgreSQL backup with FUTO Backups excluded. The recorded runs are in
`results/3.4.2-1/server-fc44/` and `results/3.4.2-1/server-fc45/`.

For ML-only validation, run:

```bash
FEDORA_VERSION=45 ./scripts/test-ml.sh results/immich-machine-learning-3.4.2-1.fc45.x86_64.rpm
# Also download and run real CLIP, face and OCR models (requires network access):
FEDORA_VERSION=45 IMMICH_TEST_MODELS=1 ./scripts/test-ml.sh \
  results/immich-machine-learning-3.4.2-1.fc45.x86_64.rpm
```

This checks the package in a clean container, including system/private Python
module origins, native library linkage, OpenCV image-processing helpers, service
startup as `immich-ml`, and CPU inference. Model tests send CLIP and OCR requests
through HTTP and exercise face detection and recognition with synthetic inputs;
they validate execution, not recognition accuracy. Logs go to `results/ml-fc45/`
(or `results/ml-fc44/`). These tests do not boot systemd or validate host SELinux
policy or GPU acceleration.

## Prepare the 3.4.2-1 release

Both specs target `3.4.2-1`. [Upstream 3.4.2](https://github.com/immich-app/immich/releases/tag/v3.4.2)
fixes component style hashes for CSP, integrity-report downloads, Prometheus
listeners, VAAPI video handling, and several web UI issues. The Fedora patches
still pin Sharp for system libvips, use Fedora PostgreSQL tools, and exclude
FUTO Backups. The Sharp patch no longer adds a deprecation notice now supplied
upstream, and the FUTO patch excludes the updated 1.18.1 dependencies and
restic-wrapper 1.9.0. After applying the patches, the JavaScript lockfile is
identical to 3.4.1's. ML code and dependencies are unchanged apart from the
release version.

All four `3.4.2-1` binary RPMs passed unprivileged offline SRPM rebuilds and
clean container installation/runtime checks on Fedora 44 and 45. Rebuilds used
the existing minimal 3.4.1 validation images; the specs' build requirements are
unchanged. The server checks include component style hashes in the packaged
CSP manifest, both Prometheus endpoints, upload and image processing,
shared-link covers and public thumbnails, job-status filters, and database
backup creation/download. ML passed nine image-processing checks, service
startup and ONNX CPU inference on both Fedora releases.

The three SRPMs' specs, patches and packaging files match the workspace; pinned
source checksums and all seven RPM digests passed. Release-specific logs,
`artifact-audit.log`, and the artifact checksum manifest are in
`results/3.4.2-1/`. These runs do not validate in-place upgrades, downloaded
recognition models, a booted systemd host, SELinux runtime policy, or GPU
acceleration.

Before committing the release, run:

```bash
git diff --check
bash tests/release-tags.sh
git status --short
```

Include the updated specs, source checksum, patches, configuration, smoke tests,
and documentation in the commit. The tag tests cover a server and ML release
on the same commit, mismatched tags, and untagged development builds. The server
check accepts a commit containing its matching release tag even when a newer
ML tag also points to that commit.

After committing the reviewed changes on `main`, publish both packages with:

```bash
git push origin main
git tag -a immich-3.4.2-1 -m 'Immich 3.4.2 packaging release 1'
git tag -a immich-machine-learning-3.4.2-1 -m 'Immich ML 3.4.2 packaging release 1'
git push origin immich-3.4.2-1 immich-machine-learning-3.4.2-1
```

Pushing these tags publishes through the server COPR webhook and the ML GitHub
Actions workflow. Follow both Fedora targets for each package and test the
published RPMs before announcing availability. Do not move an existing release
tag; use a new RPM release number for subsequent packaging changes.

## Publish releases through Git tags

The [bostrt/immich COPR project](https://copr.fedorainfracloud.org/coprs/bostrt/immich/)
builds the server package from
[this GitHub repository](https://github.com/bostrt/immich-rpm).
Its SCM package uses the `make_srpm` method and `.copr/Makefile`.
COPR runs source preparation inside its network-enabled Mock chroot, downloading
the same checked sources and locked dependencies as the local container build.
Source preparation explicitly fetches Linux x86_64/glibc dependencies, even
when COPR assigns it an ARM builder. Native install scripts run during the
subsequent binary builds, which have networking disabled.

| COPR target | Status |
| --- | --- |
| Fedora 44 x86_64 | Enabled; published package passed container installation and smoke tests |
| Fedora 45 x86_64 | Enabled; published package passed container installation and smoke tests |
| Fedora 43 x86_64 | Pending a newer Fedora Node.js RPM; excluded from package builds |

As of 2026-11-04, Fedora 43 provides Node.js 24.14.1, including in updates-testing.
Immich's locked build dependencies require at least 24.15, and this spec uses
the tested minimum of 24.18. We are waiting for a Fedora update rather than
maintaining a Node.js backport. Fedora 43 is not an active build target, and
the `immich` package also excludes `fedora-43-*` so release tags do not trigger
builds with unsatisfied dependencies. Once a suitable Node.js RPM is available,
enable the Fedora 43 chroot, remove that package exclusion, and build/test the
release on Fedora 43 before advertising support. New Fedora releases are not
added automatically.

Pushing a new tag named `immich-VERSION-RELEASE` starts a build of that tagged
commit. For example, `immich-3.4.2-1` matches `Version: 3.4.2` and
`Release: 1%{?dist}` in `immich.spec`. The source target rejects tagged commits
without the matching server tag. A tag does not update the spec or source
checksums for you.

For the next packaging revision of the same upstream release:

1. Increment `Release` in `immich.spec`, update its changelog, and commit the
   tested changes. An upstream version update also needs the source checksums,
   patches, and dependency compatibility checked.
2. Push `main`, then create and push the matching tag, for example:

   ```bash
   git push origin main
   git tag -a immich-3.4.2-2 -m 'Immich 3.4.2 packaging release 2'
   git push origin immich-3.4.2-2
   ```

3. Follow the build on COPR. A successful build publishes the RPM to its
   repository automatically. Bump `Release` for fixes rather than moving a
   published tag or replacing an existing RPM version.

The GitHub webhook subscribes only to the `create` event; ordinary branch
pushes and pull requests do not trigger builds. COPR selects the `immich`
package from the tag name. Only tags pushed to GitHub trigger the webhook.
ML release tags use a separate GitHub Actions workflow, described below, to
prepare and submit a source RPM for each Fedora release.

To reproduce the package configuration in a new COPR project:

```bash
copr-cli add-package-scm OWNER/PROJECT --name immich \
  --clone-url https://github.com/bostrt/immich-rpm.git \
  --commit main --spec immich.spec --type git --method make_srpm \
  --webhook-rebuild on --chroot-denylist 'fedora-43-*'
```

Then add the project's GitHub integration URL as a GitHub repository webhook,
using JSON and only **Branch or tag creation**. Keep the URL secret; it contains
the COPR webhook credential. See the
[COPR webhook documentation](https://docs.copr.fedorainfracloud.org/user_documentation.html#webhooks).

## Optional ML publication

The optional ML SRPM can be prepared with `--srpm-only --ml-only` and checked
with `check-srpm.sh`. Release `3.4.2-1` supports local builds for Fedora 44 and
45. Both use Fedora's OpenCV and NumPy, excluding their wheels from the private
runtime. The OpenCV wheel and its private FFmpeg/OpenSSL libraries are also
excluded from the source cache. Fedora 45 additionally uses the system
`python3-onnxruntime` package; Fedora 44 retains the pinned ONNX Runtime wheel.

Fedora 45's Python 3.15 cannot install upstream's locked ONNX Runtime 1.31.0
wheel. Its system ONNX Runtime 1.26.0 meets Immich's declared CPU requirement
of `>=1.23.2,<2`. The separate ONNX Python library remains bundled at the locked 1.23.2.
Source preparation builds the new Pillow JPEG XL plugin on Fedora 45 using
Cargo and CMake; Fedora 44 uses its upstream wheel.
ML build containers default to two CPUs (`ML_BUILD_CPUS=2`) to limit JPEG XL's
CMake parallelism as well as the Cargo builds.

Release `3.4.2-1` passed clean, unprivileged offline SRPM rebuilds on both
Fedora 44 and 45, container installation, native linkage, service startup,
ONNX CPU inference, and nine image-processing checks including a lossless JPEG
XL round trip. Fedora 44 uses ONNX Runtime 1.31.0; Fedora 45 uses system ONNX
Runtime 1.26.0. Logs are in `results/3.4.2-1/ml-fc44/` and
`results/3.4.2-1/ml-fc45/`. These checks did not download or run recognition models.

The Fedora 45 release `3.3.6-3` passed clean container installation, package
integrity and native library linkage checks, eight OpenCV/image-processing
checks, service startup as `immich-ml`, and ONNX CPU inference. Real CLIP text
and image inference, face detection/recognition, and OCR inference also passed
with downloaded models and synthetic inputs. These checks used Python 3.15.0,
system ONNX Runtime 1.26.0, OpenCV 4.13.0, and NumPy 2.5.4. A clean,
unprivileged source RPM rebuild with networking disabled also passed.
The Fedora 44 release `3.3.6-3` passed clean installation, the same eight
image-processing checks, service startup, and a small CPU inference graph,
retaining its bundled ONNX Runtime 1.30.0.

Release `3.3.6-3` is published in COPR for
[Fedora 44](https://copr.fedorainfracloud.org/coprs/build/11268514/) and
[Fedora 45](https://copr.fedorainfracloud.org/coprs/build/11268515/).
The [tag-triggered workflow](https://github.com/bostrt/immich-rpm/actions/runs/42130132454)
prepared both source RPMs and waited for the successful COPR binary builds.

The published Fedora 44 release `3.3.6-2` passed a container upgrade from
`3.3.6-1`, preserving modified configuration and cache files. Laptop testing
against a remote Immich server exercised smart search, face detection/recognition
and OCR. ML publication is driven by release tags; ordinary branch pushes do
not publish ML binaries.

Prepare each ML dependency cache and source RPM on its target Fedora release.
The default Python ABI determines which native wheels are downloaded or built.
Caches and build directories include the Fedora release and architecture; do
not submit a Fedora 44 ML source RPM to the Fedora 45 chroot or vice versa.

### Automatic ML releases

The [Publish ML to COPR workflow](.github/workflows/ml-copr.yml) runs when a tag
named `immich-machine-learning-VERSION-RELEASE` is pushed. It verifies that the
tag matches `immich-machine-learning.spec`, prepares source RPMs in separate
Fedora 44 and Fedora 45 x86_64 containers, and submits each to its matching COPR
chroot with binary-build networking disabled. The workflow waits for COPR and
fails if either target fails. Source compilation is limited to two concurrent
builds and two Cargo jobs to fit the GitHub runner.

This uses GitHub Actions instead of COPR's SCM auto-rebuild switch: the standard
COPR Git webhook prepares one source RPM for all chroots, while the ML caches
must be prepared for each target Python ABI. The existing COPR webhook handles
server tags. Both workflows publish only release tags, not branch pushes or
pull requests.

For each ML release, update `Version` or `Release` and its changelog, build and
test the affected targets, commit and push `main`, then push the matching tag:

```bash
git tag -a immich-machine-learning-3.4.2-1 -m 'Immich ML 3.4.2 packaging release 1'
git push origin immich-machine-learning-3.4.2-1
```

Use a new release number for changes after publication. The workflow can also
be dispatched against an existing release tag. To retry a partially failed
release, rerun only the failed matrix job in GitHub Actions; avoid rerunning a
successful publication. Follow its matrix jobs and the linked builds in COPR.

The repository's encrypted `COPR_CONFIG` Actions secret supplies authentication
only to the submission step. To configure or renew it from a working local COPR
configuration without printing its contents:

```bash
gh secret set COPR_CONFIG --repo bostrt/immich-rpm < ~/.config/copr
```

### Manual ML submission

As a fallback, build and verify both targets, then submit their source RPMs
separately:

```bash
FEDORA_VERSION=44 ./scripts/build.sh --srpm-only --ml-only
FEDORA_VERSION=44 ./scripts/check-srpm.sh results/SRPMS/immich-machine-learning-3.4.2-1.fc44.src.rpm
FEDORA_VERSION=45 ./scripts/build.sh --srpm-only --ml-only
FEDORA_VERSION=45 ./scripts/check-srpm.sh results/SRPMS/immich-machine-learning-3.4.2-1.fc45.src.rpm

copr-cli build bostrt/immich results/SRPMS/immich-machine-learning-3.4.2-1.fc44.src.rpm \
  --chroot fedora-44-x86_64 --enable-net off
copr-cli build bostrt/immich results/SRPMS/immich-machine-learning-3.4.2-1.fc45.src.rpm \
  --chroot fedora-45-x86_64 --enable-net off
```

[COPR accepts direct SRPM uploads](https://docs.copr.fedorainfracloud.org/user_documentation.html#direct-upload)
and does not require full Fedora Packaging Guidelines compliance, but its
[content and license requirements](https://docs.copr.fedorainfracloud.org/user_documentation.html#what-i-can-build-in-copr)
still apply to all uploaded sources and binaries, including bundled dependencies.

## Dependency choices and limits

| Component | Packaging |
| --- | --- |
| Node.js | Fedora `nodejs24` |
| Database | Fedora `postgresql-server`, `postgresql-contrib`, `pgvector` |
| Queue/cache | Fedora `valkey` |
| Image processing | Fedora `vips`, `ImageMagick` |
| Metadata | Fedora `perl-Image-ExifTool` |
| Video | `/usr/bin/ffmpeg` and `/usr/bin/ffprobe`, supplied by Fedora `ffmpeg-free` or an installed RPM Fusion `ffmpeg` |
| Python interpreter | Fedora default `python3` (3.14 on Fedora 44; 3.15 on Fedora 45) |
| ML image processing | Fedora `python3-opencv` and `python3-numpy` |
| Application JavaScript | Private modules from the upstream lockfile, with the Sharp pin below |
| Python ML stack | Private CPU environment from upstream `uv.lock`, except system OpenCV/NumPy and Fedora 45 ONNX Runtime |

Immich 3.4.2 supports `DB_VECTOR_EXTENSION=pgvector`, avoiding a separate
VectorChord build. This selects pgvector indexes; it does not use VectorChord's
indexing implementation. Never point these defaults at an existing VectorChord
database without following upstream migration guidance.

The checked-in compatibility patch pins Sharp to **0.35.3**, within Immich's
declared `^0.35.3` range. That version supports Fedora's libvips **8.18.3**;
upstream's locked Sharp 0.35.5 requires libvips 8.18.7. The vendored ExifTool
executable and prebuilt bcrypt binaries are removed from the runtime package.

The second patch excludes the new FUTO Backups beta integration, including its
server module, web routes and npm dependencies. Those dependencies use the
noncommercial [Source First License](https://github.com/futo-org/backups/blob/v1.16.0/LICENSE),
which does not meet COPR's Fedora-license requirement. Existing PostgreSQL
database backup and restore support remains available. The server reports the
FUTO Backups feature as unavailable even if an old configuration enables it.
Refresh this patch's lockfile changes after regenerating the Sharp patch.
Dependency stores are separate by upstream version to avoid carrying excluded
packages forward from older builds.
The PostgreSQL-tools patch uses Fedora's `/usr/bin/pg_dump`, `pg_dumpall` and
`psql` for database backup and restore instead of upstream's Debian paths.

The optional RPM retains upstream's ONNX 1.23.2 wheel on both releases. Fedora
44 also bundles CPU ONNX Runtime 1.31.0 because its system version is too old.
Fedora 45 uses system ONNX Runtime 1.26.0 instead, skipping the locked wheel.
The private environment can import system packages and skips OpenCV and NumPy
wheels on both releases. Fedora's OpenCV package brings a substantial set of
additional library dependencies.

The pinned `immich-model` library declares Python `<3.14`. The builder uses uv,
which ignores dependency Python upper bounds; installing successfully is not an
upstream compatibility guarantee. This release was tested with the default
Fedora Python runtimes; the container checks are described above. Immich 3.4.2
disables ONNX Runtime telemetry by default. The RPM does not install CUDA,
ROCm, or OpenVINO runtimes.

Fedora's media packages differ from Immich's custom upstream media builds.
Codec support, especially H.264/H.265/HEIC, depends on the installed media libraries.
`ffmpeg-free` does not supply libx264; select an available encoder such as VP9 in
Immich's transcoding settings. This package does not enable third-party RPM
repositories. An existing RPM Fusion `ffmpeg` installation satisfies the command
dependencies and does not need to be replaced with `ffmpeg-free`. Hardware
acceleration and all phone/camera formats need separate validation on the
target hardware.

These are personal deployment RPMs, not official Fedora or upstream Immich
packages. Bundled JavaScript, Python wheels, and the build-only Extism binary
mean additional unbundling, license review, and build-system work would be needed
for a Fedora distribution submission. Keep the source RPMs with the binaries.

## Repository and installed code layout

| Path | Purpose |
| --- | --- |
| `immich.spec` | Server RPM, web UI, core plugin, and geodata |
| `immich-machine-learning.spec` | Optional CPU machine learning RPM |
| `packaging/` | Service units, default configuration, system users, and database setup |
| `patches/` | Compatibility patches applied to upstream sources |
| `scripts/` | Source preparation, container builds, and validation entry points |
| `tests/` | Container smoke tests |
| `.copr/` | COPR source preparation and release-tag validation |
| `Containerfile`, `Containerfile.ml`, `Containerfile.check` | Build and isolated SRPM-check environments |
| `sources/SHA256SUMS` | Checksums for downloaded sources and build tools |

| Installed code | Location |
| --- | --- |
| Server code and private Node modules | `/usr/libexec/immich/server` |
| Static UI, core plugin, geodata | `/usr/share/immich` |
| Private Python ML environment | `/usr/libexec/immich-machine-learning` |

The server RPM installs `README.md` as `README.fedora.md` in its documentation.
Keep that file focused on users; packaging details belong in this guide.

Upstream references: [quick start](https://docs.immich.app/overview/quick-start/),
[environment variables](https://docs.immich.app/install/environment-variables/),
and [the packaged source release](https://github.com/immich-app/immich/tree/v3.4.2).
