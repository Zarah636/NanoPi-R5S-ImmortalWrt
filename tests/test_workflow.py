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
        self.assertIn("default: check", triggers.split("      profile:")[0])
        self.assertIn("inputs.mode == 'build'", workflow)
        self.assertNotIn("write-all", workflow)
        self.assertNotIn(": write", workflow)
        for action in re.findall(r"uses: (\S+)", workflow):
            self.assertRegex(action, r"^actions/[\w-]+(?:/(?:restore|save))?@[0-9a-f]{40}$")
        stages = re.findall(r"run: bash scripts/build\.sh (\w+)", workflow)
        self.assertEqual(stages, ["download", "prepare", "world"])

    def test_inputs(self):
        lock = prepare.resolve("locked")
        self.assertEqual(set(lock["official"]), {"immortalwrt", "packages", "luci",
                                                 "routing", "telephony", "video"})
        self.assertEqual(lock["runtime"]["dockerd"][0], lock["runtime"]["docker"][0])
        for entry in lock["runtime"].values():
            self.assertRegex(entry[1], "^[a-f0-9]{64}$")
        self.assertRegex(lock["smart"]["sha256"], "^[a-f0-9]{64}$")
        self.assertRegex(lock["smart"]["url"], r"/[a-f0-9]{40}/master/smart/")
        self.assertLess(set(c.packages("base")), set(c.packages("extended")))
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

    def test_openvpn_config_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            feeds = Path(tmp)
            app = feeds / "luci/applications/luci-app-openvpn-server/root/etc"
            template = app / "config/openvpn"
            defaults = app / "uci-defaults/openvpn"
            daemon = feeds / "packages/net/openvpn/files/openvpn.config"
            for path in (template, defaults, daemon):
                path.parent.mkdir(parents=True)
            original = "config openvpn sample_server\n\toption enabled 0\n"
            daemon.write_text(original)
            defaults.write_text("set firewall.openvpn.target='ACCEPT'\n")
            config = "config openvpn 'myvpn'\n\toption enabled '0'\n\toption dev 'tun'\n"
            for bad in (config.replace("'0'", "'1'"), config + "option enable 1\n",
                        config.replace("myvpn", "other"), config + original):
                template.write_text(bad)
                with self.assertRaises(ValueError):
                    prepare.configure_openvpn(feeds)
                self.assertEqual(daemon.read_text(), original)
            template.write_text(config)
            prepare.configure_openvpn(feeds)
            self.assertFalse(template.exists())
            self.assertEqual(daemon.read_text(), config)
            self.assertEqual(defaults.read_text(), prepare.NO_RULE)
            with self.assertRaises(ValueError):
                prepare.configure_openvpn(feeds)

    def test_overlay_allowlist(self):
        overlay = c.ROOT / "overlay"
        self.assertEqual({f.relative_to(overlay).as_posix() for f in overlay.rglob("*") if f.is_file()},
                         {"etc/uci-defaults/zzz-r5s", "usr/libexec/r5s-docker-check"})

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
        root = "https://downloads.immortalwrt.org/releases/25.12-SNAPSHOT"
        urls = [root + "/targets/rockchip/armv8/packages/packages.adb"]
        urls.extend(f"{root}/packages/aarch64_generic/{feed}/packages.adb"
                    for feed in ["base", "luci", "packages", "routing", "telephony"])
        files = {
            "distfeeds.list": "\n".join(urls).encode(),
            "customfeeds.list": b"# example only\n",
            "compat.list": verify.ISTORE_COMPAT.encode(),
            "99-default-settings-chinese": b'\tapk_mirror="https://downloads.immortalwrt.org"\n',
            "immortalwrt-25.12.pem": b"key1",
            "istore.pem": b"key2",
        }
        keys = {n: hashlib.sha256(files[n]).hexdigest() for n in verify.APK_KEYS}

        def read(path):
            return files[Path(path).name]

        with patch.dict(verify.APK_KEYS, keys):
            self.assertEqual(verify.check_repositories(read, "base")["compat"], [])
            self.assertEqual(verify.check_repositories(read, "extended")["distfeeds"], urls)
            for bad in (urls[:-1], urls + [urls[1].replace("/base/", "/video/")],
                        urls + [urls[0]], [s.replace("immortalwrt", "openwrt") for s in urls]):
                with patch.dict(files, {"distfeeds.list": "\n".join(bad).encode()}):
                    with self.assertRaises(ValueError):
                        verify.check_repositories(read, "extended")
            for name in files:
                with patch.dict(files, {name: b"unexpected"}):
                    with self.assertRaises(ValueError):
                        verify.check_repositories(read, "extended")

    def test_host_apk_probe(self):
        files = {"arch": b"aarch64_generic\n", "distfeeds.list": b"https://a/packages.adb\n",
                 "customfeeds.list": b"# empty\n", "compat.list": b"https://b/packages.adb\n",
                 "key.pem": b"public key"}
        repo = {"distfeeds": ["https://a/packages.adb"], "compat": ["https://b/packages.adb"],
                "public_key_sha256": {"key.pem": "checked"}}
        urls = repo["distfeeds"] + repo["compat"]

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
        runtime = c.read_json(c.LOCK)["runtime"]
        versions = {name: "1-r1" for name in c.packages("extended")}
        versions.update({n: v[0] + "-r1" for n, v in runtime.items()})
        versions.update(kernel="6.12.121~abcd-r1", dropbear="2026.95-r1", tini="0.19.0-r4")
        text = "\n".join(f"{n} - {v}" for n, v in versions.items())
        self.assertEqual(verify.check_manifest(text, "extended", runtime), versions)
        for old in ("6.12.121", "2026.95", "29.7.2", "luci-app-store"):
            with self.assertRaises(ValueError):
                verify.check_manifest(text.replace(old, "1.0"), "extended", runtime)

    def test_module_abi(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            index = folder / "Packages.manifest"
            apk = folder / "kmod-r8125-6.12.121-r1.apk"
            text = "Package: kmod-r8125\nVersion: 6.12.121-r1\nDepends: kernel=6.12.121~abcd-r1, libc\n"
            versions = {"kernel": "6.12.121~abcd-r1", "kmod-r8125": "6.12.121-r1"}
            apk.write_bytes(b"dummy")
            index.write_text(text)
            self.assertEqual(verify.check_kmods(folder, versions), {"kmod-r8125": apk})
            index.write_text(text.replace("abcd", "ef01"))
            with self.assertRaises(ValueError):
                verify.check_kmods(folder, versions)


if __name__ == "__main__":
    unittest.main()
