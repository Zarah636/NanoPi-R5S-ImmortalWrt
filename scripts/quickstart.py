"""Build the extended image's QuickStart backend at the pinned UI version."""
from datetime import datetime, timezone
import hashlib
import os
import re
import shutil
import subprocess

from common import APK_MIRRORS, ROOT, require, sha256

PATCHES = ROOT / "patches/quickstart"
BACKEND = "r5s_sources.go"
TEST = "r5s_sources_test.go"
PATCH = "integration.patch"
UI_PATCH = "ttyd-feature.patch"
BINARY = "quickstart.r5s"
MANIFEST = "$(1)/usr/share/quickstart/MANIFEST"


def patch_digest():
    return hashlib.sha256(b"".join((PATCHES / f).read_bytes()
                                   for f in (PATCH, BACKEND, TEST, UI_PATCH))).hexdigest()


def recipe(text, digest, patch):
    original = "$(PKG_BUILD_DIR)/quickstart.$(PKG_ARCH_quickstart)"
    install = f"\t$(INSTALL_DATA) $(PKG_BUILD_DIR)/MANIFEST {MANIFEST}"
    for token in ("PKG_RELEASE:=1\n", original, install):
        require(text.count(token) == 1, "Unexpected QuickStart recipe")
    # Keep the release archive for its hash-checked web metadata. Replace just
    # the R5S backend and its entry in the runtime manifest.
    extra = (f"\n\tsed -i 's/^quickstart\\.aarch64=.*/quickstart.aarch64={digest}/' {MANIFEST}"
             f"\n\techo 'r5s_patch_sha256={patch}' >> {MANIFEST}"
             "\n\t$(INSTALL_DATA) ./files/quickstart.LICENSE $(1)/usr/share/quickstart/LICENSE")
    return (text.replace("PKG_RELEASE:=1\n", "PKG_RELEASE:=2\n")
            .replace(original, f"./files/{BINARY}").replace(install, install + extra))


def patch_source(tree, packages, spec):
    pkg = packages / "quickstart"
    makefile = pkg / "Makefile"
    backend = tree / "backend"
    rev, version, toolchain = (spec[k] for k in ("revision", "version", "toolchain"))
    require(sha256(makefile) == spec["recipe_sha256"], "Review new QuickStart recipe")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tree, text=True)
    require(head.strip() == rev, "Wrong QuickStart source revision")
    require(re.fullmatch("[0-9a-f]{40}", rev) and
            f'const VERSION = "{version}"' in (backend / "api/version.go").read_text().splitlines()
            and f"PKG_VERSION:={version}" in makefile.read_text().splitlines()
            and f"PKG_VERSION:={version}-r1" in
            (packages / "luci-app-quickstart/Makefile").read_text().splitlines(),
            "QuickStart source, package and web UI versions must agree")
    require(f"toolchain {toolchain}" in (backend / "go.mod").read_text().splitlines(),
            "QuickStart Go version changed")
    subprocess.run(["git", "apply", "--whitespace=error", PATCHES / PATCH], cwd=tree, check=True)
    for name in (BACKEND, TEST):
        target = backend / "service" / name
        require(not target.exists(), f"Upstream already contains {name}")
        if name == BACKEND:
            source = (PATCHES / name).read_text()
            require(source.count("@R5S_RELEASE@") == 1, "Missing QuickStart release placeholder")
            target.write_text(source.replace("@R5S_RELEASE@", spec["release"]))
        else:
            shutil.copyfile(PATCHES / name, target)


def patch_ui(packages):
    page = packages / "luci-app-quickstart/luasrc/view/quickstart/main.htm"
    require(page.is_file(), "QuickStart LuCI homepage is missing")
    text = page.read_text()
    old = '''  if luci.sys.call("/etc/init.d/ttyd running >/dev/null 2>&1") == 0 then
      features[#features+1] = "ttyd"
      local port = uci:get_first("ttyd", "ttyd", "port") or "7681"
      local ssl  = uci:get_first("ttyd", "ttyd", "ssl") or "0"
      configs["ttyd"] = {
        port = tonumber(port),
        ssl = ssl == "1"
      }
  end'''
    new = '''  if luci.sys.call("[ -x /etc/init.d/ttyd ] >/dev/null 2>&1") == 0 then
      features[#features+1] = "ttyd"
      local running = luci.sys.call("/etc/init.d/ttyd running >/dev/null 2>&1") == 0
      local port = uci:get_first("ttyd", "ttyd", "port") or "7681"
      local ssl  = uci:get_first("ttyd", "ttyd", "ssl") or "0"
      configs["ttyd"] = {
        port = tonumber(port),
        ssl = ssl == "1",
        running = running
      }
  end'''
    require(text.count(old) == 1, "Unexpected QuickStart ttyd feature block")
    page.write_text(text.replace(old, new, 1))


