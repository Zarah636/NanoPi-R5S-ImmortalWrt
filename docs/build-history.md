# R5S 构建记录

本页用于决定下一次编译先查什么。构建机运行主机工具，R5S 固件的目标是 `rockchip/armv8`。两者的架构和软件清单分开核对。下列时长按 GitHub Actions 的运行创建至结束计算，包含排队和收尾，不能直接当作纯编译时间。

## 先做哪项检查

| 现象 | 最快的验证 | 再跑完整构建的依据 |
| --- | --- | --- |
| 同一提交又报同一个错 | 核实本次提交和上次修复的提交，在失败日志中找第一条具体原因 | 修复已进入目标提交，或确认是已恢复的外部故障 |
| 换构建机或升级软件源 | 看展开的 `.config`、实际使用的主机配方、下载文件架构和校验值。Go 和 Node 见下表 | 与实际选择相同的工具已通过检查，必要时单独测试主机包 |
| 配置、依赖或软件包冲突 | 对照上次产物的 `resolved.config`、`lock.json`、`*.manifest` 和本次变更。区分构建依赖和安装包 | 对应配置测试、冲突检查或最小失败目标通过 |
| 每轮都在重复编译 | 检查分支的任务条件、缓存开关、匹配键、恢复校验和回退记录 | 说明可以复用哪些结果，或写明为何需要冷编 |
| 编译成功但验收或上传失败 | 查看具体失败步骤和已保存的检查点。区分镜像生成、校验、上传和设备实测 | 先修复失败步骤。不要把被跳过的构建或上传当作成功 |

## x64 构建机 · 2026-12-16

使用 `extended / locked`。这些记录对应当时的提交。当前 extended 分支的专用版已改变 VPN 选包，旧记录不能代替当前验收。

| 运行与耗时 | 失败证据或结果 | 后续处理 |
| --- | --- | --- |
| [49663761106](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/actions/runs/49663761106) · 4 分 01 秒 | 展开配置缺 BTF、GNU tar、iStore 和 QuickStart | [17d9191](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/commit/17d9191) 保留完整调试信息和 XZ 依赖。[配置测试](../tests/test_workflow.py) 检查缺项 |
| [49665272700](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/actions/runs/49665272700) · 15 分 55 秒 | 任务取消 | 未得到完整结论，不计入成功测速 |
| [49668081863](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/actions/runs/49668081863) · 3 分 02 秒 | 构建机预置的第三方 APT 源返回 403 | [e543277](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/commit/e543277) 安装构建依赖时仅使用 Ubuntu 源 |
| [49668890220](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/actions/runs/49668890220) · 3 时 01 分 51 秒 | containerd 2.3.3 的 NRI 嵌入目录为空，报 `pattern info: no matching files found` | [819e38e](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/commit/819e38e) 补齐无扩展名的 `info/none`。回归测试为 `test_containerd_embedded_version` |
| [49698508519](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/actions/runs/49698508519) · 3 时 25 分 42 秒 | 两个 APK 同时安装 `/etc/config/openvpn` | [98265ee](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/commit/98265ee) 保留单一文件所有者。若以后恢复这些包，还要重新检查文件归属和默认状态 |
| [49727920740](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/actions/runs/49727920740) · 4 时 01 分 35 秒 | 验收和上传通过。主机工具、工具链和内核共 51 分 54 秒，软件包与组装 3 时 00 分 45 秒 | 后续 [36ae19c](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/commit/36ae19c) 才加入工具链和程序检查点、原地单包重试。此记录不能证明新缓存节省了多少时间 |

## ARM64 构建机 · 2026-12-26 至 27 日

原 ARM64 测试分支 从 `36ae19c` 起步，仍用旧版 `extended / locked`。[分支差异](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/compare/36ae19c...4996e76) 只涉及工作流、配置、准备脚本和构建机脚本。这 6 个提交已沿用到 `extended`。`main` 标准版继续用 x64，以下测试数据仅代表迁移前的版本。

