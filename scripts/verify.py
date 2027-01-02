"""Inspect the finished image and publish only an allowlist of verified outputs."""
import argparse
import hashlib
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tarfile
import tempfile
import zlib

import quickstart
from common import (APK_ARCH, APK_BASE, APK_FEEDS, APK_MIRRORS, BUILD, DEVICE, EDITION, OVERLAY_SCRIPTS,
                    PROFILE, ROOT, SRC, TARGET, check_profile_packages, packages, read_json, require, sha256,
                    validate_config, version_tuple, write_json)
from prepare import CHINESE_DEFAULTS, GUARD, NO_RULE

SECTOR = 512
PARTS = [(65536, 32768), (131072, 4194304)]
END = 4325376 * SECTOR
OUT = ROOT / "out"
ISTORE_COMPAT = "https://istore.istoreos.com/repo-apk/all/compat/packages.adb"
# SHA-256 of the PEM files in immortalwrt/keyring@14e1f88 and linkease/istore@a97ace3.
APK_KEYS = {
    "immortalwrt-25.12.pem": "c0da9b5747f3fb16ea64fa37acda4df3723ac22ec30ca0dc6f5c89efc0161f1f",
    "istore.pem": "17d39c124a39a0f0bf54601073ddb3d42bad45b40be9ad28c17e805bee04db08",
}


def check_mbr(mbr):
    require(len(mbr) == SECTOR and mbr[510:] == b"\x55\xaa", "Invalid MBR")
    for i, wanted in enumerate(PARTS):
        entry = mbr[446 + i * 16:462 + i * 16]
        actual = struct.unpack_from("<II", entry, 8)
        require(entry[4] == 0x83 and actual == wanted, f"Unexpected p{i+1}: {actual}")
    require(mbr[478:510] == bytes(32), "Unexpected third or fourth partition")


def unpack(stream, output, limit=END):
    # fwtool appends data after the first gzip member. Never feed it to gzip again.
    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    total = 0
    while not dec.eof:
        buf = stream.read(16384)
        require(buf, "Truncated gzip stream")
        data = dec.decompress(buf)
        total += len(data)
        require(total <= limit, "Image would extend into the data partition")
        output.write(data)
    require(total == limit, "Unexpected decompressed image length")
    tail = dec.unused_data + stream.read(1024 * 1024)
    require(tail and not tail.startswith(b"\x1f\x8b") and not stream.read(1),
            "Missing or unexpected trailer")
    return total


def check_layout(f):
    f.seek(0)
    check_mbr(f.read(SECTOR))
    f.seek(PARTS[0][0] * SECTOR + 1024 + 56)
    require(f.read(2) == b"\x53\xef", "Expected ext filesystem on p1")
    f.seek(PARTS[1][0] * SECTOR)
    require(f.read(4) == b"hsqs", "Expected SquashFS on p2")


def repository_lines(data):
    return [line.strip() for line in data.decode().splitlines()
            if line.strip() and not line.lstrip().startswith("#")]


def check_repositories(cat, profile, release):
    apk_release = f"{APK_BASE}/releases/{release}"
    directory = "etc/apk/repositories.d/"
    expected = [f"{apk_release}/targets/{TARGET}/packages/packages.adb"]
    expected.extend(f"{apk_release}/packages/{APK_ARCH}/{name}/packages.adb"
                    for name in ("base", *APK_FEEDS))
    distfeeds = repository_lines(cat(directory + "distfeeds.list"))
    require(sorted(distfeeds) == sorted(expected), f"Unexpected APK repositories: {distfeeds}")
    require(not repository_lines(cat(directory + "customfeeds.list")), "Unexpected custom feed")
    defaults = cat("etc/uci-defaults/" + CHINESE_DEFAULTS).decode()
    mirror = APK_MIRRORS[profile]
    rewrite = f'sed -i.bak "s,{APK_BASE},$apk_mirror,g" "/{directory}distfeeds.list"'
    require(defaults.splitlines().count(f'\tapk_mirror="{mirror}"') == 1
            and rewrite in defaults.splitlines()
            and 'apk_mirror="$(uci -q get system.@imm_init[0].apk_mirror)"' in defaults
            and "mirrors.vsean.net" not in defaults, "Check first-boot APK mirror")
    fresh = [mirror + url.removeprefix(APK_BASE) for url in distfeeds]
    keys = ["immortalwrt-25.12.pem"]
    compat = []
    if profile == "extended":
        compat = repository_lines(cat(directory + "compat.list"))
        require(compat == [ISTORE_COMPAT], "Unexpected iStore compatibility feed")
        keys.append("istore.pem")
    for name in keys:
        require(hashlib.sha256(cat("etc/apk/keys/" + name)).hexdigest() == APK_KEYS[name],
                f"Unexpected repository public key: {name}")
    return {"distfeeds": distfeeds, "first_boot_distfeeds": fresh, "compat": compat,
            "public_key_sha256": {name: APK_KEYS[name] for name in keys}}


