"""Resolve a complete 25.12 source set and prepare the R5S configuration."""
import argparse
import re
import shutil
import subprocess
import tarfile

import quickstart
from common import (APK_BASE, APK_MIRRORS, BRANCH, BUILD, EDITION, LOCK, OVERLAY_SCRIPTS, ROOT, SRC, read_json, requested_config,
                    require, sha256, validate_config, version_tuple, write_json)

GUARD = "/usr/libexec/r5s-docker-check || return 1"
NO_RULE = "#!/bin/sh\nexit 0\n"
CHINESE_DEFAULTS = "99-default-settings-chinese"
FIREWALL_PATCH = "package/network/config/firewall4/patches/001-firewall4-add-support-for-fullcone-nat.patch"
NRI_INFO = "vendor/github.com/containerd/nri/pkg/version/info/none"


def run(*args, cwd=SRC):
    subprocess.run(args, cwd=cwd, check=True)


def git(*args, cwd=ROOT):
    return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()


def url(repo):
    require(re.fullmatch(r"[\w.-]+/[\w.-]+", repo), f"Invalid repo {repo}")
    return f"https://github.com/{repo}.git"


def resolve(mode):
    lock = read_json(LOCK)
    require(re.fullmatch(r"25\.12\.\d+", lock["release"]), "Expected a stable 25.12 release")
    custom = read_json(LOCK.with_name("extended.lock.json"))
    require(set(custom) == {"extra", "quickstart"}, "Unexpected extended lock fields")
    lock.update(custom)
    if mode == "latest":
        lock["release"] = "25.12-SNAPSHOT"
        for repo in lock["official"].values():
            head = git("ls-remote", "--exit-code", "--refs", url(repo[0]), f"refs/heads/{BRANCH}")
            repo[1] = head.split()[0]
    for group in ("official", "extra"):
        for entry in lock[group].values():
            require(re.fullmatch("[a-f0-9]{40}", entry[1]), "Invalid source revision")
    return lock


def feed_config(lock):
    return "".join(f"src-git {name} {url(repo)}^{rev}\n"
                   for name, (repo, rev) in lock["official"].items() if name != "immortalwrt")


def check_release(lock, version_mk, upstream_feeds):
    release = lock["release"]
    for key, value in (("VERSION_NUMBER", release), ("VERSION_REPO", f"{APK_BASE}/releases/{release}")):
        line = f"{key}:=$(if $({key}),$({key}),{value})"
        require(line in version_mk.splitlines(), f"Unexpected upstream {key} for {release}")
    if release != "25.12-SNAPSHOT":
        require(feed_config(lock).splitlines() == upstream_feeds.splitlines(),
                f"Locked feeds differ from the {release} tag")


def fetch(path, repo, revision):
    path.mkdir(parents=True)
    run("git", "init", "-q", cwd=path)
    run("git", "remote", "add", "origin", url(repo), cwd=path)
    run("git", "fetch", "-q", "--depth=1", "origin", revision, cwd=path)
    run("git", "checkout", "-q", "--detach", "FETCH_HEAD", cwd=path)
    require(git("rev-parse", "HEAD", cwd=path) == revision, f"Wrong revision for {repo}")


def replace_once(text, pattern, new):
    result, count = re.subn(pattern, new, text, flags=re.MULTILINE)
    require(count == 1, f"Upstream changed. Expected exactly one match for {pattern}")
    return result


def patch_default_mirror(text, profile="base"):
    # Change only the fresh-install fallback. Keep the user's UCI override and locale.
    return replace_once(text, r'^\tapk_mirror="https://mirrors\.vsean\.net/openwrt"$',
                        f'\tapk_mirror="{APK_MIRRORS[profile]}"')


def patch_flow_offloading(text):
    # Change the factory config only. Never overwrite a restored firewall on boot.
    software = "+\toption flow_offloading\t1\n"
    hardware = "+\toption flow_offloading_hw\t"
    return replace_once(text, "^" + re.escape(software + hardware + "1") + "$",
                        software + hardware + "0")


def include_nri_info(text):
    # containerd 2.3.3 embeds the NRI info directory. Its only file has no extension.
    if NRI_INFO in text.split():
        return text
    anchor = "GO_PKG_INSTALL_EXTRA:=\\"
    return replace_once(text, "^" + re.escape(anchor) + "$",
                        lambda _: f"{anchor}\n\t{NRI_INFO} \\")


