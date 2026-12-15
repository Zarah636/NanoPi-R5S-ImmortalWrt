#!/usr/bin/env bash
set -euo pipefail
cd build/src
jobs=$(nproc)
(( jobs <= 4 )) || jobs=4
make -j"$jobs" download || make -j1 download V=s
df -h .
if ! make -j"$jobs" world; then
  df -h .
  echo '::warning::Retrying serially with verbose diagnostics'
  make -j1 world V=s
fi
df -h .