def probe_apk(cat, repositories):
    """Exercise the verified indexes with the build's host apk in a fresh root."""
    feeds = repositories["first_boot_distfeeds"]
    urls = feeds + repositories["compat"]
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        root = Path(tmp)
        (root / "lib/apk/db").mkdir(parents=True)
        (root / "etc/apk/keys").mkdir(parents=True)
        (root / "etc/apk/repositories.d").mkdir()
        (root / "etc/apk/world").touch()
        (root / "etc/apk/repositories.d/distfeeds.list").write_text("\n".join(feeds) + "\n")
        files = ["arch", "repositories.d/customfeeds.list"]
        if repositories["compat"]:
            files.append("repositories.d/compat.list")
        files.extend("keys/" + name for name in repositories["public_key_sha256"])
        for name in files:
            path = "etc/apk/" + name
            (root / path).write_bytes(cat(path))
        require((root / "etc/apk/arch").read_text().strip() == APK_ARCH, "Wrong APK architecture")
        try:
            run = subprocess.run([SRC / "staging_dir/host/bin/apk", "--root", root,
                                  "--timeout", "15", "update"],
                                 capture_output=True, text=True, errors="replace", timeout=120)
        except subprocess.TimeoutExpired:
            print("::warning::Host apk update timed out. Recheck live mirrors.")
            return {"status": "timeout"}
    # An outage cannot invalidate an offline image. Keep it visible in the report.
    missing = [url for url in urls if f"[{url}]" not in run.stdout]
    ok = run.returncode == 0 and not missing
    if not ok:
        print(f"::warning::Host apk update exited {run.returncode}. Unconfirmed: {missing}")
        for line in run.stderr.splitlines()[:12]:
            print("apk:", line[:300])
    else:
        print(f"Host apk update verified {len(urls)} signed indexes.")
    return {"status": "ok" if ok else "warning", "exit_code": run.returncode,
            "confirmed_count": len(urls) - len(missing), "unconfirmed": missing}


def check_firewall(text):
    sections = re.split(r"(?m)^[ \t]*config[ \t]+", text.replace("'", "").replace('"', ""))[1:]
    defaults = one((s for s in sections if re.match(r"defaults\b", s)), "firewall defaults section")
    offload = {}
    for name, expected in (("flow_offloading", "1"), ("flow_offloading_hw", "0")):
        values = re.findall(rf"(?m)^[ \t]*option[ \t]+{name}[ \t]+([^#\n]*)", defaults)
        value = one(values, name).strip()
        require(value == expected, f"Expected {name}={expected}, got {value}")
        offload[name] = int(value)
    require(any(z.startswith("zone") and re.search(r"(?m)^\s*option\s+name\s+wan\s*$", z)
                and re.search(r"(?m)^\s*option\s+input\s+REJECT\s*$", z) for z in sections),
            "Check default WAN input policy")
    return offload


def check_acme(config, firewall):
    # acme-common defaults to enabled when a cert section omits the option.
    sections = re.split(r"(?m)^[ \t]*config[ \t]+", config.replace("'", "").replace('"', ""))[1:]
    require(any(re.match(r"acme\b", s) for s in sections), "Missing ACME global settings")
    certs = [s for s in sections if re.match(r"cert\b", s)]
    for cert in certs:
        enabled = re.findall(r"(?m)^[ \t]*option[ \t]+enabled[ \t]+(\S+)", cert)
        require(enabled == ["0"], "Expected explicitly disabled ACME certificate")
    require(not re.search(r"(?im)^[^#\n]*\bacme\b", firewall), "Unexpected ACME firewall entry")
    return len(certs)