def patch_recipe(text, entry):
    version, digest, *commit = entry
    found = re.search(r"^PKG_VERSION:=(\S+)$", text, re.MULTILINE)
    require(found, "Cannot identify upstream package version")
    current = found.group(1)
    require(version_tuple(current) <= version_tuple(version),
            f"Upstream {current} newer than {version}. Refresh the runtime lock first.")
    if current == version:
        require(f"PKG_HASH:={digest}" in text, "Review changed runtime source hash")
        return text
    fields = {"VERSION": version, "RELEASE": "1", "HASH": digest}
    if commit:
        fields["GIT_SHORT_COMMIT"] = commit[0]
    for field, value in fields.items():
        text = replace_once(text, f"^PKG_{field}:=.*$", f"PKG_{field}:={value}")
    return text


def guard_init(text):
    for name in ("boot", "start_service", "reload_service"):
        start = name + "() {"
        text = replace_once(text, "^" + re.escape(start) + "$", start + "\n\t" + GUARD)
    return text


def patch_runtime(utils, runtime):
    for name, entry in runtime.items():
        path = utils / name / "Makefile"
        recipe = patch_recipe(path.read_text(), entry)
        if name == "containerd" and entry[0] == "2.3.3":
            recipe = include_nri_info(recipe)
        path.write_text(recipe)
    require("PKG_VERSION:=0.19.0\n" in (utils / "tini/Makefile").read_text(),
            "Recheck Docker's tini dependency")
    dockerd = utils / "dockerd"
    require("$(call EnsureVendoredVersion,containerd)" in (dockerd / "Makefile").read_text(),
            "Upstream Docker dependency checks changed")
    init = dockerd / "files/dockerd.init"
    init.write_text(guard_init(init.read_text()))


def configure_ttyd(package):
    patches = ROOT / "patches/ttyd"
    require(sha256(package / "files/ttyd.init") ==
            "dd1b44cba270cd203237d0eac223f6674cf2ed05008320acac3d62896c6a18ed",
            "Review upstream ttyd service before applying the LAN policy")
    run("patch", "--batch", "--forward", "--fuzz=0", "-p1", "-i",
        patches / "service.patch", cwd=package)
    for name in ("200-bind-lan-device.patch", "210-password-notice.patch", "r5s-password.html"):
        dest = package / ("patches" if name.endswith(".patch") else "files") / name
        require(not dest.exists(), f"Unexpected ttyd package file: {name}")
        shutil.copyfile(patches / name, dest)
    term = SRC / "feeds/luci/applications/luci-app-ttyd/htdocs/luci-static/resources/view/ttyd/term.js"
    require(term.is_file() and sha256(term) ==
            "b9c51a31e5a41e69de b4ba561a6c8aa957dd1b3695e775a0531eff0f841c6f7e".replace(" ", ""),
            "Review upstream ttyd LuCI page before applying the LAN controls")
    shutil.copyfile(patches / "term.js", term)
    run("bash", ROOT / "tests/ttyd.sh", package / "files/ttyd.init", cwd=ROOT)


def add_extras(extras):
    target = SRC / "package/r5s"
    for label, (repo, revision, dirs) in extras.items():
        tree = BUILD / "extra" / label
        fetch(tree, repo, revision)
        for subdir, name in dirs.items():
            origin = tree / subdir
            require((origin / "Makefile").is_file(), f"Missing {repo}/{subdir}")
            shutil.copytree(origin, target / name, symlinks=True,
                            ignore=shutil.ignore_patterns(".git", ".github"))
    script = target / "linkease-common-bin/files/linkease-fw.uci-default"
    require(script.is_file() and not script.is_symlink(), "Check LinkEase defaults")
    script.write_text(NO_RULE)