| 运行与耗时 | 失败证据或结果 | 后续处理 |
| --- | --- | --- |
| [51961529158](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/actions/runs/51961529158) · 10 秒 | `test_manual_cache_scope` 检出了缓存选项和约定不一致 | [0731eb3](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/commit/0731eb3) 恢复选项。测试分支仍只在 `clean` 时执行构建，检查是否实际运行了 build 作业 |
| [51961655320](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/actions/runs/51961655320) · 19 秒 | Ubuntu 主机检查拒绝了 ARM64 机器 | [5c56fba](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/commit/5c56fba) 核对系统版本、运行环境、`RUNNER_ARCH` 和 `uname -m`。x86 的 multilib 依赖也不应带到 ARM64 |
| [51961893178](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/actions/runs/51961893178) · 52 分 22 秒 | `go-bootstrap cannot be installed on linux/arm64` | [3bc2751](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/commit/3bc2751) 改用外部 Go 1.26.12，核对架构、实际路径和展开配置 |
| [51968407339](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/actions/runs/51968407339) · 2 时 56 分 08 秒 | `node-pnpm [host]` 失败。旧配方在 ARM64 构建机下载了 x64 的 Node | [f90c407](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/commit/f90c407) 更换架构，但只修正了 24 分支的摘要，仍不完整 |
| [51990187922](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/actions/runs/51990187922) · 2 时 55 分 35 秒 | 实际选择 Node 22，下载的 ARM64 文件摘要为 `f7a1e486…`，配方仍要求 x64 的 `b8492284…` | [4996e76](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/commit/4996e76) 同时修正 22、24、26 三组摘要 |
| [52038349919](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/actions/runs/52038349919) · 2 时 04 分 34 秒 | 三个版本的 ARM64 文件、架构和 npm 启动预检共 4 秒。工具链与内核 29 分 11 秒，软件包与组装 1 时 28 分 38 秒。镜像验收、上传成功 | Node 22 和 pnpm 主机编译通过。两次成功构建的安装清单均无 Node、npm 和 pnpm 软件包 |

### 第四轮与 x64 的对照

| 同一口径 | x64 · 98265ee | ARM64 · 4996e76 |
| --- | --- | --- |
| 工作流总耗时，含排队和收尾 | 4 时 01 分 35 秒 | 2 时 04 分 34 秒 |
| 仅 build 作业 | 4 时 01 分 23 秒 | 2 时 04 分 19 秒 |
| 跨任务缓存 | 恢复过 ccache 归档，实际对象命中率未知 | clean，跳过读写 |
| 实际配置 | 内置 Go 引导、Node 22 | 外部 Go 引导、Node 22 |

两份产物分别核对了 `SHA256SUMS` 中的 10 个文件。源码锁、554 个包的清单、软件包报告、验收报告和 fwtool 元数据均逐字节一致。两边均验收了 155 个内核模块。压缩镜像摘要不同，且没有设备启动实测。按工作流总耗时计算，这次少了 1 时 57 分 01 秒，约 48.4%。构建脚本、主机引导和缓存条件有差异，单次对比无法估计稳定加速比例。

两次成功构建在展开配置时均报告 6 条循环依赖。第四轮自依赖项为 `dnsdist`、`dnsdist-full`、`luci-app-weechat`、`snort3`、`knot-resolver`、`openappid`，两份成品清单均未安装它们。下次更新软件源先对照诊断列表和选包，不因工作流成功忽略新增诊断。若选中了相关包，先复现配置展开并检查依赖关系。

**为什么重复花了几小时。** 两次 Node 相关失败合计 5 时 51 分 43 秒。首次报错到详细单包重试分别等了约 47 分 10 秒和 43 分 51 秒，当时其他并行任务还在收尾。单包重试会复用本次构建目录，无法修好错误的架构或摘要。测试分支强制 `clean`，新任务也不会读写跨任务缓存。后续排错优先提前验证实际配置，测速时再单独控制冷热缓存条件。切换构建机前检查缓存键、回退前缀及 Rust 主机目录，避免跨架构混用。

