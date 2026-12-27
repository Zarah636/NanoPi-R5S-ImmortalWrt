"""Check the selected 25.12 bootstrap recipes before building the toolchain."""
import os
import re
import subprocess
from pathlib import Path

from common import SRC, require


def check_go(config, recipe, arch):
    external = re.search(r'^CONFIG_GOLANG_EXTERNAL_BOOTSTRAP_ROOT="([^"]+)"$', config, re.M)
    if external:
        require(os.access(Path(external[1]) / "bin/go", os.X_OK),
                "Configured external Go bootstrap is not executable")
        return "Go 使用外部引导目录"
    if "CONFIG_GOLANG_BUILD_BOOTSTRAP=y" not in config.splitlines():
        return "未启用内置 Go 引导"
    # HOST_GO_VALID_OS_ARCH describes the final compiler. The first bootstrap
    # compiler has a different list and was the actual ARM64 failure.
    flat = recipe.replace("\\\n", " ")
    hosts = re.search(r"^BOOTSTRAP_GO_VALID_OS_ARCH\s*:=([^\n]+)", flat, re.M)
    if not hosts or "$" in hosts[1]:
        return "::warning::Go 引导配方已变化，请核对第一阶段支持的主机架构"
    host = "linux/" + {"X64": "amd64", "ARM64": "arm64"}[arch]
    require(host in hosts[1].split(), f"Go bootstrap does not support {host}. Check external Go first.")
    return f"内置 Go 引导支持 {host}"


def published_sums(version):
    # Supplemental early diagnostic only. Never replace the hash in the feed
    # with data fetched at build time. A metadata outage must not break make.
    result = subprocess.run(
        ["curl", "-q", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
         "--max-time", "12", "--max-filesize", "1048576",
         f"https://nodejs.org/dist/v{version}/SHASUMS256.txt"],
        capture_output=True, text=True, errors="replace",
    )
    return result.stdout if result.returncode == 0 else ""


def check_node(config, recipe, arch, original=""):
    if "CONFIG_NODEJS_HOST_BIN=y" not in config.splitlines():
        return "未选择预编译的 Node 主机工具"
    choices = re.findall(r"^CONFIG_NODEJS_(\d+)=y$", config, re.M)
    require(len(choices) == 1, "Check the Node major version in the expanded .config")
    # Only consume literal release blocks. Do not run the feed Makefile or
    # infer a major version from the first/default branch.
    blocks = re.split(r"^PKG_VERSION:=", recipe, flags=re.M)[1:]
    selected = [b for b in blocks if b.startswith(choices[0] + ".")]
    filename = re.compile(r"^NODEJS_BIN:=node-v\$\(PKG_VERSION\)-linux-([\w-]+)\.tar\.gz$", re.M)
    archive = filename.findall(recipe)
    if len(selected) != 1 or len(archive) != 1:
        return "::warning::Node 配方格式已变化，未能核对选中的主机文件"
    version = selected[0].splitlines()[0].strip()
    hashes = re.findall(r"^NODEJS_BIN_SUM:=([a-f0-9]{64})$", selected[0], re.M)
    if not re.fullmatch(r"\d+\.\d+\.\d+", version) or len(hashes) != 1:
        return "::warning::Node 版本或摘要格式已变化，请核对主机配方"
    require(archive[0] == arch.lower(), f"Node {version} archive is {archive[0]}, runner is {arch}")
    name = f"node-v{version}-linux-{archive[0]}.tar.gz"
    # A host architecture patch must not carry over the old binary digest.
    # Catch this even if nodejs.org's release metadata is unavailable.
    old_arch = filename.findall(original)
    if len(old_arch) == 1 and old_arch != archive:
        require(f"NODEJS_BIN_SUM:={hashes[0]}" not in original.splitlines(),
                f"Node {version} still has a {old_arch[0]} digest for {name}")
    sums = published_sums(version)
    expected = re.findall(rf"^([a-f0-9]{{64}})\s+\*?{re.escape(name)}$", sums, re.M)
    if len(expected) != 1:
        return f"::warning::未取得 {name} 的官方摘要，后续仍由构建系统按配方校验"
    require(hashes == expected, f"Node host SHA-256 mismatch for {name}. Check selected recipe and architecture.")
    return f"{name} 的配方摘要与官方发布清单一致"


def main():
    config = (SRC / ".config").read_text()
    lang = SRC / "feeds/packages/lang"
    arch = os.environ["RUNNER_ARCH"]
    require(arch in ("X64", "ARM64"), "Check bootstrap support for this runner")
    go = lang / "golang/golang-bootstrap/Makefile"
    node = lang / "node/node/Makefile"
    results = [check_go(config, go.read_text() if go.is_file() else "", arch)]
    if "CONFIG_NODEJS_HOST_BIN=y" in config.splitlines():
        source = subprocess.run(["git", "show", "HEAD:lang/node/node/Makefile"], cwd=lang.parent,
                                capture_output=True, text=True, errors="replace")
        results.append(check_node(config, node.read_text() if node.is_file() else "", arch,
                                  source.stdout if source.returncode == 0 else ""))
    for result in results:
        print(result, flush=True)
    if any(result.startswith("::warning::") for result in results) and os.getenv("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            print("partial=true", file=out)


if __name__ == "__main__":
    main()