def go_env(backend, toolchain):
    env = dict(os.environ, CGO_ENABLED="0", GOENV="off", GOWORK="off", GOFLAGS="-mod=readonly",
               GOTOOLCHAIN=toolchain, GOSUMDB="sum.golang.org")
    go = subprocess.check_output(["go", "env", "GOVERSION"], cwd=backend, env=env, text=True)
    require(go.strip() == toolchain, "Unexpected QuickStart Go toolchain")
    return env


def build_backend(tree, pkg, spec, env):
    backend = tree / "backend"
    makefile = pkg / "Makefile"
    rev, version = spec["revision"], spec["version"]
    epoch = subprocess.check_output(["git", "show", "-s", "--format=%ct", "HEAD"], cwd=tree)
    date = datetime.fromtimestamp(int(epoch), timezone.utc).strftime(".%Y%m%d.%H%M%S")
    patch = patch_digest()
    flags = (f"-buildid= -X main.BuildVersion={rev}-r5s-{patch[:12]} -X main.BuildDate={date} "
             f"-X main.Version={version} -s -w")
    binary = pkg / "files" / BINARY
    subprocess.run(["go", "build", "-trimpath", "-buildvcs=false", "-ldflags", flags,
                    "-o", binary.resolve(), "./cmd/backend"], cwd=backend, check=True,
                   env=dict(env, GOOS="linux", GOARCH="arm64", GOARM64="v8.0"))
    subprocess.run(["go", "mod", "verify"], cwd=backend, env=env, check=True)
    subprocess.run(["git", "diff", "--exit-code", "--", "go.mod", "go.sum"], cwd=backend,
                   check=True)
    digest = sha256(binary)
    check_binary(binary.read_bytes(), digest, spec["release"])
    shutil.copyfile(tree / "LICENSE", pkg / "files/quickstart.LICENSE")
    makefile.write_text(recipe(makefile.read_text(), digest, patch))
    return {**spec, "binary_sha256": digest, "patch_sha256": patch}


def prepare(tree, packages, spec):
    patch_source(tree, packages, spec)
    patch_ui(packages)
    backend = tree / "backend"
    env = go_env(backend, spec["toolchain"])
    subprocess.run(["go", "test", "-count=1", "-run", "^TestR5S", "./service"],
                   cwd=backend, env=env, check=True)
    return build_backend(tree, packages / "quickstart", spec, env)


def check_binary(data, digest, release):
    require(f"/releases/{release}/packages/aarch64_generic/base/packages.adb".encode() in data,
            "Wrong QuickStart APK index")
    require(data[:6] == b"\x7fELF\x02\x01" and data[18:20] == b"\xb7\x00"
            and hashlib.sha256(data).hexdigest() == digest, "Wrong QuickStart ARM64 backend")
    require(APK_MIRRORS["extended"].encode() in data and b"mirrors.nju.edu.cn/immortalwrt" in data,
            "Missing QuickStart ImmortalWrt mirrors")


def check_image(cat, spec):
    require(spec["patch_sha256"] == patch_digest(), "Stale QuickStart patch")
    check_binary(cat("usr/sbin/quickstart"), spec["binary_sha256"], spec["release"])
    lines = cat("usr/share/quickstart/MANIFEST").decode().splitlines()
    for key, field in (("git_sha", "revision"), ("version", "version"), ("go_version", "toolchain"),
                       ("quickstart.aarch64", "binary_sha256"), ("r5s_patch_sha256", "patch_sha256")):
        require([l for l in lines if l.startswith(key + "=")] == [f"{key}={spec[field]}"],
                f"Wrong QuickStart MANIFEST entry: {key}")