def check_ttyd(cat, profile):
    config = [s.split() for s in cat("etc/config/ttyd").decode().replace("'", "").splitlines()
              if s.strip()]
    require(config == [["config", "ttyd"], ["option", "interface", "@lan"],
                       ["option", "check_origin", "1"], ["option", "command", "/bin/login"]],
            "Check ttyd LAN and login defaults")
    init = cat("etc/init.d/ttyd").decode()
    require(all(s in init for s in ('network_is_up lan && network_get_device device lan',
                                    '-i "$device"', 'procd_add_reload_interface_trigger lan',
                                    'procd_set_param netdev "$device"', 'R5S_TTYD_LAN_IP=$addr',
                                    'procd_append_param command /usr/libexec/r5s-ttyd-login'))
            and "url_arg:+-a" not in init and re.search(r"(?m)^\s*-O\s", init),
            "Missing ttyd service restrictions")
    defaults = cat("etc/uci-defaults/zzz-r5s")
    require(b"for service in ttyd miniupnpd linkease; do" in defaults.splitlines()
            and b'/etc/init.d/$service" disable' in defaults and b"/etc/init.d/ttyd enable" not in defaults
            and b"\0login\0" in cat("bin/busybox"), "Unexpected ttyd autostart or missing login")
    page = "usr/share/ttyd/r5s-password.html"
    require(cat(page) == (ROOT / "patches/ttyd/r5s-password.html").read_bytes()
            and ("/" + page).encode() in cat("usr/bin/ttyd"),
            "Missing ttyd password notice or unpatched terminal binary")
    terminal = cat("www/luci-static/resources/view/ttyd/term.js")
    require(all(value in terminal for value in (b"service('enabled')", b"/etc/init.d/ttyd",
                                                "开启终端并设为自启".encode(),
                                                "关闭终端并取消自启".encode())),
            "Check LuCI terminal controls")
    if profile == "extended":
        quickstart_page = cat("usr/lib/lua/luci/view/quickstart/main.htm")
        require(b"[ -x /etc/init.d/ttyd ]" in quickstart_page and
                b"/etc/init.d/ttyd running" in quickstart_page,
                "Check QuickStart terminal detection")


def check_root(raw, profile, selection, release):
    def cat(path):
        return subprocess.check_output(["unsquashfs", "-offset", str(PARTS[1][0] * SECTOR),
                                        "-cat", raw, path])

    for rel in OVERLAY_SCRIPTS:
        require(cat(rel) == (ROOT / "overlay" / rel).read_bytes(), f"Changed or missing {rel}")
    check_ttyd(cat, profile)
    init = cat("etc/init.d/dockerd").decode()
    for name in ("boot", "start_service", "reload_service"):
        require(name + "() {\n\t" + GUARD in init, f"Missing Docker guard on {name}")
    if profile == "extended":
        require(selection["quickstart"]["release"] == release, "Wrong QuickStart APK release")
        quickstart.check_image(cat, selection["quickstart"])
        require(cat("etc/uci-defaults/linkease-fw") == NO_RULE.encode(),
                "Unexpected LinkEase firewall defaults")
    digest = hashlib.sha256(cat("etc/openclash/core/clash_meta")).hexdigest()
    require(digest == selection["smart_binary_sha256"], "Smart core in image does not match")
    firewall = cat("etc/config/firewall").decode()
    offload = check_firewall(firewall)
    certs = check_acme(cat("etc/config/acme").decode(), firewall)
    repositories = check_repositories(cat, profile, release)
    return repositories, offload, probe_apk(cat, repositories), certs


def one(items, label):
    items = list(items)
    require(len(items) == 1, f"Expected one {label}, found {len(items)}")
    return items[0]


def check_version(info, fw, release):
    require(info["version_number"] == fw["version"] == release, "Wrong firmware release")
    require(info["version_code"] == fw["revision"], "Inconsistent firmware revision")


def check_profile(info, image):
    require(info["target"] == TARGET, "Wrong target")
    require(set(info["profiles"]) == {PROFILE}, "Unexpected device selection")
    device = info["profiles"][PROFILE]
    require(DEVICE in device["supported_devices"], "Incompatible board")
    record = one((r for r in device["images"] if r["name"] == image.name), "profile image")
    require(record["type"] == "sysupgrade" and record["filesystem"] == "squashfs",
            "Wrong image type")
    require(record["size"] == image.stat().st_size and record["sha256"] == sha256(image),
            "Image size or hash mismatch")


def check_manifest(text, profile, lock):
    installed = {}
    for line in text.splitlines():
        if line.strip():
            name, ver = line.split(" - ", 1)
            require(name not in installed, f"Duplicate package {name}")
            installed[name] = ver.strip()
    check_profile_packages(profile, installed)
    expected = set(packages(profile)) | {"kernel", "tini"}
    missing = sorted(expected - installed.keys())
    require(not missing, f"Missing from final manifest: {missing}")
    for name, minimum in [("kernel", (6, 12, 122)), ("dropbear", (2026, 95))]:
        ver = version_tuple(re.split("[~-]", installed[name])[0])
        require(ver >= minimum, f"Check {name} version {ver}")
        if name == "kernel":
            require(ver[:2] == (6, 12), "Unexpected kernel series")
    for name, entry in {**lock["runtime"], "tini": ["0.19.0"]}.items():
        require(installed[name].split("-r")[0] == entry[0], f"Unexpected runtime {name}")
    if profile == "extended":
        require(installed["ttyd"] == "1.7.7-r2", "Expected the R5S LAN-only ttyd package")
        version = lock["quickstart"]["version"]
        require(installed["quickstart"] == version + "-r2" and
                installed["luci-app-quickstart"] == version + "-r1", "Unexpected QuickStart package")
    return installed


