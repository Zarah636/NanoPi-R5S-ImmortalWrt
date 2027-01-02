# NanoPi R5S · ImmortalWrt 个人定制版

这是为 NanoPi R5S 制作的 ImmortalWrt 25.12 个人定制固件。当前 `extended` 分支在标准功能上加入 QuickStart、iStore、证书管理和更多存储、代理插件。[`main` 标准版](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/tree/main)面向公开使用，选包和默认设置与本分支不同。

> 本分支的定制内容已经写入配方，但仍需以对应提交的构建和设备实测结果为准。刷机前请备份系统和数据，并准备好回退介质；整盘写入可能覆盖现有分区表。

## 这个版本有什么

- **网络与管理**：中文 LuCI、IPv6、PPPoE、QuickStart、iStore 和网页终端。
- **代理**：OpenClash、HomeProxy、PassWall、dae、daed 和 Nikki。多个接管路由或 DNS 的服务需要按实际用途配置，避免互相冲突。
- **容器与存储**：Docker、Compose、DockerMan、Samba、DiskMan、OpenList、Dufs 和文件管理工具。
- **其他功能**：ACME 证书管理、USB 打印、网络唤醒、UPnP、RAID 及部分无线网卡驱动。

扩展版明确排除 WireGuard、OpenVPN 和 Tailscale 的独立软件包、界面和相关内核模块；标准版保留 WireGuard。以上功能以实际构建的安装清单和验收报告为准。[基础选包](config/base.packages) · [扩展选包](config/extended.packages)

## 默认设置

- **终端**：默认关闭。在 LuCI 的「系统 → 终端」页面确认启用后，同时启动并设置自启；关闭时也会取消自启。登录前请先设置管理员密码。终端默认使用未加密的 HTTP，请仅在可信局域网使用。
- **软件源**：计划默认使用北京大学 ImmortalWrt 镜像，QuickStart 中可选北大、南大或官方源，并保留 iStore 和自定义源。新固件及实际网络环境仍需验证。
- **证书**：配方包含 ACME 管理工具。目标是出厂不申请证书，也不为 ACME 开放公网入站端口；新镜像默认行为和配置后的自动续期仍需验证。
- **其他服务**：OpenClash 默认关闭；UPnP 和易有云默认不设为开机自启。

## 下载与刷机

1. 查看 [Releases](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/releases)，确认发布说明、固件版本和附件是否完整。
2. 下载 `SHA256SUMS` 和其中列出的所有文件，在文件所在目录运行 `sha256sum -c SHA256SUMS` 校验。没有完整附件时，请先等待对应版本发布完成。
3. 在设备外备份系统和数据，建议先用独立介质验证启动、网口和登录，再迁移现有配置。
4. 升级前核对设备分区和升级方式。保留分区表与保留配置是不同的选项；出现整盘覆写或分区布局不符的提示时先停止。

历史上的首次 ARM64 扩展版构建早于本分支的定制调整，仍包含 WireGuard、OpenVPN 和 Tailscale，不能当作当前个人版。需要保留 Docker 数据或数据盘时，请先阅读[迁移与 Docker 保护](docs/maintenance-reference.md#迁移与-docker-保护)。

## 自己编译

1. 在 [Actions 页面](https://github.com/Zarah636/NanoPi-R5S-ImmortalWrt/actions/workflows/build.yml)打开 **NanoPi R5S · ImmortalWrt 25.12**，点击 **Run workflow**。
2. 分支选择 `extended`。个人版由分支决定，无需选择固件方案。
3. `mode` 选 `build`；`source` 首次建议选 `locked`（固定 ImmortalWrt 25.12.3 及配套软件源）；`cache` 可保留 `auto`。
4. 等任务完成后，在这次运行页面下载 Artifact，并查看验收报告和校验文件。

只检查配方时可把 `mode` 选成 `check`。它不会下载源码或编译固件，也不能确认上游软件源当时可用。工作流只在手动运行时启动，不会自动刷机或发布 Release。

### 编译缓存与失败重试

日常使用 `auto` 即可；需要排查缓存问题时可在本次选择 `clean`。失败后先查看首次错误和[构建记录](docs/build-history.md)，不要直接反复重跑完整编译。缓存范围和排错方法见[构建与维护参考](docs/maintenance-reference.md#编译缓存与失败重试)。

## 更多信息

- [构建与维护参考](docs/maintenance-reference.md)：软件源、缓存、镜像验收、迁移和离线检查。
- [构建记录](docs/build-history.md)：历次构建结果、尚未完成的验证及下次检查重点。
- [设备配置](config/r5s.config)、[基础源码锁](config/sources.lock.json)和[扩展源码锁](config/extended.lock.json)。

本仓库原创文件采用 [MITNC-1.1](LICENSE)，它包含 No Capture 条款，并非 OSI 认可的开源许可证。ImmortalWrt 和其他第三方组件仍遵循各自的许可证。
