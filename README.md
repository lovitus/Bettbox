# Bettbox Mesh & Persistent-Pin Builder

这个仓库自动跟随 [appshubcc/Bettbox](https://github.com/appshubcc/Bettbox) 自 `v1.20.3` 起的正式版和预发布版，按顺序应用五个经过审核的功能补丁，构建完整上游 24 项双变体矩阵并发布同版号安装包。

应用内的 GitHub 入口、检查更新接口与安装包自动下载校验均指向：

https://github.com/lovitus/Bettbox

## 补丁边界

仓库只保存精简的 builder 脚本、工作流、契约测试与 `patches/` 目录下的五个模块化 `git format-patch` 补丁：

1. `0001-feat-core-persistent-pin.patch` — 移植 [MetaCubeX/mihomo PR #2627](https://github.com/MetaCubeX/mihomo/pull/2627) 的完整功能：在仍有存活节点时避免选择超时节点，并为 `url-test` 与 `fallback` 代理组提供 `persistent-pin`、`pin-unhealthy-log-interval` 和 `persistent-pin-auto-unfix-threshold`。
2. `0002-feat-nodes-mesh-and-socks-templates.patch` — 为 EasyTier、ZeroTier、Tailscale 与 SOCKS 提供一级节点新建入口、可编辑本地化配置模板、字段参考说明以及前端/内核保存校验。
3. `0003-feat-nodes-auto-group-injection.patch` — 支持将非托管配置中的自定义节点（含直连注入与落地节点 `dialer-proxy` 模式）绑定至 `url-test`、`fallback` 和 `load-balance` 代理组，提供显式「仅入网 / 待用前置」模式与本机节点一键前置选择，并在前端与内核双重拦截代理环路（对应上游 Issue #690）。
4. `0004-feat-easytier-readiness-and-status.patch` — 在 EasyTier 冷启动拨号与手动激活时等待 OSPF 对端路由及 DHCP 虚拟 IPv4 就绪，并在对端尚未连通前维持 `starting` 状态与节流的 `connect_error` 诊断提示。
5. `0005-feat-easytier-stealth-obfs.patch` — 提供可选的 `stealth-mode` 与 `stealth-window-secs` 节点字段，纯 Go 实现 [lovitus/easytier](https://github.com/lovitus/easytier) Stealth v1（TCP/UDP 门控、`Noise_XX` 会话桥接与原版自动回退）完整协议兼容。

若未来上游合并其中某项特性或调整相关源码，只需独立移除或刷新对应 `.patch` 并同步更新 `scripts/verify-source.sh` 审核清单，绝不静默跳过冲突。

## 自动化与验证门禁

定时工作流（`follow-upstream-releases.yml`）每天对照上游自 `v1.20.3`（`2026-12-01T16:26:08Z`）起发布的正式版和预发布版，按发布时间逐个补齐未镜像版本；也可通过 `sync-build-release.yml` 手动触发指定 `upstream_tag` 或运行 `validation_only=true` 预验收。

每次构建依次通过以下门禁：

1. **Builder 自检**：运行 `bash -n scripts/*.sh` 与 `python3 -m unittest discover -s tests -v`。
2. **源码补丁与矩阵门禁（`scripts/verify-source.sh`）**：核对精确提交序列、受审文件白名单、`gofmt`、应用内更新链接、功能锚点、`.fvmrc` 版本以及上游 24 项构建矩阵与 Windows 便携包规则。
3. **纯净源码归档**：在测试编译污染工作区前生成 `source.tgz`，确保构建矩阵与最终发布的 `patched-source.tar.gz` 完全纯净。
4. **Go 与 Flutter 自动化测试**：
   - `source/core`（默认精简版与 `-tags with_gvisor` Standard 版）单元测试；
   - `source/core/Clash.Meta`（含 `-race` 并发检查与完整树测试）；
   - `dart run intl_utils:generate` 多语言同步校验、Rust `code_forge` 原生库编译、`flutter analyze` 与 `flutter test`。
5. **全矩阵构建与 Linux 真实安装校验（`scripts/verify-linux-packages.sh`）**：构建全部 24 个目标，并在 GitHub-hosted Linux runner 上实际安装 DEB/RPM，验证 `/usr/share/Bettbox/BettboxCore` 的 `0755:root:root` 权限、`cap_net_bind_service,cap_net_admin,cap_net_raw=ep` capabilities 及 Polkit 规则。
6. **独立任务签名与全量产物校验（`scripts/validate-release-assets.sh`）**：构建 job 不读取任何签名密钥；仅当 34 个同版号发行文件完整、非空、无多余文件且 `sha256sums.txt`（34 项）与 `SHA256SUMS`（37 项，含源码归档与 `SOURCE_PROVENANCE.json`）严格匹配后，才将草稿 Release 原子公开。

## 构建矩阵（24 项 -> 34 个发行文件）

| 平台 | 架构/变体 | Runner |
|---|---|---|
| Android | arm64-v8a / x86_64 / armeabi-v7a / universal | ubuntu-24.04 |
| Windows | amd64 / amd64 compatible | windows-2022 |
| Windows | arm64 | windows-11-arm |
| macOS | Apple Silicon (arm64) / Intel (amd64) | macos-15-intel |
| Linux | amd64 / amd64 compatible | ubuntu-22.04 |
| Linux | arm64 | ubuntu-24.04-arm |

每个目标均同时构建默认精简版与带 `standard` 标记的完整版（含 EasyTier、Tailscale、ZeroTier、fake-tcp 与 gVisor）。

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
