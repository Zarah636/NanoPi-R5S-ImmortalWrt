#!/usr/bin/env bash
# Run with no arguments for offline fixtures. During prepare, also exercise
# the actual patched init script with synthetic netifd and procd responses.
set -eo pipefail
init=
if [[ $# == 1 ]]; then
    init=$(sed 's|^[[:space:]]*\. /lib/functions/network.sh$|:|' "$1")
    [[ $init != *'/lib/functions/network.sh'* ]]
fi
cd "$(dirname "$0")/.."
fixture=$(mktemp -d)
trap 'rm -f "$fixture"/{defaults,login,shadow,events,ttyd,miniupnpd,linkease}; rmdir "$fixture"' EXIT
sed 's|/etc/init.d/|./|g' overlay/etc/uci-defaults/zzz-r5s > "$fixture/defaults"
sed -e 's|/etc/shadow|./shadow|g' -e 's|exec /bin/login$|echo system-login|' \
    overlay/usr/libexec/r5s-ttyd-login > "$fixture/login"
cd "$fixture"
for name in ttyd miniupnpd linkease; do
    printf '%s\n' '#!/bin/sh' 'echo "${0##*/} $1" >> events' > "$name"
    chmod +x "$name"
done
uci() { return 1; }
( . ./defaults )
[[ $(cat events) == $'ttyd disable\nminiupnpd disable\nlinkease disable' ]]

# No account data is read from the host. A fresh or locked account must
# never reach login, even if the LAN service is already up.
for record in '' 'root::0::::::' 'root:!:0::::::' 'root:*:0::::::' 'other:$example$:0::::::'; do
    echo "$record" > shadow
    if sh ./login 2>/dev/null; then echo 'Expected login to be blocked' >&2; exit 1; fi
done
echo 'root:$example$fixture:0::::::' > shadow
[[ $(sh ./login) == system-login ]]
echo 'ttyd default-off and system login fixtures passed'
[[ -n $init ]] || exit 0

# Only the trusted, hash-checked package script is sourced, without rc.common.
source /dev/stdin <<< "$init"
network_is_up() { [[ $1 == lan && $up == 1 ]]; }
network_get_device() { [[ $2 == lan ]] && printf -v "$1" %s "$dev"; }
network_get_ipaddr() { [[ $2 == lan ]] && printf -v "$1" %s "$ip"; }
procd_open_instance() { echo open; }
procd_set_param() { if [[ $1 == command ]]; then echo "$*"; fi; }
procd_append_param() { echo "$*"; }
config_list_foreach() { :; }
procd_close_instance() { echo close; }
procd_add_reload_trigger() { [[ $1 == ttyd ]]; }
procd_add_reload_interface_trigger() { echo "reload $1"; }
[[ $(service_triggers) == 'reload lan' ]]
up=1 dev=br-lan ip=192.0.2.1 enable=1 command=/bin/login interface=@lan
readonly=0 url_arg=1 check_origin=0
expect_lan() {
    local expected
    expected=$(printf 'open\ncommand /usr/bin/ttyd -i %s -W -O\ncommand /usr/libexec/r5s-ttyd-login\nclose' "$dev")
    [[ $(ttyd_instance cfg 0) == "$expected" ]]
}
reject() {
    local result
    if result=$(ttyd_instance cfg 0) || [[ -n $result ]]; then
        echo "Unexpected ttyd start for $1" >&2
        exit 1
    fi
}
expect_lan
dev=br-home ip=192.0.2.15 expect_lan
interface=br-lan expect_lan
interface=192.0.2.1 expect_lan
enable=0 reject disabled
command=/bin/sh reject shell
up=0 reject offline
dev='' reject missing-device
dev=lo reject loopback
ip='' reject no-address
ip=0.0.0.0 reject wildcard
interface='' reject empty-bind
interface=@wan reject wan
interface=eth0 reject wrong-device
echo 'ttyd LAN binding and reload fixtures passed'
