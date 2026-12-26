#!/usr/bin/env bash
set -euo pipefail

# These are preinstalled SDKs on a disposable, standard GitHub Ubuntu VM.
source /etc/os-release
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_KIND:-}" == github-hosted &&
   "${ID:-}" == ubuntu && "${VERSION_ID:-}" == 24.04 &&
   "${RUNNER_ARCH:-}" == ARM64 && "$(uname -m)" == aarch64 ]] || {
  echo 'Only supported on a GitHub-hosted Ubuntu 24.04 ARM64 runner.' >&2
  exit 1
}
df -h .
sudo rm -rf -- /usr/share/dotnet /usr/local/lib/android /opt/ghc \
  /usr/local/.ghcup /opt/hostedtoolcache/CodeQL

# All build dependencies come from Ubuntu. An unrelated preinstalled vendor
# repository returning HTTP 403 must not prevent updating the Ubuntu indexes.
ubuntu_sources=/etc/apt/sources.list.d/ubuntu.sources
if [[ ! -s "$ubuntu_sources" ]]; then
  ubuntu_sources=/etc/apt/sources.list
fi
[[ -s "$ubuntu_sources" ]] || { echo '::error::Missing Ubuntu sources'; exit 1; }
apt=(sudo apt-get -o Acquire::Retries=3 -o "Dir::Etc::sourcelist=$ubuntu_sources"
     -o Dir::Etc::sourceparts=- -o APT::Get::List-Cleanup=0)
"${apt[@]}" update
"${apt[@]}" install -y --no-install-recommends \
  ack antlr3 asciidoc autoconf automake autopoint bc binutils bison build-essential \
  bzip2 ccache clang-18 cmake cpio curl device-tree-compiler dwarves ecj fastjar \
  flex gawk gettext git gperf help2man intltool \
  libclang-18-dev libelf-dev libglib2.0-dev \
  libgmp-dev libgnutls28-dev libltdl-dev libmpc-dev libmpfr-dev libncurses-dev \
  libpython3-dev libreadline-dev libssl-dev libtool libyaml-dev lld-18 llvm-18 \
  genisoimage ninja-build p7zip-full patch pkgconf python3 python3-setuptools \
  python3-pip python3-ply python3-docutils python3-pyelftools qemu-utils re2c \
  rsync scons squashfs-tools subversion swig texinfo uglifyjs unzip wget \
  xmlto xsltproc xxd zlib1g-dev zstd
df -h .
free_kib=$(df -Pk . | awk 'NR==2 {print $4}')
if (( free_kib < 30 * 1024 * 1024 )); then
  echo '::error::Less than 30 GiB available. Stopping before source checkout.'
  exit 1
fi
