# NanoPi R5S · ImmortalWrt 25.12

使用 [ImmortalWrt 25.12 维护分支](https://github.com/immortalwrt/immortalwrt/tree/openwrt-25.12)的完整源码，目标为 `friendlyarm_nanopi-r5s`，架构为 `rockchip/armv8`。功能选择参考 [JackyLee 的 Rockchip 构建脚本](https://github.com/JackyLeeGM/OpenWrt_RockChip/blob/master/rockchip/build25.sh)。仓库只包含通用配方、检查和首次启动脚本。

> 请以对应提交的编译和镜像验收结果为准。备用介质试机和升级回退仍需单独验证，工作流成功不能保证保留数据。

## 手动运行

进入 [Actions → NanoPi R5S · ImmortalWrt 25.12](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/actions/workflows/build.yml)，选择 `Run workflow` 和 `extended` 分支。推送、PR 和定时任务均不会触发。工作流只申请 `contents: read` 权限，上传构建 Artifact，不自动刷写设备或创建 Release。

| 参数 | 默认值 | 作用 |
| --- | --- | --- |
| `mode` | `check` | 仅用离线样例检查配方、分区、版本匹配及 Docker 保护。选择 `build` 并通过检查后才会下载源码、解析配置和编译 |
| `profile` | `extended` | 扩展版。选择 `base` 可先排查主路由、存储和容器依赖 |
| `source` | `locked` | 按 [sources.lock.json](config/sources.lock.json) 固定源码。`latest` 在任务开始时解析主仓库及五个 feed 的 `openwrt-25.12` 分支，并记录实际提交。第三方包、Smart 核心和 Docker 版本约束仍固定 |
| `cache` | `auto` | 复用并保存可用的编译缓存。`clean` 仅在本轮禁用跨任务缓存读写，仍保留任务内重试 |

`check` 不初始化源码树，也不验证上游实时可用性。首次试编建议保留 `locked`。如果上游 Docker 已高于锁定版本，任务停止并要求重新核对完整运行时，避免回退。锁定提交可追溯输入，无法保证两次编译逐字节一致。

## 编译缓存与失败重试

日常编译选择 `build + extended + locked`，缓存选项保留 `auto`。首次使用新流程时需要逐步填充缓存。后续任务能节省多少时间取决于成功保存了哪些内容、实际命中情况及上游变化。可在任务摘要查看已校验的组件，在各个 Restore 和 Save 步骤查看下载、上传是否成功。

| 复用内容 | 条件与范围 |
| --- | --- |
| 主机工具、交叉编译器 | 主仓库提交、展开配置、方案、构建路径和运行环境指纹一致。准备阶段成功后立即保存。恢复时核对目录摘要、完成标记和 GCC 目标架构。内核继续由当前源码构建 |
| Rust、Go 引导工具、Go 1.26 和 1.27 | 额外核对本轮实际解析的版本锁及相关包配方。逐个复用完成的编译结果，继续执行原来的安装步骤 |
| 部分大型程序 | 同样逐项检查完成标记、ARM64 文件和摘要。目前涵盖 Dufs、Shadowsocks Rust、OpenList、Xray、sing-box 完整版和 Docker Compose。所有 APK 都由本轮流程打包 |
| C/C++、Go 编译对象与依赖 | `ccache` 按方案回查旧缓存，由编译器缓存判断命中。Go 对象只在对应输入匹配时恢复。Go 模块和 Cargo 下载文件可在同方案跨版本复用。限制缓存体积，避免重复保存相同的完整结果 |

同一次任务内，`world` 失败时优先用单线程详细日志重试报错包。若该包用了缓存程序，先恢复原配方并只清理该包。成功后重新并行执行 `world`，无法识别具体包时保留原来的串行诊断。持续失败会让任务报错，便于定位原因。

跨任务重试时，即使后续编译、验收或上传失败，工作流仍会尝试保存已完成的部分。修复代码后在 `main` 上手动发起新任务。重跑旧任务用的是旧提交。取消、超时或缓存被[GitHub 清理](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching)时可能需要重编。怀疑缓存异常时用 `clean` 对照，不删除已有缓存。

工作流不缓存整棵源码树、签名密钥、根文件系统或固件。软件包安装、仓库签名、镜像生成及验收照常执行。`check` 仅运行离线测试，不读写上述缓存。

## 版本与许可证

`extended` 是个人定制版，`main` 是面向公开使用的标准版。仓库自行维护的原创文件使用 [MITNC-1.1](LICENSE)，这是一个带 No Capture 条款的 source-available 协议，明确不是 OSI 认可的标准开源许可证。ImmortalWrt、LuCI、第三方 feed、预编译组件和其他上游文件继续遵循各自原许可证。

## 功能选择

| 方案 | 显式选择的功能 |
| --- | --- |
| [基础版](config/base.packages) | R8125、PPPoE、IPv6、firewall4、dnsmasq-full、nftables、TUN、TProxy、WireGuard、LuCI 中文和 Bootstrap、TTYD、OpenClash 与 Smart 核心、Docker、Compose、DockerMan、Samba4、DiskMan、ext4 和 F2FS |
| [扩展版增量](config/extended.packages) | Aurora、iStore、QuickStart、易有云、FloatIP、Bandix、Dufs、FileBrowser Go、FileManager、OpenList、USB 打印、WOL、UPnP、HomeProxy、PassWall、dae、daed、Nikki、ACME、RAID 及部分无线驱动 |

- 扩展版使用 APK 和 [设备配置](config/r5s.config)。编译前检查配置展开结果，编译后逐项核对镜像清单。必须包缺失时任务失败。安装的服务仍需逐项配置，不要同时开启多个会接管路由或 DNS 的服务。
- 单独的卸载插件、AutoTimeSet、SysTools、LinkMount 及 Speedtest CLI 暂未列为随镜像交付项。仍需核对 25.12 兼容性、来源或再分发许可。
- 以 [25.12 的 Docker 配方](https://github.com/immortalwrt/packages/tree/openwrt-25.12/utils/dockerd)为基础，配套选择 Docker CLI / Engine 29.7.2、containerd 2.3.3、runc 1.4.3、tini 0.19.0，保留上游依赖版本及 Git 提交校验。Smart 核心来自 [OpenClash](https://github.com/vernesong/OpenClash)，下载后检查 SHA-256 和 AArch64 ELF 文件头。
- 保留板级网络默认值，检查镜像中 WAN 默认入站策略为 `REJECT`。移除易有云默认脚本自动添加 WAN 放行规则的动作。首次初始化关闭 OpenClash 代理，禁用 TTYD、UPnP 和易有云的开机自启。TTYD 页面在用户确认后同时启动终端并设置自启，关闭时停止服务并取消自启。连接外网前检查实际服务、监听范围和防火墙运行状态。
- 两版出厂默认开启软件流量卸载（`flow_offloading=1`），关闭硬件流量卸载（`flow_offloading_hw=0`）。构建会从镜像内的 `/etc/config/firewall` 读取并核对这两项，结果写入 `verification.json` 的 `firewall_defaults`。保留或恢复旧防火墙配置时，实际开关以旧配置为准。
- 扩展版明确不预装 WireGuard、OpenVPN 和 Tailscale 的运行包、LuCI 界面及相关内核模块。标准版仍保留 WireGuard，扩展版由构建校验强制排除这些包，避免不同 VPN 后端同时进入个人镜像。
- 不在公开仓库、Actions 输入、日志或产物中放入路由器备份、完整 UCI 配置、密钥、订阅、拨号信息、数据盘 UUID 或业务文件。第三方软件包含预编译组件，分发前应自行核对各自许可。

## 设备端 APK 软件源

全新安装默认直接使用 [ImmortalWrt 25.12-SNAPSHOT](https://mirrors.pku.edu.cn/immortalwrt/releases/25.12-SNAPSHOT/)，保留中文环境及手动设置镜像的能力。QuickStart 的软件源菜单提供北京大学、南京大学和 ImmortalWrt 官方源，只校验真实 `packages.adb` 索引，遇到南京大学的临时 429 或 5xx 会有限重试。系统源位于 `/etc/apk/repositories.d/distfeeds.list`，包括 `rockchip/armv8` 的目标包和 `aarch64_generic` 的 base、luci、packages、routing、telephony。扩展版另外保留 iStore 的 `compat.list` 与对应公钥。构建仍拉取锁定的 video 源码，设备端不启用上游未发布的 video 索引。

验收从成品读取源列表、首次启动脚本与软件源公钥，结果写入 `verification.json` 的 `apk_repositories`。源码锁不冻结在线仓库。升级时原有的 `opkg_mirror` 或 `apk_mirror` 设置可能改变实际地址，首次启动后可查看下列输出核对。

```sh
cat /etc/apk/repositories.d/*.list
uci -q get 'system.@imm_init[0].apk_mirror'
apk update
```

构建机还会把已核对的源列表、公钥及架构复制到空目录，用本次编译的主机版 APK 执行 `apk update`。结果单列在 `host_apk_update` 中。镜像内文件或公钥不匹配时验收失败，在线测试超时或索引未获确认时单独告警。构建机的网络结果不能代表路由器实际线路。

换源时只替换 ImmortalWrt 仓库的站点前缀，保留版本、架构和索引路径。不要混入 OpenWrt 或旧版 opkg 仓库。自编内核使用同一次编译的模块，避免在缺少对应 ABI 的情况下强制安装官方模块。不要用全量升级覆盖定制的 Docker 运行时和启动检查。

## 产物及验收

使用 [GitHub 托管 Ubuntu 运行器](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)和 350 分钟的编译任务上限。仅在临时托管机清理指定预装 SDK，安装依赖后剩余不足 30 GiB 时停止。扩展版首次编译仍可能受磁盘、下载速度或[作业时间限制](https://docs.github.com/en/actions/reference/limits)影响。`scripts/runner.sh` 专用于托管运行器，勿在个人电脑或服务器执行。

成功后可从该次任务的 Artifacts 下载附件，默认保留 7 天。已验收的公开成品会发布到 [Releases](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/releases)。解压后在目录内运行 `sha256sum -c SHA256SUMS`。校验涵盖下列文件。

- `*-squashfs-sysupgrade.img.gz`、`profiles.json`、`fwtool.json` 和完整安装包 `.manifest`。
- `lock.json`、`selection.json`、`resolved.config`、`package-report.json` 和 `verification.json`。差异报告比较选定方案与镜像清单，不读取旧设备。
- `kmods.tar` 收录镜像已安装的内核模块 APK，并核对各模块依赖的内核 ABI。它只用于对应构建，避免跨版本混装。

[验收脚本](scripts/verify.py)同时校验设备标识、镜像哈希、fwtool 元数据、解压长度、文件系统标志和 MBR。整个镜像只允许以下两条分区记录，扇区为 512 字节。

| 分区 | 起始扇区 | 扇区数 | 大小 | 文件系统 |
| --- | ---: | ---: | ---: | --- |
| p1 | 65,536 | 32,768 | 16 MiB | ext 系列启动分区 |
| p2 | 131,072 | 4,194,304 | 2,048 MiB | SquashFS |

镜像在第 4,325,376 扇区之前结束，禁止出现 p3 或 p4 记录。**整盘写入仍可能覆盖现有分区表并使数据分区失联。** 镜像检查不验证设备上的实际布局、升级脚本行为或能否启动。

## 迁移与 Docker 保护

1. 先在设备外保存可恢复的系统及数据副本。停写后备份容器可写层、绑定挂载、卷、服务定义和配置。备好回退介质，先用独立介质验证启动、网口与本地登录。
2. 逐项核对设备分区与当前系统的升级行为。保留分区表和保留配置是两个独立选项。建议保留分区表，分项恢复配置。不要把完整 OpenClash 目录塞进容量有限的启动分区。若提示布局不一致、整盘覆写或强刷，立即停止。
3. 设置管理口令，复核 LAN、WAN、IPv6、防火墙、DNS 和共享目录。按 ext4 文件系统 UUID 在本机配置挂载。不要在仓库中填写真实值。
4. [Docker 启动检查](overlay/usr/libexec/r5s-docker-check)面向已有 `overlay2` 数据盘。在本机配置 `dockerd.globals.data_root` 为 `/mnt/` 下的实际挂载点，`dockerd.globals.r5s_uuid` 为该文件系统 UUID，`dockerd.globals.storage_driver` 为 `overlay2`，不使用 `alt_config_file`。仅当存在唯一匹配的可写 ext4 块设备挂载及 `containers`、`overlay2`、`image/overlay2` 目录时才允许通过初始化脚本启动。
5. 先执行 `/usr/libexec/r5s-docker-check`，失败时检查 `logread -e r5s-docker`。挂载延迟、目录为空或 UUID 不符时保持 Docker 停止。确认数据、备份和容器重启策略后再启动，随后复核网络及冷启动恢复。检查只覆盖启动和重载入口，运行中丢盘不会自动停机。升级 dockerd 软件包可能替换初始化脚本，需重新验证保护。

## 离线检查

在有 Python 3.11 以上版本及 Bash 的环境中，从仓库根目录执行下列命令。样例不访问路由器，不调用编译器。

```sh
python3 -m unittest discover -s tests -v
bash tests/docker-guard.sh
bash tests/build-retry.sh
```