def check_kmods(target, installed):
    kernel = installed["kernel"]
    wanted = {name: ver for name, ver in installed.items() if name.startswith("kmod-")}
    require(wanted, "No kernel modules found")
    found = {}
    for index in target.rglob("Packages.manifest"):
        for stanza in index.read_text().strip().split("\n\n"):
            data = dict(row.split(": ", 1) for row in stanza.splitlines() if ": " in row)
            name = data.get("Package")
            if name not in wanted or data.get("Version") != wanted[name]:
                continue
            deps = re.split(r"[,\s]+", data.get("Depends", ""))
            require(f"kernel={kernel}" in deps, f"Kernel ABI mismatch for {name}")
            apk = index.parent / f"{name}-{wanted[name]}.apk"
            require(apk.is_file() and apk.stat().st_size > 0, f"Missing {apk.name}")
            found[name] = apk
    require(wanted.keys() == found.keys(), f"Missing module APKs: {sorted(wanted.keys() - found.keys())}")
    return found


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("profile", choices=[EDITION])
    profile = parser.parse_args().profile
    target = SRC / "bin/targets" / TARGET
    selection = read_json(BUILD / "selection.json")
    require(selection["profile"] == profile, "Wrong selection")
    validate_config((SRC / ".config").read_text(), profile)
    image = one(target.glob(f"*-rockchip-armv8-{PROFILE}-squashfs-sysupgrade.img.gz"), "R5S image")
    manifest = one((f for f in target.glob("*.manifest") if f.name != "Packages.manifest"), "manifest")
    info = read_json(target / "profiles.json")
    check_profile(info, image)
    lock = read_json(BUILD / "lock.json")
    release = lock["release"]
    metadata = BUILD / "fwtool.json"
    subprocess.run([SRC / "staging_dir/host/bin/fwtool", "-i", metadata, image], check=True)
    fw = read_json(metadata)
    require(DEVICE in fw["supported_devices"], "Incompatible fwtool metadata")
    check_version(info, fw["version"], release)
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        raw = Path(tmp) / "r5s.img"
        with image.open("rb") as stream, raw.open("w+b") as f:
            length = unpack(stream, f)
            check_layout(f)
        repositories, offload, probe, certs = check_root(raw, profile, selection, release)
    installed = check_manifest(manifest.read_text(), profile, lock)
    modules = check_kmods(target, installed)
    OUT.mkdir()
    for path in (image, manifest, metadata, target / "profiles.json", BUILD / "lock.json",
                 BUILD / "selection.json"):
        shutil.copyfile(path, OUT / path.name)
    shutil.copyfile(SRC / ".config", OUT / "resolved.config")
    with tarfile.open(OUT / "kmods.tar", "w", dereference=True) as tar:
        for _, path in sorted(modules.items()):
            tar.add(path, arcname=path.name, recursive=False)
    expected = set(packages(profile))
    write_json(OUT / "package-report.json", {
        "selected": {n: installed[n] for n in sorted(expected)},
        "other_installed": sorted(installed.keys() - expected),
        "profile": profile,
        "missing": sorted(expected - installed.keys()),
    })
    summary = {
        "release": release, "revision": info["version_code"],
        "board": DEVICE, "partitions_start_length_sectors": PARTS, "image_bytes": length,
        "first_excluded_sector": length // SECTOR, "kernel": installed["kernel"],
        "dropbear": installed["dropbear"], "verified_module_count": len(modules),
        "acme_defaults": {"disabled_certificates": certs, "enabled_certificates": 0},
        "ttyd_defaults": {"version": installed["ttyd"], "interface": "@lan", "port": 7681,
                          "autostart": False, "login": "/bin/login"},
        "package_count": len(installed), "profile": profile,
        "apk_repositories": repositories,
        "quickstart": selection["quickstart"],
        "host_apk_update": probe,
        "firewall_defaults": offload,
    }
    write_json(OUT / "verification.json", summary)
    checksums = "".join(f"{sha256(p)}  {p.name}\n" for p in sorted(OUT.iterdir()))
    (OUT / "SHA256SUMS").write_text(checksums)
    print(summary)
    print(checksums)


if __name__ == "__main__":
    main()
