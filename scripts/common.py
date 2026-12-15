"""Shared paths and validation, usable by the offline tests on Python 3.11+."""
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
SRC = BUILD / "src"
CONFIG = ROOT / "config"
LOCK = CONFIG / "sources.lock.json"
PROFILE = "friendlyarm_nanopi-r5s"
DEVICE = "friendlyarm,nanopi-r5s"
TARGET = "rockchip/armv8"
BRANCH = "openwrt-25.12"
APK_BASE = "https://downloads.immortalwrt.org"
APK_ARCH = "aarch64_generic"
APK_FEEDS = ("luci", "packages", "routing", "telephony")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def packages(profile):
    require(profile in ("base", "extended"), "Invalid profile")
    names = []
    for part in (["base", "extended"] if profile == "extended" else ["base"]):
        for line in (CONFIG / (part + ".packages")).read_text().splitlines():
            names.extend(line.partition("#")[0].split())
    require(all(re.fullmatch(r"[A-Za-z0-9_.+-]+", n) for n in names), "Invalid package name")
    require(len(names) == len(set(names)), "Duplicate package")
    return sorted(names)


def requested_config(profile):
    return (CONFIG / "r5s.config").read_text().rstrip() + "\n" + "".join(
        f"CONFIG_PACKAGE_{n}=y\n" for n in packages(profile)
    )


def validate_config(text, profile):
    lines = set(text.splitlines())
    needed = {
        "CONFIG_TARGET_rockchip=y", "CONFIG_TARGET_rockchip_armv8=y",
        f"CONFIG_TARGET_rockchip_armv8_DEVICE_{PROFILE}=y",
        "CONFIG_TARGET_KERNEL_PARTSIZE=16", "CONFIG_TARGET_ROOTFS_PARTSIZE=2048",
        "CONFIG_TARGET_ROOTFS_SQUASHFS=y", "CONFIG_USE_APK=y",
        "CONFIG_SIGNED_PACKAGES=y", "CONFIG_PACKAGE_openwrt-keyring=y", "CONFIG_PER_FEED_REPO=y",
        "# CONFIG_FEED_video is not set",
        "CONFIG_JSON_OVERVIEW_IMAGE_INFO=y", "CONFIG_DOCKER_STO_EXT4=y",
        "CONFIG_PACKAGE_xz-utils=y", "CONFIG_PACKAGE_TAR_XZ=y", "CONFIG_PACKAGE_TAR_GZIP=y",
        "CONFIG_KERNEL_CGROUPS=y", "CONFIG_KERNEL_NAMESPACES=y",
        "CONFIG_KERNEL_MEMCG=y", "CONFIG_KERNEL_SECCOMP=y",
    }
    needed.update(f"CONFIG_FEED_{name}=y" for name in APK_FEEDS)
    if profile == "extended":
        needed.update({"CONFIG_KERNEL_DEBUG_INFO_BTF=y", "CONFIG_KERNEL_BPF_EVENTS=y"})
    needed.update(f"CONFIG_PACKAGE_{n}=y" for n in packages(profile))
    missing = sorted(needed - lines)
    forbidden = sorted(line for line in lines if line in {
        "CONFIG_TARGET_ROOTFS_EXT4FS=y", "CONFIG_TARGET_ROOTFS_EROFS=y",
        "CONFIG_TARGET_MULTI_PROFILE=y", "CONFIG_PACKAGE_dnsmasq=y", "CONFIG_PACKAGE_ip-tiny=y",
        "CONFIG_KERNEL_DEBUG_INFO_REDUCED=y", "CONFIG_BUILDBOT=y", "CONFIG_FEED_video=y",
    } or (line.startswith("CONFIG_TARGET_rockchip_armv8_DEVICE_") and line.endswith("=y")
          and line not in needed))
    require(not missing and not forbidden,
            f"Configuration mismatch. Missing: {missing}. Conflicts: {forbidden}")


def version_tuple(s):
    require(re.fullmatch(r"\d+(?:\.\d+)+", s), f"Unsupported version string {s}")
    return tuple(map(int, s.split(".")))
