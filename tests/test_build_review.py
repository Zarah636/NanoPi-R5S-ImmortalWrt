"""Small offline regressions for failures observed on the two runner architectures."""
import io
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_review as review
import check_host as host
from common import ROOT

GO = ("HOST_GO_VALID_OS_ARCH:= linux/amd64 linux/arm64\n"
      "BOOTSTRAP_GO_VALID_OS_ARCH:= \\\n  linux/amd64 linux/arm\n")
CONFIG = "CONFIG_NODEJS_22=y\nCONFIG_NODEJS_HOST_BIN=y\n# CONFIG_PACKAGE_node is not set\n"
X64 = "b8492284c76a54baf58d61668dd0e41ee0fc98adabf9503d30f05d08f55b4406"
ARM64 = "f7a1e486dbc8b286847815b477d4fb5e9fb963ed4489c3e1588853d685f589f9"
NODE = (f"PKG_VERSION:=22.23.4\nPKG_HASH:={'a'*64}\nNODEJS_BIN_SUM:={X64}\n"
        f"PKG_VERSION:=26.13.0\nNODEJS_BIN_SUM:={'b'*64}\n"
        f"PKG_VERSION:=24.22.2\nNODEJS_BIN_SUM:={'c'*64}\n"
        "NODEJS_BIN:=node-v$(PKG_VERSION)-linux-x64.tar.gz\n")
SUMS = (f"{ARM64}  node-v22.23.4-linux-arm64.tar.gz\n"
        f"{X64}  node-v22.23.4-linux-x64.tar.gz\n")


class HostTests(unittest.TestCase):
    def test_go_initial_compiler_has_its_own_arch_list(self):
        config = "CONFIG_GOLANG_BUILD_BOOTSTRAP=y"
        self.assertIn("linux/amd64", host.check_go(config, GO, "X64"))
        with self.assertRaisesRegex(ValueError, "linux/arm64"):
            host.check_go(config, GO, "ARM64")
        self.assertIn("warning", host.check_go(config, "", "ARM64"))

    def test_external_go_must_exist(self):
        config = 'CONFIG_GOLANG_EXTERNAL_BOOTSTRAP_ROOT="/tmp/r5s-go-bootstrap"'
        with patch.object(os, "access", return_value=False), self.assertRaises(ValueError):
            host.check_go(config, GO, "ARM64")
        with patch.object(os, "access", return_value=True):
            self.assertIn("外部", host.check_go(config, GO, "ARM64"))

    @patch.object(host, "published_sums", return_value=SUMS)
    def test_node_must_match_both_architecture_and_selected_digest(self, sums):
        # Run 51968407339 used x64 on ARM64. Run 51990187922 fixed the
        # filename and Node 24 hash but still used the x64 hash for Node 22.
        with self.assertRaisesRegex(ValueError, "archive is x64"):
            host.check_node(CONFIG, NODE, "ARM64")
        sums.assert_not_called()
        arm = NODE.replace("linux-x64", "linux-arm64")
        with self.assertRaisesRegex(ValueError, "x64 digest"):
            host.check_node(CONFIG, arm, "ARM64", NODE)
        sums.assert_not_called()
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            host.check_node(CONFIG, arm, "ARM64")
        sums.assert_called_once_with("22.23.4")
        self.assertIn("22.23.4-linux-arm64", host.check_node(CONFIG, arm.replace(X64, ARM64), "ARM64"))
        self.assertIn("22.23.4-linux-x64", host.check_node(CONFIG, NODE, "X64"))

    def test_other_node_versions_select_their_own_hash(self):
        for version, digest in [("24.22.2", "c"), ("26.13.0", "b")]:
            config = CONFIG.replace("NODEJS_22", "NODEJS_" + version[:2])
            sums = f"{digest*64}  node-v{version}-linux-x64.tar.gz\n"
            with self.subTest(version=version), patch.object(host, "published_sums", return_value=sums):
                self.assertIn(version, host.check_node(config, NODE, "X64"))

    @patch.object(host, "published_sums", return_value="")
    def test_node_no_silent_success_with_unknown_inputs(self, sums):
        host.check_node("", NODE, "X64")
        with self.assertRaises(ValueError):
            host.check_node(CONFIG + "CONFIG_NODEJS_26=y\n", NODE, "X64")
        self.assertIn("warning", host.check_node(CONFIG, "", "X64"))
        sums.assert_not_called()
        self.assertIn("warning", host.check_node(CONFIG, NODE, "X64"))

    def test_host_step_reads_expanded_config_and_reports_partial_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp)
            recipe = src / "feeds/packages/lang/node/node/Makefile"
            recipe.parent.mkdir(parents=True)
            (src / ".config").write_text(CONFIG)
            recipe.write_text(NODE.replace("linux-x64", "linux-arm64"))
            output = src / "step-output"
            with (patch.object(host, "SRC", src), patch("sys.stdout", new=io.StringIO()),
                  patch.dict(os.environ, RUNNER_ARCH="ARM64", GITHUB_OUTPUT=str(output)),
                  patch.object(host.subprocess, "run", return_value=Mock(returncode=0, stdout=NODE)),
                  patch.object(host, "published_sums", return_value="") as lookup):
                with self.assertRaisesRegex(ValueError, "x64 digest"):
                    host.main()
                lookup.assert_not_called()
                recipe.write_text(recipe.read_text().replace(X64, ARM64))
                host.main()
                lookup.assert_called_once_with("22.23.4")
                self.assertEqual(output.read_text().strip(), "partial=true")