def install_overlay(smart):
    files = SRC / "files"
    for rel in OVERLAY_SCRIPTS:
        dest = files / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / "overlay" / rel, dest)
        dest.chmod(0o755)
    archive = BUILD / "smart.tar.gz"
    run("curl", "-fLsS", "--proto", "=https", "--retry", "3", "--max-time", "240",
        "-o", archive, smart["url"])
    require(sha256(archive) == smart["sha256"], "Smart archive hash mismatch")
    dest = files / "etc/openclash/core/clash_meta"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:gz") as tar:
        member = tar.getmember("clash")
        require(member.isfile() and member.size < 256 * 1024**2, "Unexpected Smart archive")
        with tar.extractfile(member) as source, dest.open("xb") as out:
            shutil.copyfileobj(source, out)
    with dest.open("rb") as f:
        header = f.read(20)
    require(header[:6] == b"\x7fELF\x02\x01" and header[18:20] == b"\xb7\x00",
            "Expected little-endian AArch64 ELF")
    dest.chmod(0o755)
    return sha256(dest)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("profile", choices=[EDITION])
    parser.add_argument("source", choices=["locked", "latest"])
    args = parser.parse_args()
    BUILD.mkdir(exist_ok=True)
    lock = resolve(args.source)
    official = lock["official"]
    write_json(BUILD / "lock.json", lock)
    for name, (repo, rev) in official.items():
        print(f"{name} {repo} {rev}", flush=True)
    fetch(SRC, *official["immortalwrt"])
    check_release(lock, (SRC / "include/version.mk").read_text(), (SRC / "feeds.conf.default").read_text())
    print("Validated source release and repository:", lock["release"], flush=True)
    defaults = SRC / "package/emortal/default-settings/files" / CHINESE_DEFAULTS
    defaults.write_text(patch_default_mirror(defaults.read_text(), args.profile))
    firewall = SRC / FIREWALL_PATCH
    firewall.write_text(patch_flow_offloading(firewall.read_text()))
    feeds = {n: spec for n, spec in official.items() if n != "immortalwrt"}
    (SRC / "feeds.conf").write_text(feed_config(lock))
    run("./scripts/feeds", "update", "-a")
    for name, (_, rev) in feeds.items():
        require(git("rev-parse", "HEAD", cwd=SRC / "feeds" / name) == rev, f"Wrong feed {name}")
    node = SRC / "feeds/packages/lang/node/node/Makefile"
    recipe = node.read_text()
    recipe = replace_once(recipe, r'^NODEJS_BIN:=node-v\$\(PKG_VERSION\)-linux-x64\.tar\.gz$',
                          'NODEJS_BIN:=node-v$(PKG_VERSION)-linux-arm64.tar.gz')
    recipe = replace_once(recipe, r'^NODEJS_BIN_SUM:=361718c444e49af2ca5a110c83ba6a8901143f23ab285ebbef0341f391f482a9$',
                          'NODEJS_BIN_SUM:=95c264150aceb7f3437a29fd6984924f5f8d1511ea3cbd6c508b83f6c555dae2')
    recipe = replace_once(recipe, r'^NODEJS_BIN_SUM:=b8492284c76a54baf58d61668dd0e41ee0fc98adabf9503d30f05d08f55b4406$',
                          'NODEJS_BIN_SUM:=f7a1e486dbc8b286847815b477d4fb5e9fb963ed4489c3e1588853d685f589f9')
    recipe = replace_once(recipe, r'^NODEJS_BIN_SUM:=5848553868b402d3fabb5b09270649977780a390f832155721025a08b5104455$',
                          'NODEJS_BIN_SUM:=439e9c438acdf6a6ffe47418da709153d66c4bed812e30a473faacb107dd2791')
    node.write_text(recipe)
    patch_runtime(SRC / "feeds/packages/utils", lock["runtime"])
    configure_ttyd(SRC / "feeds/packages/utils/ttyd")
    backend = None
    if args.profile == "extended":
        add_extras(lock["extra"])
        qs = dict(lock["quickstart"], release=lock["release"])
        tree = BUILD / "extra/quickstart-source"
        fetch(tree, qs["repo"], qs["revision"])
        backend = quickstart.prepare(tree, SRC / "package/r5s", qs)
    run("./scripts/feeds", "update", "-i", "packages")
    run("./scripts/feeds", "install", "-a")
    smart_hash = install_overlay(lock["smart"])
    write_json(BUILD / "selection.json", {
        "profile": args.profile, "source": args.source, "recipe": git("rev-parse", "HEAD"),
        "smart_binary_sha256": smart_hash,
        "quickstart": backend,
        "extras_used": sorted(lock["extra"]) if args.profile == "extended" else [],
    })
    config = SRC / ".config"
    config.write_text(requested_config(args.profile))
    run("make", "defconfig")
    validate_config(config.read_text(), args.profile)
    print("Selected device, partitions, kernel features and requested packages verified.")


if __name__ == "__main__":
    main()
