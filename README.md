# NanoPi R5S · ImmortalWrt

这是一个为 NanoPi R5S 制作的 ImmortalWrt 25.12 固件项目。`main` 是面向公开使用的标准版，提供路由、代理、容器和文件共享等常用功能。需要自行调整选包或编译方式时，可以在本仓库的基础上修改。

项目另有 [`extended` 个人定制版](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/tree/extended)，包含更多插件，选包和默认设置与标准版不同。

> 当前分支的固件是否可用，请以对应构建的验收结果为准。刷机前请备份系统和数据，并准备好回退介质；整盘写入可能覆盖现有分区表。

## 标准版有什么

- **网络与管理**：中文 LuCI、IPv6、PPPoE、WireGuard、网页终端。
- **代理**：OpenClash 和 Smart 内核。首次启动时 OpenClash 默认关闭。
- **容器与存储**：Docker、Compose、DockerMan、Samba 文件共享和 DiskMan。
- **文件系统**：支持 ext4、F2FS、exFAT、NTFS 和 FAT。

以上是配方中选择的功能，实际安装情况以该次构建的清单和验收报告为准。[完整选包清单](config/base.packages)

网页终端默认关闭，需要在 LuCI 的「系统 → 终端」页面确认启用；关闭时也会取消自启。登录终端前请先设置管理员密码。终端默认使用未加密的 HTTP，请仅在可信局域网使用。

`extended` 有 QuickStart、iStore、ACME 和更多插件，且不预装 WireGuard、OpenVPN 或 Tailscale；标准版保留 WireGuard。两个分支的差异以各自的选包清单为准。

## 下载与刷机

1. 查看 [Releases](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/releases)，确认发布说明、固件版本和附件是否完整。历史版本可能来自分支拆分之前，不能默认等同于当前标准版。
2. 下载 `SHA256SUMS` 和其中列出的所有文件，在文件所在目录运行 `sha256sum -c SHA256SUMS` 校验。没有完整附件时，请先等待对应版本发布完成。
3. 在设备外备份系统和数据。建议先用独立介质验证启动、网口和登录，再考虑迁移现有配置。
4. 升级前核对设备分区和升级方式。保留分区表与保留配置是不同的选项；出现整盘覆写或分区布局不符的提示时先停止。

需要保留现有 Docker 数据或数据盘时，请先阅读[迁移与 Docker 保护](docs/maintenance-reference.md#迁移与-docker-保护)。构建通过不能保证设备可启动，也不能保证升级时保留数据。

## 自己编译

1. 在本仓库的 [Actions 页面](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/actions/workflows/build.yml)打开 **NanoPi R5S · ImmortalWrt 25.12**，点击 **Run workflow**。
2. 分支选择 `main`。标准版由分支决定，无需选择固件方案。
3. `mode` 选 `build`；`source` 首次建议选 `locked`（固定 ImmortalWrt 25.12.3 及配套软件源）；`cache` 可保留 `auto`。
4. 等任务完成后，在这次运行页面下载 Artifact，并查看验收报告和校验文件。

如果只想检查配方，把 `mode` 选成 `check`。它不会下载源码或编译固件，也不能确认上游软件源当时可用。工作流只在手动运行时启动，不会自动刷机或发布 Release。

### 编译缓存与失败重试

日常使用 `auto` 即可；需要排查缓存问题时可在本次选择 `clean`。失败后应先查看首次错误和[构建记录](docs/build-history.md)，不要直接反复重跑完整编译。缓存范围和排错方法见[构建与维护参考](docs/maintenance-reference.md#编译缓存与失败重试)。

## 更多信息

- [构建与维护参考](docs/maintenance-reference.md)：软件源、缓存、镜像验收、迁移和离线检查。
- [构建记录](docs/build-history.md)：历次构建结果及下次验证重点。
- [设备配置](config/r5s.config)与[源码锁](config/sources.lock.json)。

本仓库原创文件采用 [MITNC-1.1](LICENSE)，它包含 No Capture 条款，并非 OSI 认可的开源许可证。ImmortalWrt 和其他第三方组件仍遵循各自的许可证。