class ReviewTests(unittest.TestCase):
    def test_no_cache_mode_silently_skips_the_build(self):
        workflow = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
        job = workflow.split("\n  build:\n")[1]
        self.assertNotIn("inputs.cache", job.split("    needs:")[0])
        self.assertLess(job.index("scripts/prepare.py"), job.index("scripts/check_host.py"))
        self.assertIn("set -o pipefail", job.split("scripts/prepare.py")[0])
        self.assertIn('tee "$RUNNER_TEMP/r5s-prepare.log"', job)
        self.assertLess(job.index("scripts/check_host.py"), job.index("scripts/build.sh download"))
        self.assertLess(job.index("actions/upload-artifact"), job.index("scripts/build_review.py"))
        last = job.rsplit("      - name:", 1)[1]
        self.assertIn("!cancelled()", last)
        self.assertIn("continue-on-error: true", last)
        for name in review.STAGES:
            self.assertIn(f"          {name}: ", last)
        for step in re.findall(r"steps\.(\w+)\.", last):
            self.assertIn(f"\n        id: {step}\n", job)

    def test_success_records_the_longest_measured_stage(self):
        report = review.render(dict(CACHE_MODE="auto", CACHE_PLAN="success", KIT_ACTIVE="true",
                                    PREPARE="success 2610", WORLD="success 7500", VERIFY="success",
                                    UPLOAD="success", APPS_ACTIVE="dufs,rust", CCACHE_MATCH="true"))
        self.assertIn("125 分 00 秒", report)
        self.assertIn("软件包和组装耗时最长", report)
        self.assertIn("已校验并启用", report)
        self.assertIn("共 2 项", report)

    def test_failure_preserves_the_target_and_skipped_stages(self):
        target = "package/feeds/packages/node/host/compile"
        report = review.render(dict(CACHE_MODE="clean", WORLD=f"failure 7508 {target}",
                                    VERIFY="skipped", UPLOAD="skipped", OTHER="hidden"))
        self.assertIn("关闭跨任务缓存", report)
        self.assertIn(target, report)
        self.assertIn("镜像验收 | 跳过", report)
        self.assertIn("SHA-256", report)
        self.assertNotIn("hidden", report)
        self.assertNotIn("已校验并启用", report)

    def test_retry_and_late_failure_advice(self):
        report = review.render(dict(PREPARE="success 2100 reset-kit", KIT_ACTIVE="true", KIT_REBUILT="true"))
        self.assertIn("恢复后已停用", report)
        self.assertNotIn("已校验并启用", report)
        self.assertIn("准备步骤", review.render({"HOST_TOOLS": "failure"}))
        self.assertIn("验收或上传", review.render({"UPLOAD": "failure"}))
        self.assertIn("下载故障", review.render({"DOWNLOAD": "failure 12 serial"}))
        self.assertNotIn("<raw>", review.render({"WORLD": "failure 9 <raw>"}))
        for package, hint in [("golang-bootstrap/host", "Go 引导"), ("containerd", "NRI"),
                              ("node-pnpm/host", "主版本"), ("unknown", "首次错误")]:
            report = review.render({"WORLD": f"failure 9 package/feeds/packages/{package}/compile"})
            self.assertIn(hint, report)

    def test_unavailable_metadata_is_visible_in_summary(self):
        report = review.render(dict(HOST_TOOLS="success", HOST_PARTIAL="true", WORLD="success 7500"))
        self.assertIn("主机工具预检 | 部分未核实", report)
        self.assertIn("查看警告", report)

    def test_recursive_dependency_diagnostics_survive_success_without_raw_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "r5s-prepare.log"
            self.assertEqual(review.config_diagnostics(tmp), [])
            log.write_text("irrelevant private text\n")
            self.assertEqual(review.config_diagnostics(tmp), [])
            log.write_text("tmp/.config-package.in:111569:error: recursive dependency detected!\n"
                           "tmp/.config-package.in:111569:\tsymbol PACKAGE_dnsdist depends on PACKAGE_dnsdist\n"
                           "symbol PACKAGE_dnsdist depends on PACKAGE_dnsdist-full\n"
                           "irrelevant private text\n")
            report = review.render({"CONFIG": "success", "RUNNER_TEMP": tmp})
            self.assertIn("1 条循环依赖", report)
            self.assertIn("dnsdist", report)
            self.assertNotIn("dnsdist-full", report)
            self.assertNotIn("private", report)
