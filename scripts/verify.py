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

from common import (APK_ARCH, APK_BASE, APK_FEEDS, BUILD, DEVICE, PROFILE, ROOT, SRC, TARGET,
                    packages, read_json, require, sha256, validate_config, version_tuple, write_json)
from prepare import CHINESE_DEFAULTS, GUARD, NO_RULE, check_openvpn

SECTOR = 512
PARTS = [(65536, 32768), (131072, 4194304)]
END = 4325376 * SECTOR
OUT = ROOT / "out"
APK_RELEASE = f"{APK_BASE}/releases/25.12-SNAPSHOT"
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


def check_repositories(cat, profile):
    directory = "etc/apk/repositories.d/"
    expected = [f"{APK_RELEASE}/targets/{TARGET}/packages/packages.adb"]
    expected.extend(f"{APK_RELEASE}/packages/{APK_ARCH}/{name}/packages.adb"
                    for name in ("base", *APK_FEEDS))
    distfeeds = repository_lines(cat(directory + "distfeeds.list"))
    require(sorted(distfeeds) == sorted(expected), f"Unexpected APK repositories: {distfeeds}")
    require(not repository_lines(cat(directory + "customfeeds.list")), "Unexpected custom feed")
    defaults = cat("etc/uci-defaults/" + CHINESE_DEFAULTS).decode()
    require(f'\tapk_mirror="{APK_BASE}"' in defaults.splitlines()
            and "mirrors.vsean.net" not in defaults, "Check first-boot APK mirror")
    keys = ["immortalwrt-25.12.pem"]
    compat = []
    if profile == "extended":
        compat = repository_lines(cat(directory + "compat.list"))
        require(compat == [ISTORE_COMPAT], "Unexpected iStore compatibility feed")
        keys.append("istore.pem")
    for name in keys:
        require(hashlib.sha256(cat("etc/apk/keys/" + name)).hexdigest() == APK_KEYS[name],
                f"Unexpected repository public key: {name}")
    return {"distfeeds": distfeeds, "compat": compat,
            "public_key_sha256": {name: APK_KEYS[name] for name in keys}}


def probe_apk(cat, repositories):
    """Exercise the verified indexes with the build's host apk in a fresh root."""
    urls = repositories["distfeeds"] + repositories["compat"]
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        root = Path(tmp)
        (root / "lib/apk/db").mkdir(parents=True)
        (root / "etc/apk/keys").mkdir(parents=True)
        (root / "etc/apk/repositories.d").mkdir()
        (root / "etc/apk/world").touch()
        files = ["arch", "repositories.d/distfeeds.list", "repositories.d/customfeeds.list"]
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


def check_root(raw, profile, selection):
    def cat(path):
        return subprocess.check_output(["unsquashfs", "-offset", str(PARTS[1][0] * SECTOR),
                                        "-cat", raw, path])

    for rel in ("usr/libexec/r5s-docker-check", "etc/uci-defaults/zzz-r5s"):
        require(cat(rel) == (ROOT / "overlay" / rel).read_bytes(), f"Changed or missing {rel}")
    init = cat("etc/init.d/dockerd").decode()
    for name in ("boot", "start_service", "reload_service"):
        require(name + "() {\n\t" + GUARD in init, f"Missing Docker guard on {name}")
    if profile == "extended":
        require(cat("etc/uci-defaults/linkease-fw") == NO_RULE.encode(),
                "Unexpected LinkEase firewall defaults")
        require(cat("etc/uci-defaults/openvpn") == NO_RULE.encode(),
                "Unexpected OpenVPN firewall defaults")
        check_openvpn(cat("etc/config/openvpn").decode())
    digest = hashlib.sha256(cat("etc/openclash/core/clash_meta")).hexdigest()
    require(digest == selection["smart_binary_sha256"], "Smart core in image does not match")
    offload = check_firewall(cat("etc/config/firewall").decode())
    repositories = check_repositories(cat, profile)
    return repositories, offload, probe_apk(cat, repositories)


def one(items, label):
    items = list(items)
    require(len(items) == 1, f"Expected one {label}, found {len(items)}")
    return items[0]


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


def check_manifest(text, profile, runtime):
    installed = {}
    for line in text.splitlines():
        if line.strip():
            name, ver = line.split(" - ", 1)
            require(name not in installed, f"Duplicate package {name}")
            installed[name] = ver.strip()
    expected = set(packages(profile)) | {"kernel", "tini"}
    missing = sorted(expected - installed.keys())
    require(not missing, f"Missing from final manifest: {missing}")
    for name, minimum in [("kernel", (6, 12, 121)), ("dropbear", (2026, 95))]:
        ver = version_tuple(re.split("[~-]", installed[name])[0])
        require(ver >= minimum, f"Check {name} version {ver}")
        if name == "kernel":
            require(ver[:2] == (6, 12), "Unexpected kernel series")
    for name, entry in {**runtime, "tini": ["0.19.0"]}.items():
        require(installed[name].split("-r")[0] == entry[0], f"Unexpected runtime {name}")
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
    parser.add_argument("profile", choices=["base", "extended"])
    profile = parser.parse_args().profile
    target = SRC / "bin/targets" / TARGET
    selection = read_json(BUILD / "selection.json")
    require(selection["profile"] == profile, "Wrong selection")
    validate_config((SRC / ".config").read_text(), profile)
    image = one(target.glob(f"*-rockchip-armv8-{PROFILE}-squashfs-sysupgrade.img.gz"), "R5S image")
    manifest = one((f for f in target.glob("*.manifest") if f.name != "Packages.manifest"), "manifest")
    check_profile(read_json(target / "profiles.json"), image)
    metadata = BUILD / "fwtool.json"
    subprocess.run([SRC / "staging_dir/host/bin/fwtool", "-i", metadata, image], check=True)
    require(DEVICE in read_json(metadata)["supported_devices"], "Incompatible fwtool metadata")
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        raw = Path(tmp) / "r5s.img"
        with image.open("rb") as stream, raw.open("w+b") as f:
            length = unpack(stream, f)
            check_layout(f)
        repositories, offload, probe = check_root(raw, profile, selection)
    installed = check_manifest(manifest.read_text(), profile, read_json(BUILD / "lock.json")["runtime"])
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
        "extended_not_selected": sorted(set(packages("extended")) - expected),
        "missing": sorted(expected - installed.keys()),
    })
    summary = {
        "board": DEVICE, "partitions_start_length_sectors": PARTS, "image_bytes": length,
        "first_excluded_sector": length // SECTOR, "kernel": installed["kernel"],
        "dropbear": installed["dropbear"], "verified_module_count": len(modules),
        "package_count": len(installed), "profile": profile,
        "apk_repositories": repositories,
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
