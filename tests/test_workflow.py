"""Offline fixtures only. No network, root privileges, make or device access."""
import gzip
import hashlib
import io
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import common as c
import prepare
import verify


class RecipeTests(unittest.TestCase):
    def test_manual_only(self):
        workflow = (c.ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
        triggers = workflow.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertEqual(re.findall(r"^  (\w+):", triggers, re.M), ["workflow_dispatch"])
        self.assertIn("default: check", triggers.split("      source:")[0])
        self.assertIn("inputs.mode == 'build'", workflow)
        self.assertNotIn("write-all", workflow)
        self.assertNotIn(": write", workflow)
        for action in re.findall(r"uses: (\S+)", workflow):
            self.assertRegex(action, r"^actions/[\w-]+(?:/(?:restore|save))?@[0-9a-f]{40}$")
        stages = re.findall(r"run: bash scripts/build\.sh (\w+)", workflow)
        self.assertEqual(stages, ["download", "prepare", "world"])

    def test_source_release(self):
        lock = prepare.resolve("locked")
        self.assertEqual(lock["release"], "25.12.3")
        self.assertEqual(lock["official"]["immortalwrt"][1],
                         "cc895f1679a728eb0a7eb8d4bdfd936252ee95a5")
        with patch.object(prepare, "git", return_value="a" * 40 + "\trefs/heads/openwrt-25.12"):
            self.assertEqual(prepare.resolve("latest")["release"], "25.12-SNAPSHOT")
        mk = ("VERSION_NUMBER:=$(if $(VERSION_NUMBER),$(VERSION_NUMBER),25.12.3)\n"
              "VERSION_REPO:=$(if $(VERSION_REPO),$(VERSION_REPO),"
              "https://downloads.immortalwrt.org/releases/25.12.3)\n")
        feeds = prepare.feed_config(lock)
        prepare.check_release(lock, mk, feeds)
        for bad in (mk.replace("25.12.3", "25.12-SNAPSHOT", 1),
                    mk.replace("releases/25.12.3", "releases/25.12-SNAPSHOT")):
            with self.assertRaises(ValueError):
                prepare.check_release(lock, bad, feeds)
        with self.assertRaises(ValueError):
            prepare.check_release(lock, mk, feeds.replace("^", "^bad", 1))
        lock["release"] = "25.12-SNAPSHOT"
        prepare.check_release(lock, mk.replace("25.12.3", lock["release"]), "branch feeds")

    def test_inputs(self):
        lock = prepare.resolve("locked")
        self.assertEqual(set(lock["official"]), {"immortalwrt", "packages", "luci",
                                                 "routing", "telephony", "video"})
        self.assertEqual(lock["runtime"]["dockerd"][0], lock["runtime"]["docker"][0])
        for entry in lock["runtime"].values():
            self.assertRegex(entry[1], "^[a-f0-9]{64}$")
        self.assertRegex(lock["smart"]["sha256"], "^[a-f0-9]{64}$")
        self.assertRegex(lock["smart"]["url"], r"/[a-f0-9]{40}/master/smart/")
        for profile in ("base", "extended"):
            config = c.requested_config(profile)
            c.validate_config(config, profile)
            for key in ("CONFIG_PACKAGE_dockerd=y", "CONFIG_TARGET_ROOTFS_PARTSIZE=2048",
                        "CONFIG_PACKAGE_tar=y", "CONFIG_PACKAGE_xz-utils=y",
                        "CONFIG_PACKAGE_TAR_XZ=y", "CONFIG_PACKAGE_TAR_GZIP=y"):
                with self.assertRaises(ValueError):
                    c.validate_config(config.replace(key, ""), profile)

    def test_extended_defconfig_prerequisites(self):
        config = c.requested_config("extended")
        disabled = "# CONFIG_KERNEL_DEBUG_INFO_REDUCED is not set"
        self.assertIn(disabled, config.splitlines())
        for key in ("CONFIG_KERNEL_DEBUG_INFO_BTF=y", "CONFIG_PACKAGE_luci-app-store=y",
                    "CONFIG_PACKAGE_luci-app-quickstart=y"):
            with self.assertRaises(ValueError):
                c.validate_config(config.replace(key, ""), "extended")
        with self.assertRaises(ValueError):
            c.validate_config(config.replace(disabled, "CONFIG_KERNEL_DEBUG_INFO_REDUCED=y"),
                              "extended")

    def test_first_boot_mirror(self):
        upstream = ('apk_mirror="$(uci -q get system.@imm_init[0].apk_mirror)"\n'
                    'if [ -z "$apk_mirror" ]; then\n'
                    '\tapk_mirror="https://mirrors.vsean.net/openwrt"\nfi\n')
        patched = prepare.patch_default_mirror(upstream)
        self.assertEqual(patched, upstream.replace("https://mirrors.vsean.net/openwrt", c.APK_BASE))
        self.assertEqual(prepare.patch_default_mirror(upstream, "extended"),
                         upstream.replace("https://mirrors.vsean.net/openwrt",
                                          "https://mirrors.pku.edu.cn/immortalwrt"))
        for unexpected in (patched, upstream + upstream):
            with self.assertRaises(ValueError):
                prepare.patch_default_mirror(unexpected)
        config = c.requested_config("extended")
        for key in ("CONFIG_PACKAGE_openwrt-keyring=y", "CONFIG_SIGNED_PACKAGES=y",
                    "CONFIG_FEED_luci=y", "# CONFIG_FEED_video is not set"):
            with self.assertRaises(ValueError):
                c.validate_config(config.replace(key, ""), "extended")

    def test_factory_flow_offloading(self):
        upstream = ("@@ -5,6 +5,10 @@ config defaults\n"
                    "+\toption flow_offloading\t1\n"
                    "+\toption flow_offloading_hw\t1\n"
                    "+\toption fullcone\t\t1\n"
                    "+\toption fullcone6\t0\n")
        patched = prepare.patch_flow_offloading(upstream)
        self.assertEqual(patched, upstream.replace("flow_offloading_hw\t1", "flow_offloading_hw\t0"))
        for unexpected in (patched, upstream + upstream, upstream.replace("flow_offloading\t1",
                                                                          "flow_offloading\t0")):
            with self.assertRaises(ValueError):
                prepare.patch_flow_offloading(unexpected)

    def test_containerd_embedded_version(self):
        locked = c.read_json(c.LOCK)["runtime"]["containerd"]
        self.assertEqual(locked[0], "2.3.3")
        start = "GO_PKG_INSTALL_EXTRA:=\\\n"
        rest = ("\tvendor/google.golang.org/protobuf/internal/editiondefaults/editions_defaults.binpb \\\n"
                "\tMakefile \\\n\tvendor/modules.txt\n")
        old = start + rest
        fixed = prepare.include_nri_info(old)
        self.assertEqual(fixed, start + "\tvendor/github.com/containerd/nri/pkg/version/info/none \\\n" + rest)
        self.assertEqual(prepare.include_nri_info(fixed), fixed)
        for unexpected in (rest, old + old):
            with self.assertRaises(ValueError):
                prepare.include_nri_info(unexpected)

    def test_personal_vpn_selection(self):
        base, extended = (set(c.packages(p)) for p in ("base", "extended"))
        wg = {"luci-proto-wireguard", "wireguard-tools", "kmod-wireguard"}
        self.assertEqual(base - extended, wg)
        self.assertTrue({"luci-app-quickstart", "luci-app-homeproxy", "kmod-tun",
                         "luci-app-openclash", "luci-app-store"} <= extended)
        config = c.requested_config("extended")
        for name in wg | {"luci-app-openvpn", "luci-app-openvpn-server", "openvpn-openssl",
                          "openvpn-easy-rsa", "kmod-ovpn-backports", "tailscale",
                          "luci-app-tailscale-community", "luci-i18n-tailscale-community-zh-cn"}:
            self.assertNotIn(name, extended)
            self.assertIn(f"# CONFIG_PACKAGE_{name} is not set", config.splitlines())
        c.validate_config(config + "CONFIG_WOLFSSL_HAS_OPENVPN=y\n", "extended")
        for option in ("kmod-wireguard=y", "openvpn-mbedtls=m", "luci-i18n-openvpn-zh-cn=y",
                       "kmod-ovpn-backports=y", "rpcd-mod-wireguard=y", "tailscale=y",
                       "tailscaled=m", "luci-app-tailscale-community=y", "luci-i18n-tailscale-community-zh-cn=y"):
            with self.subTest(option=option), self.assertRaisesRegex(ValueError, "Unexpected VPN"):
                c.validate_config(config + f"CONFIG_PACKAGE_{option}\n", "extended")

    def test_overlay_allowlist(self):
        overlay = c.ROOT / "overlay"
        self.assertEqual({f.relative_to(overlay).as_posix() for f in overlay.rglob("*") if f.is_file()},
                         set(c.OVERLAY_SCRIPTS))
        self.assertIn("usr/libexec/r5s-ttyd-login", c.OVERLAY_SCRIPTS)
        self.assertTrue({"ttyd", "luci-app-ttyd"} <= set(c.packages("extended")))

    def test_changes_are_guarded(self):
        entry = c.read_json(c.LOCK)["runtime"]["dockerd"]
        original = ("PKG_VERSION:=29.6.1\nPKG_RELEASE:=2\nPKG_HASH:=old\n"
                    "PKG_GIT_SHORT_COMMIT:=aabbccd # old\n")
        updated = prepare.patch_recipe(original, entry)
        self.assertIn(entry[1], updated)
        self.assertIn("PKG_GIT_SHORT_COMMIT:=" + entry[2], updated)
        self.assertEqual(prepare.patch_recipe(updated, entry), updated)
        for broken in (original.replace("29.6.1", "99.0.0"), original + original):
            with self.assertRaises(ValueError):
                prepare.patch_recipe(broken, entry)
        init = "boot() {\n}\nstart_service() {\n}\nreload_service() {\n}\n"
        self.assertEqual(prepare.guard_init(init).count(prepare.GUARD), 3)
        with self.assertRaises(ValueError):
            prepare.guard_init(init.replace("boot(", "other("))


class ImageTests(unittest.TestCase):
    def test_factory_acme(self):
        config = "config acme\nconfig cert 'example'\n option enabled '0'\n"
        self.assertEqual(verify.check_acme(config, "config defaults\n"), 1)
        for bad in (config.replace("'0'", "'1'"), config + "config cert\n",
                    config + " option enabled '1'\n"):
            with self.assertRaises(ValueError):
                verify.check_acme(bad, "")
        with self.assertRaises(ValueError):
            verify.check_acme(config, "config rule\n option name 'Allow-ACME'\n")

    def test_ttyd_image(self):
        files = {
            "etc/config/ttyd": b"config ttyd\n option interface '@lan'\n option check_origin '1'\n"
                               b" option command '/bin/login'\n",
            "etc/init.d/ttyd": b"network_is_up lan && network_get_device device lan\n"
                               b' -i "$device"\n -O \nprocd_add_reload_interface_trigger lan\n'
                               b'procd_set_param netdev "$device"\nR5S_TTYD_LAN_IP=$addr\n'
                               b"procd_append_param command /usr/libexec/r5s-ttyd-login\n",
            "etc/uci-defaults/zzz-r5s": (c.ROOT / "overlay/etc/uci-defaults/zzz-r5s").read_bytes(),
            "bin/busybox": b"\x00login\x00",
            "usr/share/ttyd/r5s-password.html": (c.ROOT / "patches/ttyd/r5s-password.html").read_bytes(),
            "usr/bin/ttyd": b"/usr/share/ttyd/r5s-password.html",
            "www/luci-static/resources/view/ttyd/term.js": (c.ROOT / "patches/ttyd/term.js").read_bytes(),
        }
        verify.check_ttyd(files.__getitem__, "base")
        files["usr/lib/lua/luci/view/quickstart/main.htm"] = b"[ -x /etc/init.d/ttyd ] /etc/init.d/ttyd running"
        verify.check_ttyd(files.__getitem__, "extended")
        for path in tuple(files):
            with self.subTest(path=path), patch.dict(files, {path: b""}), self.assertRaises(ValueError):
                verify.check_ttyd(files.__getitem__, "extended")
        key = "etc/uci-defaults/zzz-r5s"
        with patch.dict(files, {key: b"# ttyd is disabled\n"}), self.assertRaises(ValueError):
            verify.check_ttyd(files.__getitem__, "extended")
        config = "etc/config/ttyd"
        for bad in (files[config].replace(b"@lan", b"@wan"),
                    files[config].replace(b"/bin/login", b"/bin/sh"),
                    files[config] + b"option url_arg '1'\n"):
            with patch.dict(files, {config: bad}), self.assertRaises(ValueError):
                verify.check_ttyd(files.__getitem__, "base")

    def test_firewall_defaults(self):
        software = "\toption flow_offloading\t1\n"
        hardware = "\toption flow_offloading_hw\t0\n"
        wan = "config zone\n\toption name 'wan'\n\toption input REJECT\n"
        config = "config defaults\n" + software + hardware + wan
        self.assertEqual(verify.check_firewall(config),
                         {"flow_offloading": 1, "flow_offloading_hw": 0})
        for broken in (config.replace(software, "# " + software), config.replace("1", "0"),
                       config.replace("0", "1"), config.replace(hardware, "") + hardware,
                       config.replace(software, software * 2), config + "config defaults\n",
                       config.replace("REJECT", "ACCEPT")):
            with self.assertRaises(ValueError):
                verify.check_firewall(broken)

    def test_apk_repositories(self):
        release = "25.12.3"
        root = "https://downloads.immortalwrt.org/releases/25.12.3"
        urls = [root + "/targets/rockchip/armv8/packages/packages.adb"]
        urls.extend(f"{root}/packages/aarch64_generic/{feed}/packages.adb"
                    for feed in ["base", "luci", "packages", "routing", "telephony"])
        files = {
            "distfeeds.list": "\n".join(urls).encode(),
            "customfeeds.list": b"# example only\n",
            "compat.list": verify.ISTORE_COMPAT.encode(),
            "99-default-settings-chinese": (
                b'apk_mirror="$(uci -q get system.@imm_init[0].apk_mirror)"\n'
                b'\tapk_mirror="https://downloads.immortalwrt.org"\n'
                b'sed -i.bak "s,https://downloads.immortalwrt.org,$apk_mirror,g" '
                b'"/etc/apk/repositories.d/distfeeds.list"\n'),
            "immortalwrt-25.12.pem": b"key1",
            "istore.pem": b"key2",
        }
        keys = {n: hashlib.sha256(files[n]).hexdigest() for n in verify.APK_KEYS}

        def read(path):
            return files[Path(path).name]

        with patch.dict(verify.APK_KEYS, keys):
            base = verify.check_repositories(read, "base", release)
            self.assertEqual(base["compat"], [])
            self.assertEqual(base["first_boot_distfeeds"], urls)
            with self.assertRaises(ValueError):
                verify.check_repositories(read, "extended", release)
            key = "99-default-settings-chinese"
            files[key] = files[key].replace(c.APK_BASE.encode(), c.APK_MIRRORS["extended"].encode(), 1)
            result = verify.check_repositories(read, "extended", release)
            self.assertEqual(result["distfeeds"], urls)
            self.assertEqual(result["first_boot_distfeeds"], [
                u.replace(c.APK_BASE, "https://mirrors.pku.edu.cn/immortalwrt") for u in urls])
            snapshot = [url.replace(release, "25.12-SNAPSHOT") for url in urls]
            with patch.dict(files, {"distfeeds.list": "\n".join(snapshot).encode()}):
                result = verify.check_repositories(read, c.EDITION, "25.12-SNAPSHOT")
                self.assertEqual(result["distfeeds"], snapshot)
            with self.assertRaises(ValueError):
                verify.check_repositories(read, c.EDITION, "25.12-SNAPSHOT")
            for bad in (snapshot, [snapshot[0], *urls[1:]], urls[:-1], urls + [urls[1].replace("/base/", "/video/")],
                        urls + [urls[0]], [s.replace("immortalwrt", "openwrt") for s in urls]):
                with patch.dict(files, {"distfeeds.list": "\n".join(bad).encode()}):
                    with self.assertRaises(ValueError):
                        verify.check_repositories(read, "extended", release)
            for name in files:
                with patch.dict(files, {name: b"unexpected"}):
                    with self.assertRaises(ValueError):
                        verify.check_repositories(read, "extended", release)

    def test_host_apk_probe(self):
        files = {"arch": b"aarch64_generic\n", "distfeeds.list": b"https://a/packages.adb\n",
                 "customfeeds.list": b"# empty\n", "compat.list": b"https://b/packages.adb\n",
                 "key.pem": b"public key"}
        repo = {"distfeeds": ["https://a/packages.adb"], "compat": ["https://b/packages.adb"],
                "first_boot_distfeeds": ["https://mirror/immortalwrt/packages.adb"],
                "public_key_sha256": {"key.pem": "checked"}}
        urls = repo["first_boot_distfeeds"] + repo["compat"]

        def read(path):
            return files[Path(path).name]

        def update(args, **kwargs):
            root = args[2]
            self.assertEqual(args[0].name, "apk")
            self.assertEqual(args[1], "--root")
            self.assertEqual(args[-1], "update")
            self.assertNotIn("--allow-untrusted", args)
            self.assertTrue((root / "lib/apk/db").is_dir())
            self.assertEqual((root / "etc/apk/keys/key.pem").read_bytes(), files["key.pem"])
            self.assertEqual((root / "etc/apk/repositories.d/compat.list").read_bytes(),
                             files["compat.list"])
            self.assertEqual((root / "etc/apk/repositories.d/distfeeds.list").read_text(),
                             "https://mirror/immortalwrt/packages.adb\n")
            return subprocess.CompletedProcess(args, 0, "".join(f"[{url}]\n" for url in urls), "")

        with tempfile.TemporaryDirectory() as tmp, patch.object(verify, "BUILD", Path(tmp)), \
                patch("subprocess.run") as run, patch("builtins.print"):
            run.side_effect = update
            self.assertEqual(verify.probe_apk(read, repo)["confirmed_count"], 2)
            self.assertFalse(list(Path(tmp).iterdir()))
            urls.pop()
            self.assertEqual(verify.probe_apk(read, repo)["unconfirmed"], repo["compat"])
            run.side_effect = subprocess.TimeoutExpired("apk", 120)
            self.assertEqual(verify.probe_apk(read, repo)["status"], "timeout")
            with patch.dict(files, {"arch": b"x86_64\n"}), self.assertRaises(ValueError):
                verify.probe_apk(read, repo)

    @staticmethod
    def mbr():
        table = bytearray(512)
        table[510:] = b"\x55\xaa"
        for i, (start, size) in enumerate([(65536, 32768), (131072, 4194304)]):
            table[450 + i * 16] = 0x83
            struct.pack_into("<II", table, 454 + i * 16, start, size)
        return table

    def test_partition_boundaries(self):
        table = self.mbr()
        verify.check_mbr(table)
        self.assertEqual(verify.END // 512, 4325376)
        for pos in (450, 454, 458, 466, 470, 474, 482, 498, 511):
            broken = table.copy()
            broken[pos] ^= 1
            with self.assertRaises(ValueError):
                verify.check_mbr(broken)

    def test_filesystems(self):
        with tempfile.TemporaryFile() as f:
            f.write(self.mbr())
            f.seek(65536 * 512 + 1080)
            f.write(b"\x53\xef")
            f.seek(131072 * 512)
            f.write(b"hsqs")
            verify.check_layout(f)
            f.seek(131072 * 512)
            f.write(b"xxxx")
            with self.assertRaises(ValueError):
                verify.check_layout(f)

    def test_gzip_with_metadata(self):
        member = gzip.compress(bytes(8192))
        self.assertEqual(verify.unpack(io.BytesIO(member + b"metadata"), io.BytesIO(), 8192), 8192)
        for blob, bound in [(member, 8192), (member + member, 8192), (member[:-5], 8192),
                            (member + b"metadata", 8191), (member + b"metadata", 8193)]:
            with self.assertRaises(ValueError):
                verify.unpack(io.BytesIO(blob), io.BytesIO(), bound)

    def test_profile_and_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "fixture"
            image.write_bytes(b"test")
            entry = {"name": image.name, "size": 4, "sha256": c.sha256(image),
                     "type": "sysupgrade", "filesystem": "squashfs"}
            info = {"target": c.TARGET, "profiles": {c.PROFILE: {
                "images": [entry], "supported_devices": [c.DEVICE]}}}
            verify.check_profile(info, image)
            image.write_bytes(b"fail")
            with self.assertRaises(ValueError):
                verify.check_profile(info, image)

    def test_runtime_and_manifest(self):
        lock = prepare.resolve("locked")
        runtime = lock["runtime"]
        versions = {name: "1-r1" for name in c.packages("extended")}
        versions["ttyd"] = "1.7.7-r2"
        versions["quickstart"] = "0.18.0-r2"
        versions["luci-app-quickstart"] = "0.18.0-r1"
        versions.update({n: v[0] + "-r1" for n, v in runtime.items()})
        versions.update(kernel="6.12.122~abcd-r1", dropbear="2026.95-r2", tini="0.19.0-r4")
        text = "\n".join(f"{n} - {v}" for n, v in versions.items())
        self.assertEqual(verify.check_manifest(text, "extended", lock), versions)
        for package in ("wireguard-tools", "kmod-wireguard", "luci-proto-wireguard",
                        "openvpn-openssl", "luci-app-openvpn-server", "luci-i18n-openvpn-server-zh-cn",
                        "openvpn-easy-rsa", "kmod-ovpn-backports", "tailscale", "tailscaled",
                        "luci-app-tailscale-community", "luci-i18n-tailscale-community-zh-cn"):
            with self.subTest(package=package), self.assertRaisesRegex(ValueError, "Unexpected VPN"):
                verify.check_manifest(text + f"\n{package} - 1-r1", "extended", lock)
        base = {n: versions.get(n, "1-r1") for n in c.packages("base") + ["kernel", "tini"]}
        base_text = "\n".join(f"{n} - {v}" for n, v in base.items())
        self.assertEqual(verify.check_manifest(base_text, "base", lock), base)
        for old in ("6.12.122", "2026.95", "29.7.2", "luci-app-store", "0.18.0-r1", "0.18.0-r2",
                    "1.7.7-r2"):
            with self.assertRaises(ValueError):
                verify.check_manifest(text.replace(old, "1.0"), "extended", lock)

    def test_metadata_release(self):
        info = {"version_number": "25.12.3", "version_code": "r38521-8ad73ba681ca"}
        fw = {"version": "25.12.3", "revision": info["version_code"]}
        verify.check_version(info, fw, "25.12.3")
        for bad in (dict(fw, version="25.12-SNAPSHOT"), dict(fw, revision="r0-older")):
            with self.assertRaises(ValueError):
                verify.check_version(info, bad, "25.12.3")
        with self.assertRaises(ValueError):
            verify.check_version(info, fw, "25.12-SNAPSHOT")

    def test_module_abi(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            index = folder / "Packages.manifest"
            apk = folder / "kmod-r8125-6.12.122-r1.apk"
            text = "Package: kmod-r8125\nVersion: 6.12.122-r1\nDepends: kernel=6.12.122~abcd-r1, libc\n"
            versions = {"kernel": "6.12.122~abcd-r1", "kmod-r8125": "6.12.122-r1"}
            apk.write_bytes(b"dummy")
            index.write_text(text)
            self.assertEqual(verify.check_kmods(folder, versions), {"kmod-r8125": apk})
            index.write_text(text.replace("abcd", "ef01"))
            with self.assertRaises(ValueError):
                verify.check_kmods(folder, versions)


if __name__ == "__main__":
    unittest.main()
