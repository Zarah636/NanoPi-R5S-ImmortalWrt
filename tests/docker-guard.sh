#!/usr/bin/env bash
# Isolated shell fixture with mock UCI, block metadata and mount table.
set -euo pipefail
fixture=$(mktemp -d)
trap 'rm -rf -- "$fixture"' EXIT
cd "$fixture"
mkdir -p data/{containers,overlay2,image/overlay2}
sed -e 's|/proc/mounts|mounts|g' -e 's|\[ -b "\$device" \]|[ "$device" = /dev/mock ]|' \
    -e 's|/mnt/?\*|data|' "$OLDPWD/overlay/usr/libexec/r5s-docker-check" > guard
run_guard() (
    uci() {
        case "$3" in
            *.data_root) echo data ;;
            *.r5s_uuid) echo "$uuid" ;;
            *.storage_driver) echo "$driver" ;;
            *.alt_config_file) echo "$alternate" ;;
        esac
    }
    readlink() { echo "$2"; }
    block() { echo '/dev/mock: UUID="example" TYPE="ext4"'; }
    logger() { :; }
    source guard
)
reject() {
    if run_guard 2>/dev/null; then
        echo "Unexpected acceptance of $1" >&2
        exit 1
    fi
}
uuid=example
alternate=''
driver=overlay2
echo '/dev/mock data ext4 rw,relatime 0 0' > mounts
run_guard
uuid='' reject 'unset UUID'
uuid=wrong reject 'wrong UUID'
driver=other reject 'wrong storage driver'
alternate=daemon.json reject 'alternate configuration'
echo '/dev/mock data ext4 ro,relatime 0 0' > mounts
reject 'read-only mount'
echo '/dev/mock data btrfs rw,relatime 0 0' > mounts
reject 'wrong filesystem'
echo '/dev/mock data ext4 rw,relatime 0 0' > mounts
echo '/dev/mock data ext4 rw,relatime 0 0' >> mounts
reject 'ambiguous mount'
: > mounts
reject 'unmounted data path'
echo '/dev/mock data ext4 rw,relatime 0 0' > mounts
rmdir data/overlay2
reject 'missing data'
echo 'Docker guard fixtures passed'
