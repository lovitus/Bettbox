# Bettbox Mesh & Persistent-Pin Builder

这个仓库自动跟随 [appshubcc/Bettbox](https://github.com/appshubcc/Bettbox) 的最新正式版（当前基线 `v1.20.6`），按顺序应用九个经过审核的功能补丁，构建完整上游 24 项双变体矩阵并发布同版号安装包。

应用内的 GitHub 入口、检查更新接口与安装包自动下载校验均指向：

https://github.com/lovitus/Bettbox

## 补丁边界

仓库只保存精简的 builder 脚本、工作流、契约测试与 `patches/` 目录下的九个模块化 `git format-patch` 补丁（0002 起基于 `v1.20.6` 生成），由 `scripts/apply-upstream-patches.py` 统一应用：

1. `0001-feat-core-persistent-pin.patch` — 移植 [MetaCubeX/mihomo PR #2627](https://github.com/MetaCubeX/mihomo/pull/2627) 的完整功能：在仍有存活节点时避免选择超时节点，并为 `url-test` 与 `fallback` 代理组提供 `persistent-pin`、`pin-unhealthy-log-interval` 和 `persistent-pin-auto-unfix-threshold`。补丁字节保持不变，应用脚本仅针对已审核的上游改动做唯一匹配的适配并 `--amend` 回同一提交：`v1.20.5` 的 SmartPick 钩子移到固定节点处理之后（且仅接受存活节点）、`v1.20.4` 起 `fallback` 中重复且无锁读取的 `firstAliveProxy` 块被移除、`keep-fixed` 测速分支内加入 `PersistentPinAware` 保护。
2. `0002-feat-nodes-socks-share-links.patch`（Go）— 基于上游 `patch_compat.go` 与 `core/profile/` 扩展 `socks5s://` / `socks5+tls://`、Shadowrocket 整段 Base64 与 Telegram SOCKS（`tg://socks`、`https://{t.me,telegram.me,telegram.dog}/socks`）分享链接解析，导出带 TLS 参数的 SOCKS5 链接，导入时忽略 `#` 注释行，并校验 SOCKS 节点的服务器与端口。
3. `0003-feat-nodes-protocol-templates.patch`（Dart）— 在 WARP 同级提供 EasyTier、ZeroTier、Tailscale 与 SOCKS 新建入口、可编辑本地化模板，以及节点编辑器内的字段参考页/侧栏。
4. `0004-feat-core-node-injection-guards.patch`（Go）— 内核侧防护：经由 proxy-provider `dialer-proxy` 的前置环路、对 include-all/filter 代理组（任意类型）以精确名称过滤加入、与 provider 节点重名时跳过直接插入。
5. `0005-feat-nodes-underlay-and-local-fronts.patch`（Dart）— 非托管与脚本配置下的「仅入网 / 待用前置」模式、`url-test`/`fallback`/`load-balance` 类型角标、始终显示的分组编辑器、本机节点一键前置以及传递性前置环路拦截（保存时同时清洗按配置或全局脚本的绑定）；新增组网节点默认仅入网，本机前置节点生效时不再误报「前置缺失」。上游 `v1.20.4` 已放开注入代理组类型、托管模式已支持库节点前置，这两部分直接沿用上游实现。
6. `0006-feat-easytier-readiness-and-status.patch` — 在 EasyTier 冷启动拨号与手动激活时等待 OSPF 对端路由及 DHCP 虚拟 IPv4 就绪，并在对端尚未连通前维持 `starting` 状态与节流的 `connect_error` 诊断提示。
7. `0007-feat-easytier-relay-control.patch` — 暴露 EasyTier 原生 `[flags]` 中继控制选项 `disable-relay-data`、`disable-relay-kcp` 与 `relay-network-whitelist`（显式设为空字符串 `""` 禁止为外部网络中继，省略保持默认），并在节点编辑器中补充字段参考与「纯客户端（禁中继 + 不监听）」场景模板。
8. `0008-feat-nodes-manual-input-protocol-catalog.patch`（Dart + Go 契约测试）— 为「手动输入」与「编辑节点」扩展覆盖 22 种协议（主流 8 项：`vless`、`vmess`、`ss`、`trojan`、`hysteria2`、`tuic`、`anytls`、`naive`；隧道与基础 5 项：`wireguard`/AmneziaWG、`masque`、`socks5`、`http`、`ssh`；进阶与专用 6 项：`snell`、`mieru`、`ssr`、`hysteria`、`trusttunnel`、`sudoku`；组网 3 项：`easytier`、`zerotier`、`tailscale`）的双层模板库（先展示按传输×安全拆分的「精简实战预设」，再展示全注释自包含且开箱可通过 `ParseProxy` 校验的「详尽自包含模板」与字段一键插入参考），修复「手动输入」缺失的 YAML 语法高亮/行注释/查找替换并支持 `type:` 实时协议识别切换（不增加添加节点首页卡片）。
9. `0009-feat-easytier-stealth-transports.patch`（Go + Dart）— 通过进程内 `SocketFactory` 虚拟哨兵拨号解耦兼容 [lovitus/easytier](https://github.com/lovitus/easytier) v4 的 `quic-hy2://`（TLS 1.3 HTTP/3 + EKM 双向鉴权 + 可选 `?stealth=salamander` 全包混淆 + BBRv2/Brutal/单向分片流与 QUIC Datagram 复用）与 `tls-stealth://`（TLS 1.3 `h2`/`http/1.1` + EKM 双向鉴权零额外协程直通），并提供 `transport-priority`（默认 `auto` / `stealth-fallback`：无需配置即可自动优先按 `quic-hy2` `:端口+4` -> `400ms` `tls-stealth` `:端口+4` -> 兼容原版 `tcp` `:端口` 握手；可选 `stealth-first`、`speed-first`、`compatibility-first` 或逗号列表）以及编辑器右侧带 `[lovitus/easytier 专有]` 标注的预设与 `-p` 参数参考。节点闲置时随内核空闲回收保持零端口监听、零额外内存与零电量消耗。

若未来上游合并其中某项特性或调整相关源码，只需独立移除或刷新对应 `.patch` 并同步更新 `scripts/verify-source.sh` 审核清单，绝不静默跳过冲突。

## 自动化与验证门禁

定时工作流（`follow-upstream-releases.yml`，仅在 `main` 上触发构建）每天检查上游最新的正式版，若尚未镜像则只构建这一个版本，不再逐个补齐旧版本或预发布版；也可通过 `sync-build-release.yml` 手动触发指定 `upstream_tag` 或运行 `validation_only=true` 预验收。针对已证实的瞬时构建故障（托管 Runner 无法分配或 Android Maven Central HTTP 429），`retry-release.yml`（`scripts/retry_release.py`）会自动延迟重试失败任务。

每次构建依次通过以下门禁：

1. **Builder 自检**：运行 `bash -n scripts/*.sh` 与 `python3 -m unittest discover -s tests -v`。
2. **上游特性重叠放行门禁（`scripts/check_upstream_drift.py --mode release-gate`）**：在应用补丁前对纯净上游源码做 100% 本地确定性扫描；若上游已原生合入 `0001`–`0009` 中任意特性或破坏已审核锚点，立即失败拦截（fail-closed）并触发构建告警，防止无人值守发布静默叠入重复或冲突逻辑（仅在手动 `workflow_dispatch` 时支持 `skip_overlap_gate=true` 应急跳过）。
3. **源码补丁与矩阵门禁（`scripts/verify-source.sh`）**：核对精确提交序列、受审文件白名单、`gofmt`、应用内更新链接、功能锚点、Linux 仅网络 capabilities（上游新增的 `cap_sys_ptrace` 由 `patch-app-links.sh` 移除）、`.fvmrc` 版本以及上游 24 项构建矩阵与 Windows 便携包规则。
4. **纯净源码归档**：在测试编译污染工作区前生成 `source.tgz`，确保构建矩阵与最终发布的 `patched-source.tar.gz` 完全纯净。
5. **Go 与 Flutter 自动化测试**：
   - `source/core`（默认精简版与 `-tags with_gvisor` Standard 版）单元测试；
   - `source/core/Clash.Meta`（含 `-race` 并发检查与完整树测试）；
   - `dart run intl_utils:generate` 多语言同步校验、Rust `code_forge` 原生库编译、`flutter analyze` 与 `flutter test`。
6. **全矩阵构建与 Linux 真实安装校验（`scripts/verify-linux-packages.sh`）**：构建全部 24 个目标，并在 GitHub-hosted Linux runner 上实际安装 DEB/RPM，验证 `/usr/share/Bettbox/BettboxCore` 的 `0755:root:root` 权限、`cap_net_bind_service,cap_net_admin,cap_net_raw=ep` capabilities 及 Polkit 规则。
7. **独立任务签名与全量产物校验（`scripts/validate-release-assets.sh`）**：构建 job 不读取任何签名密钥；仅当 34 个同版号发行文件完整、非空、无多余文件且 `sha256sums.txt`（34 项）与 `SHA256SUMS`（37 项，含源码归档与 `SOURCE_PROVENANCE.json`）严格匹配后，才将草稿 Release 原子公开。

### 上游漂移与特性重叠周检（`check-upstream-drift.yml`）

每周一 UTC 定时工作流（`check-upstream-drift.yml`，亦支持 `workflow_dispatch` 手动触发）自动浅克隆 `appshubcc/Bettbox@main` 与稀疏克隆 `MetaCubeX/mihomo@Meta`，运行 `scripts/check_upstream_drift.py --mode full`：

- 扫描 `appshubcc/Bettbox@main` 是否已原生合入 `0001`–`0009` 补丁功能或改动关键锚点；
- 在临时副本中预演全部 9 个补丁、`patch-app-links.sh` 与 `verify-source.sh`，提前数周捕获即将影响下一正式版的冲突；
- 检查 `MetaCubeX/mihomo@Meta`（及 PR #2627 状态）是否合入 `persistent-pin` / SOCKS 分享链接或重构了关键函数；
- 将结构化报告输出至 Job Summary，并通过单一去重 Issue（`[automation] Upstream drift / patch overlap detected`）持续追踪漂移，在问题恢复后自动关闭。

## 构建矩阵（24 项 -> 34 个发行文件）

| 平台 | 架构/变体 | Runner |
|---|---|---|
| Android | arm64-v8a / x86_64 / armeabi-v7a / universal | ubuntu-24.04 |
| Windows | amd64 / amd64 compatible | windows-2022 |
| Windows | arm64 | windows-11-arm |
| macOS | Apple Silicon (arm64) / Intel (amd64) | macos-15-intel |
| Linux | amd64 / amd64 compatible | ubuntu-22.04 |
| Linux | arm64 | ubuntu-24.04-arm |

每个目标均同时构建默认精简版与带 `standard` 标记的完整版（含 EasyTier、Tailscale、ZeroTier、Naive、fake-tcp 与 gVisor）。全部目标（含 Compatible）使用 Go 1.25.x，以支持上游 `setup.dart` 设置的 `GOEXPERIMENT=nogreenteagc`；Windows/Linux Compatible 仍使用 `GOAMD64=v1`。

## 签名策略与 Repository Secrets

- **Android（强制固定签名，无缝覆盖升级）**：
  - 优先读取标准四项 Secrets：`KEYSTORE`（无换行 Base64）、`KEY_ALIAS`、`STORE_PASSWORD`、`KEY_PASSWORD`；
  - 若未设置 `KEYSTORE`，自动使用仓库现有的 `PR662_ANDROID_SIGNING`（PKCS#12 JSON Secret）；
  - 可选配置仓库变量 `EXPECTED_ANDROID_CERT_SHA256` 锁定签名证书指纹，防止意外更换密钥导致覆盖安装失败。
- **macOS（自动识别公证密钥 / Ad-hoc 降级）**：
  - 当 6 项 Apple Secrets（`MACOS_CERTIFICATE_P12`、`MACOS_CERTIFICATE_PASSWORD`、`MACOS_SIGN_IDENTITY`、`APP_STORE_CONNECT_API_KEY_P8`、`APP_STORE_CONNECT_KEY_ID`、`APP_STORE_CONNECT_ISSUER_ID`）全部配置时，执行完整的 Developer ID 签名、Apple Notarization、staple 与 Gatekeeper 验证（若配置不完整或公证失败则直接终止，绝不静默降级）；
  - 当 6 项 Apple Secrets 均未配置时，执行完整的内层至外层 `codesign --sign -` ad-hoc 签名与挂载验证，并在 Release Notes 与 `SOURCE_PROVENANCE.json` 中明确标注未公证状态及首次安装的 `sudo xattr -cr /Applications/Bettbox.app` 说明。
- **Windows**：当前安装包与便携包均明确作为 **unsigned** 发布。
- **Linux**：沿用上游 AppImage、DEB 与 RPM 打包，不涉及代码签名。

## License

Builder 脚本和补丁按 GPL-3.0 发布；Bettbox 和 mihomo 的源码及构建产物继续遵守各自上游许可证。
