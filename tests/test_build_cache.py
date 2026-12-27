"""All cache tests use tiny synthetic files. No real compiler, make or network."""
import hashlib
import io
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_cache as cache
import common

ARM64 = b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\x00"
CROSS = "toolchain-aarch64_generic_gcc-14.3.0_musl"


def put(path, data=b"data"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class CacheTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.build = Path(folder.name)
        self.src = self.build / "src"
        self.reuse = self.build / "reuse"
        self.target = self.src / "build_dir" / cache.TARGET
        self.enterContext(patch.multiple(cache, BUILD=self.build, SRC=self.src, REUSE=self.reuse,
                                         KIT=self.reuse / "kit", APPS=self.reuse / "apps",
                                         LANG=self.reuse / "lang"))
        self.enterContext(patch("sys.stdout", new=io.StringIO()))
        self.enterContext(patch.dict("os.environ", GITHUB_STEP_SUMMARY="", GITHUB_OUTPUT="", RUNNER_ARCH="X64"))

    def test_keys_follow_actual_inputs(self):
        lock = common.read_json(common.LOCK)
        baseline = cache.keys(lock, "config1", "extended", "ubuntu24", {})
        self.assertEqual(baseline, cache.keys(dict(reversed(list(lock.items()))),
                                               "config1", "extended", "ubuntu24", {}))
        changed_recipe = cache.keys(lock, "config1", "extended", "ubuntu24", {"dufs": "changed"})
        self.assertEqual(baseline[0], changed_recipe[0])
        self.assertNotEqual(baseline[1], changed_recipe[1])
        for changed in [("config2", "extended", "ubuntu24"), ("config1", "base", "ubuntu24"),
                        ("config1", "extended", "ubuntu26")]:
            other = cache.keys(lock, *changed, {})
            self.assertNotEqual(other[0], baseline[0])
            self.assertNotEqual(other[1], baseline[1])
        lock["official"]["packages"][1] = "b" * 40
        feeds = cache.keys(lock, "config1", "extended", "ubuntu24", {})
        self.assertEqual(baseline[0], feeds[0])
        self.assertNotEqual(baseline[1], feeds[1])
        lock["official"]["immortalwrt"][1] = "c" * 40
        self.assertNotEqual(feeds[0], cache.keys(lock, "config1", "extended", "ubuntu24", {})[0])

    def kit(self):
        self.stage = self.src / "staging_dir"
        for name in ["host/bin/ccache", "host/bin/zstd", "host/stamp/.tools_compile_yyny",
                     CROSS + "/stamp/.toolchain_compile", CROSS + "/stamp/.gcc_final_installed",
                     CROSS + "/info.mk", CROSS + "/bin/aarch64-openwrt-linux-musl-gcc"]:
            put(self.stage / name)
        put(self.stage / "host/secret.pem")
        put(self.stage / "host/key-build")
        put(self.stage / cache.TARGET / "root/etc/test")
        put(self.src / "private-key.pem")
        put(cache.KIT / "tree/leftover")
        cache.save_kit("id")
        names = [f.name for f in cache.KIT.rglob("*")]
        for forbidden in ["private-key.pem", "secret.pem", "key-build", "root", "leftover"]:
            self.assertNotIn(forbidden, names)
        shutil.rmtree(self.stage)
        self.old = put(self.stage / "host/bin/zstd", b"original")

    def test_complete_kit(self):
        self.kit()
        with patch.object(cache, "probe") as probe:
            cache.restore_kit("id")
            probe.assert_called_once()
        self.assertEqual(self.old.read_bytes(), b"data")
        self.assertTrue((self.stage / CROSS / "info.mk").exists())

    def test_bad_toolchain_rollback(self):
        self.kit()
        with patch.object(cache, "probe", side_effect=ValueError("wrong GCC")):
            with self.assertRaises(ValueError):
                cache.restore_kit("id")
        self.assertEqual(self.old.read_bytes(), b"original")
        self.assertFalse((self.stage / CROSS).exists())

    def test_prepare_reverts_kit_and_preserves_downloads(self):
        self.kit()
        with patch.object(cache, "probe"):
            cache.restore_kit("id")
        keep = [put(self.src / item) for item in ("dl/source", ".ccache/obj", ".config")]
        stale = [put(d / "old") for d in (self.target, self.stage / cache.TARGET,
                                          self.src / "bin/targets/rockchip/armv8")]
        cache.reset_kit()
        self.assertEqual(self.old.read_bytes(), b"original")
        self.assertFalse((self.stage / CROSS).exists())
        self.assertTrue(all(f.is_file() for f in keep))
        self.assertTrue(all(not f.exists() for f in stale))
        with self.assertRaises(ValueError):
            cache.reset_kit()

    def test_mismatched_kit_and_damaged_tree(self):
        self.kit()
        with self.assertRaises(ValueError):
            cache.restore_kit("different")
        (cache.KIT / "tree/host/bin/ccache").write_bytes(b"bad")
        with self.assertRaises(ValueError):
            cache.restore_kit("id")
        self.assertEqual(self.old.read_bytes(), b"original")

    def test_unfinished_toolchain(self):
        put(self.src / "staging_dir/host/bin/ccache")
        with self.assertRaises(ValueError):
            cache.save_kit("id")
        self.assertFalse((cache.KIT / "manifest.json").exists())

    def program(self, name, ready=True):
        _, pattern, binaries, _ = cache.PROGRAMS[name]
        base = self.target / pattern.replace("*", "1.2.3")
        if ready:
            put(base / ".built")
        rust = name in ("dufs", "shadowsocks-rust")
        put(cache.recipe(name), (cache.RUST if rust else cache.GO).encode() + b"\n")
        dest = "ipkg-install/bin" if rust else ".go_work/build/bin/linux_arm64"
        for f in binaries:
            put(base / dest / f, ARM64)
        put(base / dest / "private-key.pem")
        return base

    def test_partial_then_more_programs(self):
        self.program("dufs")
        pending = self.program("xray-core", ready=False)
        self.program("sing-box")
        cache.save_apps("id", "")
        manifest = cache.APPS / "manifest.json"
        self.assertEqual(set(common.read_json(manifest)["files"]), {"dufs", "sing-box"})
        self.assertFalse(list(cache.APPS.rglob("*.pem")))
        with self.assertRaises(ValueError):
            cache.restore_apps("other")
        cache.restore_apps("id")
        self.assertIn("$(PKG_INSTALL_DIR)/bin", cache.recipe("dufs").read_text())
        self.assertIn("ifeq ($(BUILD_VARIANT),full)", cache.recipe("sing-box").read_text())
        self.assertNotIn("R5S reuse", cache.recipe("xray-core").read_text())
        put(pending / ".built")
        cache.save_apps("id", "dufs,sing-box")
        self.assertEqual(set(common.read_json(manifest)["files"]), {"dufs", "xray-core", "sing-box"})

    def test_per_program_corruption_and_architecture(self):
        self.program("dufs")
        self.program("xray-core")
        base = self.program("openlist")
        put(base / ".go_work/build/bin/linux_arm64/OpenList", b"wrong arch")
        cache.save_apps("id", "")
        self.assertFalse((cache.APPS / "openlist").exists())
        put(cache.APPS / "dufs/dufs", b"tampered")
        cache.restore_apps("id")
        self.assertEqual(cache.recipe("dufs").read_text(), cache.RUST + "\n")
        self.assertIn("$(GO_PKG_BUILD_BIN_DIR)", cache.recipe("xray-core").read_text())

    def test_no_duplicate_checkpoint(self):
        self.program("dufs")
        cache.save_apps("id", "")
        cache.restore_apps("id")
        with patch.object(cache, "output") as output:
            cache.save_apps("id", "dufs")
            output.assert_not_called()

    def test_revert_only_failing_recipe(self):
        self.program("dufs")
        self.program("xray-core")
        cache.save_apps("id", "")
        cache.restore_apps("id")
        for target in ("package/feeds/packages/dufs/host/compile",
                       "package/feeds/packages/../dufs/compile", "package/feeds/packages/rust/host/compile"):
            with self.assertRaises(ValueError):
                cache.reset_app(target)
        cache.reset_app("package/feeds/packages/dufs/compile")
        self.assertEqual(cache.recipe("dufs").read_text(), cache.RUST + "\n")
        self.assertIn("R5S reuse", cache.recipe("xray-core").read_text())
        self.assertFalse((self.build / "originals/dufs").exists())
        cache.save_apps("id", "dufs,xray-core")
        self.assertEqual(set(common.read_json(cache.APPS / "manifest.json")["files"]),
                         {"dufs", "xray-core"})

    def test_arm64_native_program_directory(self):
        base = self.program("openlist")
        cross = base / ".go_work/build/bin/linux_arm64/OpenList"
        native = cross.parent.parent / "OpenList"
        cross.replace(native)
        with patch.dict("os.environ", RUNNER_ARCH="ARM64"):
            cache.save_apps("arm", "")
        self.assertEqual((cache.APPS / "openlist/OpenList").read_bytes(), ARM64)

    def test_compiler_payloads(self):
        self.compiler_payloads("x86_64-unknown-linux-gnu", "linux_amd64", "ARM64")

    @patch.dict("os.environ", RUNNER_ARCH="ARM64")
    def test_arm64_compiler_payloads(self):
        self.compiler_payloads("aarch64-unknown-linux-gnu", "linux_arm64", "X64")

    def compiler_payloads(self, host, tools, other_arch):
        target = "aarch64-unknown-linux-musl"
        put(cache.recipe("rust"), b"PKG_VERSION:=1.96.1\ndefine Host/Compile\n"
            b"\t$(HOST_BUILD_DIR)/x.py\nendef\ndefine Host/Install\n\tfor targz in *.tar.gz\n"
            b"endef\n$(eval $(call HostBuild))\n")
        rust = cache.host_build("rust")
        put(rust / ".built")
        put(self.src / "staging_dir/hostpkg/stamp/.rust_installed")
        for part in ("rustc", "cargo", "rust-std"):
            put(rust / "build/dist" / f"{part}-1.96.1-{host}.tar.gz")
        with self.assertRaises(ValueError):
            cache.check_payload("rust", rust / "build/dist")
        put(rust / "build/dist" / f"rust-std-1.96.1-{target}.tar.gz")
        put(rust / "build/dist/my-secret.pem")
        put(cache.recipe("golang1.26"), b"GO_VERSION_MAJOR_MINOR:=1.26\nGO_VERSION_PATCH:=12\n"
            b"HOST_BUILD_DIR:=$(BUILD_DIR_HOST)/go-$(PKG_VERSION)\n"
            b"include ../golang-version.mk\n$(eval $(call HostBuild))\n")
        put(self.src / "staging_dir/hostpkg/stamp/.golang1.26_installed")
        go = cache.host_build("golang1.26")
        for name in (".built", "bin/go", "bin/gofmt", f"pkg/tool/{tools}/compile",
                     f"pkg/tool/{tools}/link", "src/internal/buildcfg/zbootstrap.go",
                     "src/testdata/unwanted", "src/private.key"):
            put(go / name)
        cache.save_apps("id", "")
        self.assertEqual(set(common.read_json(cache.APPS / "manifest.json")["files"]),
                         {"golang1.26", "rust"})
        self.assertFalse(list(cache.APPS.rglob("*.pem")))
        self.assertFalse(list(cache.APPS.rglob("*.key")))
        self.assertFalse(list(cache.APPS.rglob("unwanted")))
        for name in ("golang1.26", "rust"):
            with patch.dict("os.environ", RUNNER_ARCH=other_arch), self.assertRaises(ValueError):
                cache.check_payload(name, cache.APPS / name)
        cache.restore_apps("id")
        for name in ("golang1.26", "rust"):
            text = cache.recipe(name).read_text()
            self.assertLess(text.index("R5S reuse"), text.index(cache.HOST_EVAL))
            self.assertIn("$(HOST_BUILD_DIR)", text)
        self.assertIn("define Host/Install", cache.recipe("rust").read_text())

    def test_skip_unknown_recipes(self):
        for name, text in [("xray-core", cache.GO + "\ndefine Build/Compile\n"),
                           ("dufs", "include unknown.mk"), ("rust", cache.HOST_EVAL)]:
            with self.assertRaises(ValueError):
                cache.reuse_recipe(name, text)

    def test_only_intact_go_pairs_and_expected_dependencies(self):
        go = self.src / cache.GO_CACHE
        out = hashlib.sha256(b"data").hexdigest()
        action = "a" * 64
        index = put(go / "aa" / f"{action}-a", f"v1 {action} {out} 4 123456\n".encode())
        put(go / "aa" / ("b"*64 + "-a"), b"incomplete")
        put(go / "aa" / ("c"*64 + "-a"), b"v1 c ../../x 4 1")
        self.assertEqual(list(cache.go_pairs(go)), [])
        data = put(go / out[:2] / f"{out}-d")
        self.assertEqual(list(cache.go_pairs(go)), [(index, data)])
        crate = put(self.src / cache.CRATES / "registry/x.crate")
        mod = put(self.src / cache.MODULES / "example.com/pkg/@v/v1.0.0.mod")
        archive = put(mod.with_suffix(".zip"))
        modhash = put(mod.with_suffix(".ziphash"))
        orphan = put(mod.with_name("partial.zip"))
        put(self.src / cache.MODULES / "example.com/pkg/@v/credentials")
        put(self.src / cache.CRATES / "registry/credentials.toml")
        cache.save_lang("id")
        self.assertFalse(list(cache.LANG.rglob("credentials*")))
        shutil.rmtree(self.src)
        cache.restore_lang("id")
        for f in (index, data, crate, mod, archive, modhash):
            self.assertTrue(f.is_file())
        self.assertFalse(orphan.exists())
        cache.save_lang("id")
        shutil.rmtree(self.src)
        put(cache.LANG / cache.CRATES / "registry/x.crate", b"altered")
        cache.restore_lang("new-config")
        self.assertFalse(index.exists())
        self.assertFalse(data.exists())
        self.assertFalse(crate.exists())
        self.assertTrue(mod.exists())

    def test_manual_cache_scope(self):
        workflow = (common.ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
        self.assertIn("options: [auto, clean]", workflow)
        self.assertIn("default: auto", workflow)
        self.assertNotIn("actions/cache/", workflow.split("\n  build:", 1)[0])
        self.assertIn("steps.world.outcome == 'failure'", workflow)
        self.assertIn("steps.prepare.outcome == 'failure'", workflow)
        for step in workflow.split("\n      - name: "):
            if "uses: actions/cache/" in step:
                self.assertIn("continue-on-error: true", step)
                self.assertRegex(step, r"(?m)^          path: build/(src/\.ccache|reuse/(kit|apps|lang))$")
                if "cache/save" in step and "path: build/reuse/kit" not in step:
                    self.assertIn("!cancelled()", step)
        self.assertLess(workflow.index("save-kit"), workflow.index("scripts/build.sh world"))
        self.assertLess(workflow.index("scripts/verify.py"), workflow.index("actions/upload-artifact"))
