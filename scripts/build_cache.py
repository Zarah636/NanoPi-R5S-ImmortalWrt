"""Optional, bounded checkpoints for the disposable R5S Actions runner."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess

from common import BUILD, SRC, read_json, require, sha256, write_json

MIB = 1024 * 1024
EXCLUDE_KEYS = shutil.ignore_patterns("*.pem", "*.key", "key-build*", ".git")
TARGET = "target-aarch64_generic_musl"
REUSE = BUILD / "reuse"
KIT = REUSE / "kit"
APPS = REUSE / "apps"
LANG = REUSE / "lang"
# Only outputs of the default Go and Cargo compile macros. Leave package
# preparation, dependency resolution, install, signing and image generation to make.
GO = "include ../../lang/golang/golang-package.mk"
RUST = "include ../../lang/rust/rust-package.mk"
# Feed directory, package build directory, expected binaries, variant.
PROGRAMS = {
    "dufs": ("net/dufs", "dufs-*", ("dufs",), ""),
    "shadowsocks-rust": ("net/shadowsocks-rust", "shadowsocks-rust-*", ("sslocal", "ssserver"), ""),
    "openlist": ("net/openlist", "OpenList-*", ("OpenList",), ""),
    "xray-core": ("net/xray-core", "Xray-core-*", ("main",), ""),
    "sing-box": ("net/sing-box", "sing-box-full/sing-box-*", ("sing-box",), "full"),
    "docker-compose": ("utils/docker-compose", "compose-*", ("cmd",), ""),
}


def report(message):
    print(message, flush=True)
    if path := os.getenv("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as out:
            print(f"- {message}", file=out)


def output(name, value):
    print(f"{name}={value}", flush=True)
    if path := os.getenv("GITHUB_OUTPUT"):
        with open(path, "a", encoding="utf-8") as out:
            print(f"{name}={value}", file=out)


def digest(*items):
    return hashlib.sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()


def keys(lock, config, profile, host, recipes):
    # Exclude volatile run IDs, recipe commit and timestamps. Changes to other
    # feeds can invalidate packages without forcing an identical GCC rebuild.
    kit = digest("kit-v1", lock["official"]["immortalwrt"], config, profile, host)
    apps = digest("apps-v1", kit, lock, recipes)
    return kit, apps


def plan():
    image = os.getenv("ImageOS") or platform.freedesktop_os_release()["PRETTY_NAME"]
    host = [str(SRC.resolve()), image, os.environ["RUNNER_ARCH"],
            subprocess.check_output(["gcc", "-dumpfullversion"], text=True).strip(),
            os.confstr("CS_GNU_LIBC_VERSION"), sha256(Path(__file__).with_name("runner.sh"))]
    recipes = {name: sha256(recipe(name)) for name in (*COMPILERS, *PROGRAMS)
               if recipe(name).is_file()}
    bootstrap = Path("/tmp/r5s-go-bootstrap/bin/go")
    if bootstrap.is_file():
        recipes["external-go"] = sha256(bootstrap)
    kit, apps = keys(read_json(BUILD / "lock.json"), sha256(SRC / ".config"),
                     read_json(BUILD / "selection.json")["profile"], host, recipes)
    output("kit", kit)
    output("apps", apps)


def one(paths):
    matches = list(paths)
    require(len(matches) == 1, f"Expected a single match, got {len(matches)}")
    return matches[0]


def directory_digest(folder):
    """Include links without following them. Never copy their external targets."""
    h = hashlib.sha256()
    size = 0
    require(folder.is_dir() and not folder.is_symlink(), "Invalid checkpoint directory")
    for f in sorted(folder.rglob("*")):
        rel = f.relative_to(folder).as_posix()
        if f.is_symlink():
            value = "link " + os.readlink(f)
        elif f.is_file():
            require(not f.name.endswith((".pem", ".key")) and not f.name.startswith("key-build"),
                    "Unexpected key in checkpoint")
            value = sha256(f)
            size += f.stat().st_size
        else:
            require(f.is_dir(), "Unexpected special file in checkpoint")
            value = "dir"
        h.update(json.dumps([rel, f.lstat().st_mode, value]).encode())
    return h.hexdigest(), size


def kit_files(staging):
    host = staging / "host"
    cross = one(staging.glob("toolchain-aarch64_generic_gcc-*_musl"))
    tools = one((host / "stamp").glob(".tools_compile_*"))
    compiler = cross / "stamp/.toolchain_compile"
    for f in (tools, compiler, cross / "stamp/.gcc_final_installed", cross / "info.mk",
              host / "bin/ccache", host / "bin/zstd", cross / "bin/aarch64-openwrt-linux-musl-gcc"):
        require(f.is_file(), f"Missing toolchain file {f.name}")
    return (host, cross), (tools, compiler)


def save_kit(key):
    # Run immediately after prepare, before world can modify host staging.
    roots, _ = kit_files(SRC / "staging_dir")
    if KIT.exists():
        KIT.rename(BUILD / "previous-kit")
    tree = KIT / "tree"
    tree.mkdir(parents=True)
    for folder in roots:
        shutil.copytree(folder, tree / folder.name, symlinks=True, ignore=EXCLUDE_KEYS)
    checksum, size = directory_digest(tree)
    require(size <= 4096 * MIB, "Toolchain exceeds checkpoint budget")
    write_json(KIT / "manifest.json", {"key": key, "sha256": checksum})
    report(f"工具链已就绪，待缓存 {size // MIB} MiB（压缩前）")
    output("ready", "true")


def probe(host, cross):
    env = dict(os.environ, PATH=str(host / "bin") + os.pathsep + os.environ["PATH"])
    for program in ("ccache", "zstd"):
        subprocess.run([host / "bin" / program, "--version"], check=True, env=env,
                       stdout=subprocess.DEVNULL, timeout=15)
    gcc = cross / "bin/aarch64-openwrt-linux-musl-gcc"
    target = subprocess.check_output([gcc, "-dumpmachine"], env=env, text=True, timeout=15)
    require(target.strip() == "aarch64-openwrt-linux-musl", "Wrong GCC target")
    for tool in ("cc1", "cc1plus"):
        path = subprocess.check_output([gcc, f"-print-prog-name={tool}"], env=env, text=True, timeout=15)
        require(Path(path.strip()).is_file(), f"Missing {tool}")


def restore_kit(key):
    tree = KIT / "tree"
    meta = read_json(KIT / "manifest.json")
    require(meta["key"] == key and meta["sha256"] == directory_digest(tree)[0],
            "Incompatible or incomplete toolchain")
    roots, _ = kit_files(tree)
    staging = SRC / "staging_dir"
    previous = BUILD / "before-kit"
    previous.mkdir()
    moved = []
    try:
        for folder in roots:
            dest = staging / folder.name
            if dest.exists():
                dest.rename(previous / dest.name)
            moved.append(dest)
            folder.rename(dest)
        restored, stamps = kit_files(staging)
        probe(*restored)
        # A fresh checkout has newer source mtimes. Refresh only the two
        # verified top-level stamps consumed by include/subdir.mk timestamp.pl.
        for stamp in stamps:
            os.utime(stamp)
    except Exception:
        for dest in reversed(moved):
            if dest.exists():
                dest.rename(tree / dest.name)
            if (previous / dest.name).exists():
                (previous / dest.name).rename(dest)
        raise
    report("工具链已通过校验，内核继续正常编译")
    output("active", "true")


def reset_kit():
    # Only the hosted prepare step can use this path. Keep dl, .ccache, the
    # checkout and all prerequisites generated by download. Move, never delete.
    staging = SRC / "staging_dir"
    before = BUILD / "before-kit"
    require((before / "host").is_dir(), "Missing pre-restore build tools")
    cross = one(staging.glob("toolchain-aarch64_generic_gcc-*_musl"))
    rejected = BUILD / "rejected-kit"
    rejected.mkdir()
    for folder in (staging / "host", cross, staging / TARGET, SRC / "build_dir" / TARGET,
                   SRC / "build_dir" / cross.name, SRC / "bin/targets/rockchip/armv8"):
        if folder.exists():
            dest = rejected / folder.relative_to(SRC)
            dest.parent.mkdir(parents=True, exist_ok=True)
            folder.rename(dest)
    for name in ("host", cross.name):
        if (before / name).is_dir():
            (before / name).rename(staging / name)
    output("rebuilt", "true")
    report("准备阶段出错，已停用本次恢复的工具链并保留下载文件")


GO_HOSTS = ("golang-bootstrap", "golang1.26", "golang1.27")
COMPILERS = ("rust", *GO_HOSTS)
HOST_EVAL = "$(eval $(call HostBuild))"


def compiler_paths():
    # Go adds a target subdirectory only for cross builds (golang-package.mk).
    return {
        "X64": ("x86_64-unknown-linux-gnu", "pkg/tool/linux_amd64", ".go_work/build/bin/linux_arm64"),
        "ARM64": ("aarch64-unknown-linux-gnu", "pkg/tool/linux_arm64", ".go_work/build/bin"),
    }[os.environ["RUNNER_ARCH"]]


def recipe(name):
    feed = SRC / "feeds/packages"
    if name == "rust":
        return feed / "lang/rust/Makefile"
    if name in GO_HOSTS:
        return feed / "lang/golang" / name / "Makefile"
    return feed / PROGRAMS[name][0] / "Makefile"


def host_build(name):
    text = recipe(name).read_text()
    if name == "rust":
        version = one(re.findall(r"^PKG_VERSION:=([\d.]+)$", text, re.M))
        return SRC / "build_dir" / TARGET / "host" / f"rustc-{version}-src"
    major = one(re.findall(r"^GO_VERSION_MAJOR_MINOR:=(\d+\.\d+)$", text, re.M))
    patch = one(re.findall(r"^GO_VERSION_PATCH:=(\d+)$", text, re.M))
    return SRC / "build_dir/hostpkg" / f"go-{major}.{patch}"


def check_payload(name, root):
    host, tools, _ = compiler_paths()
    if name == "rust":
        files = {p.name for p in root.iterdir()}
        for component, arch in (("rustc", host), ("cargo", host), ("rust-std", host),
                                ("rust-std", "aarch64-unknown-linux-musl")):
            one(p for p in files if p.startswith(component + "-") and p.endswith(f"-{arch}.tar.gz"))
        require(all(re.fullmatch(r"[-\w.+]+\.tar\.gz", f) and (root / f).is_file()
                    and not (root / f).is_symlink() and (root / f).stat().st_size for f in files),
                "Unexpected Rust archive")
        return
    if name in GO_HOSTS:
        files = ("bin/go", "bin/gofmt", f"{tools}/compile", f"{tools}/link",
                 "src/internal/buildcfg/zbootstrap.go")
    else:
        files = PROGRAMS[name][2]
        require({p.name for p in root.iterdir()} == set(files), "Unexpected program files")
    for rel in files:
        file = root / rel
        require(file.is_file() and not file.is_symlink() and file.stat().st_size, f"Missing {rel}")
        if name not in COMPILERS:
            with file.open("rb") as binary:
                header = binary.read(20)
            require(header[:6] == b"\x7fELF\x02\x01" and header[18:20] == b"\xb7\x00",
                    f"{rel} is not an ARM64 program")


def collect(name, dest):
    _, tools, go_bin = compiler_paths()
    if name in COMPILERS:
        folder = host_build(name)
        stamp = SRC / "staging_dir/hostpkg/stamp" / f".{name}_installed"
        require(stamp.is_file() and (folder / ".built").is_file(), "Host build unfinished")
        if name == "rust":
            # These are the exact distribution files consumed by Host/Install.
            for f in (folder / "build/dist").glob("*.tar.gz"):
                require(f.is_file() and not f.is_symlink(), "Unexpected archive")
                shutil.copy2(f, dest / f.name)
        else:
            # Make.bash generates Go source as well as the executables. Fresh
            # Host/Prepare already supplies test fixtures and original sources.
            for part in ("bin", tools, "pkg/include", "src"):
                if part == "pkg/include" and not (folder / part).is_dir():
                    continue
                shutil.copytree(folder / part, dest / part, symlinks=True,
                                ignore=shutil.ignore_patterns("testdata", "*.pem", "*.key", ".git"))
    else:
        _, pattern, files, _ = PROGRAMS[name]
        folder = one(d for d in (SRC / "build_dir" / TARGET).glob(pattern) if (d / ".built").is_file())
        binary_dir = "ipkg-install/bin" if RUST in recipe(name).read_text() else go_bin
        for binary in files:
            f = folder / binary_dir / binary
            require(f.is_file() and not f.is_symlink(), "Missing program output")
            shutil.copy2(f, dest / binary)
    check_payload(name, dest)


def reuse_recipe(name, text):
    """Replace only the expensive macro in the temporary feed checkout."""
    source = f"$(TOPDIR)/../reuse/apps/{name}"
    if name in COMPILERS:
        require(text.count(HOST_EVAL) == 1, "Unknown host recipe")
        if name == "rust":
            require("$(HOST_BUILD_DIR)/x.py" in text and "for targz in *.tar.gz" in text,
                    "Unknown Rust installation")
            dest = "$(HOST_BUILD_DIR)/build/dist"
        else:
            require("HOST_BUILD_DIR:=$(BUILD_DIR_HOST)/go-$(PKG_VERSION)" in text and
                    ("include ../golang-version.mk" in text or "define Host/Compile" in text),
                    "Unknown Go installation")
            dest = "$(HOST_BUILD_DIR)"
        hook = HOST_EVAL
        macro = "Host/Compile"
    else:
        hook = RUST if RUST in text else GO
        require(text.count(hook) == 1 and not re.search(r"^(?:define )?Build/Compile\b", text, re.M),
                "Custom package compilation")
        dest = "$(PKG_INSTALL_DIR)/bin" if hook == RUST else "$(GO_PKG_BUILD_BIN_DIR)"
        macro = "Build/Compile"
    change = (f"define {macro}\n"
              f"\t@echo 'R5S reuse {name}'\n"
              f'\tmkdir -p "{dest}"\n'
              f'\tcp -a "{source}/." "{dest}/"\nendef\n')
    if name in COMPILERS:
        return text.replace(hook, change + "\n" + hook)
    variant = PROGRAMS[name][3]
    if variant:
        change = f"ifeq ($(BUILD_VARIANT),{variant})\n{change}endif\n"
    return text.replace(hook, hook + "\n" + change)


def restore_apps(key):
    manifest = read_json(APPS / "manifest.json")
    require(manifest["key"] == key, "Incompatible programs")
    active = []
    for name in (*COMPILERS, *PROGRAMS):
        if name not in manifest["files"]:
            continue
        folder = APPS / name
        try:
            require(directory_digest(folder)[0] == manifest["files"][name], "Checksum mismatch")
            check_payload(name, folder)
            path = recipe(name)
            replacement = reuse_recipe(name, path.read_text())
            original = BUILD / "originals" / name
            original.parent.mkdir(exist_ok=True)
            shutil.copy2(path, original)
            temp = path.with_suffix(".r5s")
            temp.write_text(replacement)
            temp.replace(path)
            active.append(name)
        except (OSError, ValueError) as error:
            print(f"::warning::Ignoring {name} checkpoint: {error}")
    report("可复用的编译结果：" + (", ".join(active) or "无，按常规编译"))
    output("active", ",".join(active))


def reset_app(target):
    for name in (*COMPILERS, *PROGRAMS):
        suffix = "host/compile" if name in COMPILERS else "compile"
        if target != f"package/feeds/packages/{name}/{suffix}":
            continue
        backup = BUILD / "originals" / name
        require(backup.is_file() and not backup.is_symlink(), "No original recipe")
        path = recipe(name)
        require(reuse_recipe(name, backup.read_text()) == path.read_text(), "Recipe changed during build")
        backup.replace(path)
        report(f"已恢复 {name} 的原配方，仅重编此项后继续")
        return
    raise ValueError("Not a reusable package target")


def save_apps(key, active):
    # GitHub caches are immutable. Save another generation only when at least
    # one additional component finished. A failed retry cannot erase progress.
    old = {name for name in (*COMPILERS, *PROGRAMS)
           if name in active.split(",") and (BUILD / "originals" / name).is_file()}
    if old == set((*COMPILERS, *PROGRAMS)):
        report("已复用全部已知程序，跳过重复缓存")
        return
    dest = BUILD / "next-apps"
    dest.mkdir()
    files = {}
    total = 0
    for name in sorted((*COMPILERS, *PROGRAMS), key=lambda n: n not in old):
        folder = dest / name
        try:
            if name in old:
                (APPS / name).rename(folder)
            else:
                folder.mkdir()
                collect(name, folder)
            checksum, size = directory_digest(folder)
            require(total + size <= 2304 * MIB, "Program checkpoint exceeds budget")
            files[name] = checksum
            total += size
        except (OSError, ValueError) as error:
            print(f"{name}: skipped ({error})")
            if folder.exists():
                shutil.rmtree(folder)
    if not set(files) > old:
        report("没有新增的已完成程序，跳过重复缓存")
        return
    write_json(dest / "manifest.json", {"key": key, "files": files})
    if APPS.exists():
        APPS.rename(BUILD / "previous-apps")
    APPS.parent.mkdir(exist_ok=True)
    dest.rename(APPS)
    report(f"已完成并待缓存 {total // MIB} MiB（压缩前）：" + ", ".join(files))
    output("ready", "true")


GO_CACHE = "tmp/go-build"
MODULES = "dl/go-mod-cache/cache/download"
CRATES = "dl/cargo/registry/cache"


def go_pairs(folder):
    """Most recent Go action indexes with their corresponding object, never executables."""
    for index in sorted(folder.glob("??/*-a"), key=lambda p: p.stat().st_mtime, reverse=True):
        if not index.is_file() or index.is_symlink() or index.stat().st_size > 256:
            continue
        fields = index.read_bytes().split()
        if (len(fields) != 5 or fields[0] != b"v1" or not re.fullmatch(rb"[a-f0-9]{64}", fields[2])
                or not fields[3].isdigit() or fields[1] != index.name[:-2].encode()):
            continue
        obj = fields[2].decode()
        data = folder / obj[:2] / (obj + "-d")
        if data.is_file() and not data.is_symlink() and data.stat().st_size == int(fields[3]):
            yield index, data


def save_lang(key):
    if LANG.exists():
        LANG.rename(BUILD / "previous-lang")
    total = 0
    for pair in go_pairs(SRC / GO_CACHE):
        size = sum(p.stat().st_size for p in pair)
        if total + size > 1280 * MIB:
            continue
        for f in pair:
            dest = LANG / f.relative_to(SRC)
            if not dest.exists():
                dest.parent.mkdir(parents=True, exist_ok=True)
                os.link(f, dest)
        total += size
    for base, patterns, limit in ((MODULES, ("*.mod", "*.info", "*.zip"), 320),
                                  (CRATES, ("*.crate",), 128)):
        remaining = limit * MIB
        for pattern in patterns:
            for f in sorted((SRC / base).rglob(pattern)):
                files = (f, f.with_suffix(".ziphash")) if f.suffix == ".zip" else (f,)
                if not all(p.is_file() and not p.is_symlink() and p.stat().st_size for p in files):
                    continue
                size = sum(p.stat().st_size for p in files)
                if size > remaining:
                    continue
                for p in files:
                    dest = LANG / p.relative_to(SRC)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    os.link(p, dest)
                total += size
                remaining -= size
    if total:
        write_json(LANG / "manifest.json", {"key": key, "sha256": {
            base: directory_digest(LANG / base)[0] for base in (GO_CACHE, MODULES, CRATES)
            if (LANG / base).exists()}})
        report(f"Go 编译对象和 Go/Cargo 依赖待缓存 {total // MIB} MiB（压缩前）")
        output("ready", "true")


def restore_lang(key):
    manifest = read_json(LANG / "manifest.json")
    restored = []
    for base in (GO_CACHE, MODULES, CRATES):
        # Go does not invalidate cgo objects for every external C library change.
        if base == GO_CACHE and manifest["key"] != key:
            continue
        folder = LANG / base
        if folder.is_dir() and manifest["sha256"].get(base) == directory_digest(folder)[0]:
            dest = SRC / base
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.exists():
                folder.rename(dest)
            else:
                shutil.copytree(folder, dest, dirs_exist_ok=True)
            restored.append(base)
    report("已恢复的缓存目录：" + (", ".join(restored) or "无"))


def main():
    parser = argparse.ArgumentParser()
    actions = {"plan": plan, "save-lang": save_lang, "restore-lang": restore_lang,
               "save-kit": save_kit, "restore-kit": restore_kit, "reset-kit": reset_kit,
               "save-apps": save_apps, "restore-apps": restore_apps, "reset-app": reset_app}
    parser.add_argument("action", choices=actions)
    parser.add_argument("params", nargs="*")
    args = parser.parse_args()
    try:
        actions[args.action](*args.params)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        if args.action in ("reset-app", "reset-kit"):
            raise
        print(f"::warning::{args.action} skipped: {error}")


if __name__ == "__main__":
    main()
