#!/usr/bin/env bash
set -euo pipefail
cd build/src
jobs=$(nproc)
(( jobs <= 4 )) || jobs=4
if (( $# == 0 )); then
  set -- download prepare world
fi

# Actions runs one target per step. Report even a failed retry without
# changing make's exit status or exporting raw build log lines.
retries=()
report_stage() {
  printf 'review=%s %s\n' "$SECONDS" "${retries[*]}" >> "$GITHUB_OUTPUT" ||
    echo '::warning::Could not record stage timing' >&2
}
if [[ $# == 1 && -n ${GITHUB_OUTPUT:-} ]]; then
  SECONDS=0
  trap report_stage EXIT
fi

# Limit the diagnostic retry to the failed target. No clean between attempts.
# Do not turn arbitrary build output into a shell command or make arguments.
failed_package() {
  local line dir
  local pattern='^[[:space:]]*ERROR: (package/[-[:alnum:]_.+/]+)( \[host\])? failed to build( \(build variant: [-[:alnum:]_.+]+\))?\.$'
  while IFS= read -r line; do
    [[ $line =~ $pattern ]] || continue
    dir=${BASH_REMATCH[1]}
    [[ /$dir/ != */../* && /$dir/ != */./* && -f $dir/Makefile ]] || continue
    if [[ -n ${BASH_REMATCH[2]} ]]; then dir+=/host; fi
    printf '%s/compile\n' "$dir"
    return
  done < "$1"
}

for target in "$@"; do
  case "$target" in
    download|prepare|world) ;;
    *) echo "Unexpected build target: $target" >&2; exit 2 ;;
  esac
  log="../$target.log"
  if ! make -j"$jobs" "$target" 2>&1 | tee "$log"; then
    df -h .
    if [[ $target == prepare && ${REUSED_KIT:-} == true && -d ../before-kit ]]; then
      echo "::warning::Retrying prepare without the restored toolchain"
      retries+=(reset-kit)
      python3 ../../scripts/build_cache.py reset-kit
      if make -j"$jobs" prepare; then
        df -h .
        continue
      fi
    fi
    if [[ $target == world ]]; then
      package=$(failed_package "$log")
      if [[ -n $package ]]; then
        echo "::warning::Retrying $package in place with verbose diagnostics"
        retries+=("$package")
        if [[ $package =~ ^package/feeds/packages/([-[:alnum:]_.+]+)/(host/)?compile$ &&
              -f ../originals/${BASH_REMATCH[1]} ]]; then
          python3 ../../scripts/build_cache.py reset-app "$package"
          make -j1 "${package%/compile}/clean" V=s
        fi
        make -j1 "$package" V=s
        echo "Resuming parallel world from the existing build tree"
        if make -j"$jobs" world; then
          df -h .
          continue
        fi
      fi
    fi
    echo "::warning::Retrying $target serially with verbose diagnostics"
    retries+=(serial)
    make -j1 "$target" V=s
  fi
  df -h .
done
