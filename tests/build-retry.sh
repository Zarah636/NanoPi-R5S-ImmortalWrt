#!/usr/bin/env bash
# Exercise the actual wrapper against a fake make. Never run a build.
set -euo pipefail
wrapper=$PWD/scripts/build.sh
sandbox=$(mktemp -d)
trap 'rm -rf -- "$sandbox"' EXIT
cd "$sandbox"
mkdir -p build/src/package/feeds/packages/{containerd,rust} bin
touch build/src/package/feeds/packages/{containerd,rust}/Makefile
export PATH="$PWD/bin:$PATH"
cat >bin/make <<'MOCK'
#!/usr/bin/env bash
set -eu
echo "$*" >> ../calls
if [[ "$1" == -j4 && ! -e ../failed ]]; then
  touch ../failed
  printf '%s\n' "$ERROR_LINE" >&2
  exit 1
fi
if [[ "$2" == package/* && "$RETRY_FAIL" == yes ]]; then
  exit 7
fi
MOCK
printf '#!/usr/bin/env bash\necho 8\n' >bin/nproc
printf '#!/usr/bin/env bash\necho "python3 $*" >> ../calls\n' >bin/python3
chmod +x bin/make bin/nproc bin/python3
[[ $(command -v make) == "$PWD/bin/make" ]]
export ERROR_LINE RETRY_FAIL=no GITHUB_OUTPUT="$PWD/build/outputs"
exercise() {
  ERROR_LINE=$1
  : >build/calls
  : >"$GITHUB_OUTPUT"
  rm -f build/failed
  local rc=0
  bash "$wrapper" "$2" >build/diagnostics 2>&1 || rc=$?
  if [[ $rc != "$3" || $(cat build/calls) != "$4" ]]; then
    cat build/diagnostics build/calls
    echo "Unexpected retry sequence or exit code $rc for $ERROR_LINE" >&2
    exit 1
  fi
}
line='    ERROR: package/feeds/packages/containerd failed to build.'
success=$'-j4 world\n-j1 package/feeds/packages/containerd/compile V=s\n-j4 world'
exercise "$line" world 0 "$success"
grep -Eq '^review=[0-9]+ package/feeds/packages/containerd/compile$' "$GITHUB_OUTPUT"
exercise "${line%.} (build variant: full)." world 0 "$success"
exercise ' ERROR: package/feeds/packages/rust [host] failed to build.' world 0 \
  $'-j4 world\n-j1 package/feeds/packages/rust/host/compile V=s\n-j4 world'
mkdir build/originals
touch build/originals/rust
exercise ' ERROR: package/feeds/packages/rust [host] failed to build.' world 0 \
  $'-j4 world\npython3 ../../scripts/build_cache.py reset-app package/feeds/packages/rust/host/compile\n-j1 package/feeds/packages/rust/host/clean V=s\n-j1 package/feeds/packages/rust/host/compile V=s\n-j4 world'
for bad in 'package/install' 'ERROR: package/../package/feeds/packages/rust failed to build.' \
           'ERROR: package/feeds/packages/fake failed to build.' 'ERROR: package/foo;id failed to build.'; do
  exercise "$bad" world 0 $'-j4 world\n-j1 world V=s'
  grep -Eq '^review=[0-9]+ serial$' "$GITHUB_OUTPUT"
done
exercise "$line" prepare 0 $'-j4 prepare\n-j1 prepare V=s'
mkdir build/before-kit
export REUSED_KIT=true
exercise "$line" prepare 0 $'-j4 prepare\npython3 ../../scripts/build_cache.py reset-kit\n-j4 prepare'
grep -Eq '^review=[0-9]+ reset-kit$' "$GITHUB_OUTPUT"
unset REUSED_KIT
exercise "$line" download 0 $'-j4 download\n-j1 download V=s'
RETRY_FAIL=yes
exercise "$line" world 7 $'-j4 world\n-j1 package/feeds/packages/containerd/compile V=s'
grep -Eq '^review=[0-9]+ package/feeds/packages/containerd/compile$' "$GITHUB_OUTPUT"
# The mock now succeeds immediately. Check the ordinary no-retry path too.
: >"$GITHUB_OUTPUT"
bash "$wrapper" world
grep -Eq '^review=[0-9]+ *$' "$GITHUB_OUTPUT"
exercise "$line" clean 2 ''
echo 'Build retry tests passed (mock make only).'
