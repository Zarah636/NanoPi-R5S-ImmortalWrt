#!/usr/bin/env bash
set -euo pipefail
cd build/src
jobs=$(nproc)
(( jobs <= 4 )) || jobs=4
if (( $# == 0 )); then
  set -- download prepare world
fi
for target in "$@"; do
  case "$target" in
    download|prepare|world) ;;
    *) echo "Unexpected build target: $target" >&2; exit 2 ;;
  esac
  if ! make -j"$jobs" "$target"; then
    df -h .
    echo "::warning::Retrying $target serially with verbose diagnostics"
    make -j1 "$target" V=s
  fi
  df -h .
done