**为什么第三轮预检通过。** 旧 x64 成品的 `resolved.config` 已有 `CONFIG_NODEJS_22=y` 和 `CONFIG_NODEJS_HOST_BIN=y`，软件源同为 [8d87bed9](https://github.com/immortalwrt/packages/blob/8d87bed9f6714dfdafe807aedf63f0a35e36b8cc/lang/node/node/Makefile)。[第三轮检查](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/blob/f90c407b13bd3348739b3ea517c2d42e34777d46ce859adad34a331c1b4233b7/.github/workflows/build.yml#L93) 使用单独的 `! grep`。本地用旧配置复现，匹配后该行返回 1，[Bash 的 -e 例外](https://www.gnu.org/software/bash/manual/html_node/The-Set-Builtin.html) 仍让后面的命令继续，整步最终返回 0。不能据此推断版本中途改变。应验证实际选中的配方，并测试错误输入确实让检查失败。

**构建机与固件分开查。** 旧成品清单没有 Node.js。2026-12-27 核对的构建配方为 22.23.4、24.22.2、26.13.0，同分支最新正式版分别为 22.24.0、24.24.0、26.15.1。升级时重查[发行索引](https://nodejs.org/dist/index.json)、[12 月安全修复](https://nodejs.org/en/blog/vulnerability/december-2026-security-releases)和[仅影响旧版 26.x 的 JSON.parse 问题](https://nodejs.org/en/blog/vulnerability/december-2026-json-parse-vulnerability)。校验下载摘要只验证文件对应关系，无法替代版本安全评估。

## 待完成的发布与设备验证

- [首次 ARM64 扩展版 Release](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/releases/tag/v25.12-extended-first-success) 的上传曾按用户要求暂停。2026-12-27 检查时只有 `fwtool.json` 和软件包清单，镜像、校验文件及其余报告尚未传完。恢复前重新核对资产及 SHA-256；上一次更早的 x64 成功运行是 [49727920740](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/actions/runs/49727920740)。
- 这个历史 ARM64 成品来自分支迁移前，安装清单仍含 WireGuard、OpenVPN 和 Tailscale，不能代表当前扩展版。发布说明中的完整源码提交应与运行记录和标签一致。
- 既有设备的 ACME 自动续期及 OpenClash HTTPS 覆写是否实际启用，尚无验收记录；不能用构建通过替代设备端检查。

## 每次编译后的记录

同一问题可更新原条目并补上新的运行链接。新故障单列。保留能指导下次操作的信息，避免粘贴整份日志。

| 日期、运行与提交 | 架构、方案、源码和缓存实况 | 耗时与首次失败或验收结果 | 本次改进或保留现状的依据 | 下次最小验证 |
| --- | --- | --- | --- | --- |
| 2026-12-27 · 本地回放 | 用旧 x64 展开配置、锁定的 packages 配方和 ARM64 修复差异重现三次故障 | Go 引导架构、Node 主机架构、Node 22 摘要三项均提前报错。旧 x64 和修正后的三个 ARM64 Node 版本均通过配方比对 | 增加[预检](../scripts/check_host.py)、[离线测试](../tests/test_build_review.py)和[编译复盘](../scripts/build_review.py)。本地验证未编译固件 | 下次运行含这些改动的提交时，核对预检顺序、缓存实况、计时与重试信息。确认成功、失败和跳过没有混淆 |
| 2026-12-27 · 分支迁移与 QuickStart 回归 | `main` 保留标准版，`extended` 继承 ARM64 测试提交并加入个人定制。扩展版明确排除 WireGuard、OpenVPN、Tailscale 及其相关界面和内核模块，标准版仍保留 WireGuard。两套工作树均使用锁定源码，未启动完整固件编译 | 扩展版 50 个 Python 测试、终端 Bash/Node 固定装置、构建重试和 workflow lint 通过。标准版 47 个 Python 测试、构建重试和 workflow lint 通过。QuickStart 的 PKU/NJU/官方源、错误 `/openwrt/` 路径、`.asc` 误判和 NJU 429 重试已加入源码 | 终端默认保持关闭，首页按服务文件存在性判断支持状态。S.M.A.R.T. 磁盘告警仍代表设备实际健康状态，本地没有伪造为正常，需在设备验收时读取 SMART 结果 | 首次 Actions 构建前重新核对源码锁与安全修复；构建时核对 ARM64 QuickStart Go 1.26.11 编译、VPN 排除、ACME 四个包、镜像内 LuCI 页面和 APK `update`。再在设备上检查首页软件包列表、终端启停和 S.M.A.R.T. 实际告警，并验证 ACME 默认不申请证书或开放公网入站端口 |
