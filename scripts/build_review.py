"""Write a small, read-only review to the existing manual build's job summary."""
import os
import re
from pathlib import Path

from common import BUILD, SRC, sha256

STAGES = {
    "SETUP": "构建机准备", "CONFIG": "源码和配置", "HOST_TOOLS": "主机工具预检",
    "DOWNLOAD": "下载", "PREPARE": "工具链和内核", "WORLD": "软件包和组装",
    "VERIFY": "镜像验收", "UPLOAD": "上传",
}
STATUS = {"success": "通过", "failure": "失败", "skipped": "跳过", "cancelled": "取消"}


def config_diagnostics(temp):
    """Count Kconfig diagnostics even when make defconfig returned success."""
    if not temp:
        return []
    log = Path(temp) / "r5s-prepare.log"
    if not log.is_file() or log.is_symlink():
        return []
    count = 0
    packages = set()
    with log.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if "recursive dependency detected!" in line:
                count += 1
            match = re.search(r"\bsymbol PACKAGE_([-a-zA-Z0-9_+.]{1,100}) depends on PACKAGE_\1\s*$", line)
            if match:
                packages.add(match[1])
    if not count:
        return []
    notes = [f"- 配置展开报告了 {count} 条循环依赖诊断，请核对本轮选包及最终清单。"]
    if packages:
        notes.append("- 直接依赖自身的包（最多显示 12 个）包括 " + "、".join(sorted(packages)[:12]))
    return notes


def stage(value):
    # Only the output of scripts/build.sh is accepted, never arbitrary log text.
    fields = value.split()
    status = fields[0] if fields else ""
    seconds = int(fields[1]) if len(fields) > 1 and fields[1].isdigit() else None
    retries = []
    for item in fields[2:]:
        if item == "serial":
            retries.append("串行诊断")
        elif item == "reset-kit":
            retries.append("停用恢复的工具链")
        elif re.fullmatch(r"package/[-a-zA-Z0-9_./+]+/compile", item):
            retries.append(f"`{item}`")
    return status, seconds, retries


def advice(failed, retries, timings, env):
    if failed in ("SETUP", "CONFIG", "HOST_TOOLS"):
        return "先重现失败的准备步骤，核对构建机、展开配置和实际主机配方，避免直接重跑整套编译。"
    if failed == "DOWNLOAD":
        return "区分下载故障和校验失败。先用相同版本、架构和摘要单独核对出错文件。"
    if failed in ("VERIFY", "UPLOAD"):
        return "软件包和组装已通过。优先复现验收或上传问题，核实本次已保存的检查点。"
    if env.get("KIT_REBUILT") == "true":
        return "工具链在恢复后被停用。核对缓存输入和回退前的错误，再判断能否复用。"
    # These are leads for the next investigation, not inferred root causes.
    targets = set(env.get("WORLD", "").split()[2:])
    if targets & {"package/feeds/packages/node/host/compile", "package/feeds/packages/node-pnpm/host/compile"}:
        return "曾重试 Node 主机包。先核对展开配置选中的主版本、下载文件架构和 SHA-256，再单测出错的主机目标。"
    if "package/feeds/packages/golang-bootstrap/host/compile" in targets:
        return "曾重试 Go 引导。先核对第一阶段支持的架构，以及外部 Go 的可执行路径。"
    if "package/feeds/packages/containerd/compile" in targets:
        return "曾重试 containerd。对照首次错误，若涉及 NRI 嵌入文件，检查 info/none 是否进入编译目录。"
    if failed or retries:
        return "对照首次错误与详细重试，先单独验证失败目标，再判断能否把检查移到编译前。"
    if env.get("HOST_PARTIAL") == "true":
        return "主机预检有未核实项。查看警告，确认是配方变化还是发布清单暂时不可用。"
    if env.get("CACHE_MODE") == "auto" and env.get("CACHE_PLAN") != "success":
        return "检查缓存规划步骤是否失败或被跳过，核对本次实际生成的缓存键。"
    if timings:
        longest = max(timings, key=timings.get)
        return f"已计时阶段中{STAGES[longest]}耗时最长。对照同架构、同输入和相同缓存条件的成功记录再判断是否值得优化。"
    return "缺少阶段计时，先检查运行明细。"


def render(env):
    stages = {key: stage(env.get(key, "")) for key in STAGES}
    failed = next((key for key, (status, _, _) in stages.items() if status == "failure"), None)
    timings = {key: n for key, (_, n, _) in stages.items() if n is not None}
    retries = any(retry for _, _, retry in stages.values())
    heading = " · ".join(env.get(k, "—") for k in ("RUNNER_ARCH", "PROFILE", "SOURCE", "CACHE_MODE"))
    lines = ["## R5S 编译复盘", "", f"{heading} · 提交 `{env.get('GITHUB_SHA', '')[:12]}`", ""]
    for path, title in [(BUILD / "lock.json", "源码锁"), (SRC / ".config", "展开配置")]:
        if path.is_file() and not path.is_symlink():
            lines.append(f"- {title} SHA-256 前 12 位 `{sha256(path)[:12]}`")
    lines.extend(config_diagnostics(env.get("RUNNER_TEMP")))
    if env.get("CACHE_MODE") == "clean":
        lines.append("- 本轮关闭跨任务缓存，仍保留任务内重试。")
    else:
        kit = "已校验并启用" if env.get("KIT_ACTIVE") == "true" else "未启用"
        if env.get("KIT_REBUILT") == "true":
            kit = "恢复后已停用"
        apps = [n for n in env.get("APPS_ACTIVE", "").split(",") if re.fullmatch(r"[\w.+-]+", n)]
        matched = "已匹配" if env.get("CCACHE_MATCH") == "true" else "未确认匹配"
        lines.append(f"- 工具链缓存{kit}。ccache 归档{matched}，实际对象命中率另查。")
        lines.append(f"- 已通过检查的程序和编译器共 {len(apps)} 项" + ("，包括 " + "、".join(apps) if apps else ""))
    lines.extend(["", "| 阶段 | 结果 | 用时（含重试） | 重试目标或处理 |", "| --- | --- | --- | --- |"])
    for key, (status, seconds, retry) in stages.items():
        duration = "—" if seconds is None else f"{seconds // 60} 分 {seconds % 60:02d} 秒"
        outcome = STATUS.get(status, "未知")
        if key == "HOST_TOOLS" and status == "success" and env.get("HOST_PARTIAL") == "true":
            outcome = "部分未核实"
        lines.append(f"| {STAGES[key]} | {outcome} | {duration} | {'、'.join(retry) or '—'} |")
    lines += ["", "仅计时下载、工具链和内核、软件包和组装三个阶段。其余步骤用时见运行详情。", "",
              "**下次先查什么**", "", advice(failed, retries, timings, env), "",
              "将本次证据和改进判断补入 `docs/build-history.md`。"]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as report:
        report.write(render(os.environ))
