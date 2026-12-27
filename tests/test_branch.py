"""The workflow, package list and CLI must agree even on detached checkouts."""
import contextlib
import io
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import common as c
import prepare
import verify


class BranchTests(unittest.TestCase):
    def test_manual_build_is_bound_to_one_branch(self):
        workflow = (c.ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
        inputs = workflow.split("    inputs:\n", 1)[1].split("\npermissions:")[0]
        self.assertEqual(re.findall(r"^      (\w+):", inputs, re.M), ["mode", "source", "cache"])
        self.assertNotIn("inputs.profile", workflow)
        self.assertIn("github.ref_name", workflow.split("\non:")[0])
        branch, runner = {"base": ("main", "ubuntu-24.04"),
                          "extended": ("extended", "ubuntu-24.04-arm")}[c.EDITION]
        job = workflow.split("\n  build:\n")[1]
        self.assertEqual(job.splitlines()[0], "    if: github.event_name == 'workflow_dispatch' "
                         f"&& inputs.mode == 'build' && github.ref == 'refs/heads/{branch}'")
        self.assertIn(f"    runs-on: {runner}\n", job)
        self.assertIn(f"      PROFILE: {c.EDITION}\n", job)
        self.assertIn('scripts/prepare.py "$PROFILE" "$SOURCE"', job)
        self.assertIn('scripts/verify.py "$PROFILE"', job)
        self.assertIn("name: r5s-25.12-${{ env.PROFILE }}-", job)
        for line in job.splitlines():
            if "r5s-2512-" in line or "r5s-lang-" in line:
                self.assertIn("${{ runner.arch }}-${{ env.PROFILE }}-", line)

    def test_branch_inputs(self):
        extended = c.EDITION == "extended"
        self.assertEqual((c.CONFIG / "extended.packages").exists(), extended)
        self.assertEqual((c.CONFIG / "extended.lock.json").exists(), extended)
        self.assertNotIn("extra", c.read_json(c.LOCK))
        self.assertEqual(bool(prepare.resolve("locked").get("extra")), extended)
        selected = c.packages(c.EDITION)
        self.assertIn("luci-app-openclash", selected)
        self.assertEqual("luci-app-store" in selected, extended)
        self.assertEqual("luci-app-quickstart" in selected, extended)
        self.assertEqual("wireguard-tools" in selected, not extended)
        for package in ("luci-app-acme", "luci-i18n-acme-zh-cn", "acme-acmesh", "acme-acmesh-dnsapi"):
            self.assertEqual(package in selected, extended)
        self.assertEqual('CONFIG_GOLANG_EXTERNAL_BOOTSTRAP_ROOT="/tmp/r5s-go-bootstrap"'
                         in c.requested_config(c.EDITION).splitlines(), extended)

    def test_other_profile_rejected_before_io(self):
        other = "base" if c.EDITION == "extended" else "extended"
        for entry, args in ((prepare, [other, "locked"]), (verify, [other])):
            with (self.subTest(entry=entry.__name__), patch.object(sys, "argv", ["script", *args]),
                  patch.object(prepare, "resolve", side_effect=AssertionError("unexpected fetch")),
                  contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as err):
                entry.main()
            self.assertEqual(err.exception.code, 2)
