#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Patch Series Manifest (rebased onto upstream v1.20.6; applied by apply-upstream-patches.py)
# ==============================================================================
PATCH_SUBJECTS=(
  # 0001-feat-core-persistent-pin.patch
  "feat(core): add optional persistent pin with auto-unfix threshold for url-test and fallback"
  # 0002-feat-nodes-socks-share-links.patch
  "feat(nodes): add socks5 share links, import comments, and validation"
  # 0003-feat-nodes-protocol-templates.patch
  "feat(nodes): add protocol templates and config reference for mesh and socks5 nodes"
  # 0004-feat-core-node-injection-guards.patch
  "feat(core): guard node injection against provider cycles and filtered groups"
  # 0005-feat-nodes-underlay-and-local-fronts.patch
  "feat(nodes): add underlay-only mode, group type badges, and local front proxy chips"
  # 0006-feat-easytier-readiness-and-status.patch
  "feat(easytier): wait for route readiness and surface connect status"
  # 0007-feat-easytier-relay-control.patch
  "feat(easytier): expose native disable-relay-data, disable-relay-kcp, and relay-network-whitelist flags"
  # 0008-feat-nodes-manual-input-protocol-catalog.patch
  "feat(nodes): add 22-protocol YAML template catalog and live protocol switcher for manual input"
  # 0009-feat-easytier-stealth-transports.patch
  "feat(easytier): support lovitus quic-hy2 and tls-stealth peer transports with auto priority"
)
BUILDER_LINK_SUBJECT='chore(builder): point updates and releases to lovitus/Bettbox'

PATCHED_FILES=(
  # --- Patch 0001: persistent-pin (core/Clash.Meta) ---
  'core/Clash.Meta/adapter/outboundgroup/fallback.go'
  'core/Clash.Meta/adapter/outboundgroup/groupbase.go'
  'core/Clash.Meta/adapter/outboundgroup/parser.go'
  'core/Clash.Meta/adapter/outboundgroup/persistent_pin_test.go'
  'core/Clash.Meta/adapter/outboundgroup/urltest.go'
  'core/Clash.Meta/adapter/outboundgroup/util.go'
  'core/Clash.Meta/docs/config.yaml'
  'core/Clash.Meta/hub/route/groups.go'
  # --- Patch 0002: SOCKS share links, import comments & validation (Go) ---
  'core/Clash.Meta/common/convert/converter.go'
  'core/Clash.Meta/common/convert/socks.go'
  'core/Clash.Meta/common/convert/socks_test.go'
  'core/profile/nodes.go'
  'core/profile/nodes_import.go'
  'core/profile/proxy_share.go'
  'core/profile/socks_nodes.go'
  'core/profile/socks_nodes_test.go'
  # --- Patch 0003: EasyTier / ZeroTier / Tailscale / SOCKS templates & reference (Dart) ---
  'lib/pages/editor.dart'
  'lib/views/profiles/edit_node.dart'
  'lib/views/profiles/node_reference_view.dart'
  'lib/views/profiles/node_templates_data.dart'
  'lib/views/profiles/nodes.dart'
  'test/views/profiles/node_templates_test.dart'
  # --- Patch 0004: node injection guards (Go; also touches core/profile/nodes.go) ---
  'core/profile/nodes_groups.go'
  'core/profile/nodes_groups_test.go'
  # --- Patch 0005: underlay-only mode, badges & local front chips (Dart; also edit_node/nodes) ---
  'lib/views/profiles/node_group_binding.dart'
  'test/views/profiles/edit_node_groups_test.dart'
  # --- Patch 0006: EasyTier route readiness & overlay connect status ---
  'core/Clash.Meta/adapter/outbound/easytier.go'
  'core/Clash.Meta/adapter/outbound/easytier_readiness_test.go'
  'core/Clash.Meta/adapter/outbound/patch_overlay_easytier.go'
  # --- Patch 0007: EasyTier native relay-control flags (also easytier.go, node_templates_*) ---
  'core/Clash.Meta/adapter/outbound/easytier_relay_test.go'
  'core/Clash.Meta/adapter/outbound/easytier_stub.go'
  'core/Clash.Meta/component/easytier/toml.go'
  'core/Clash.Meta/component/easytier/toml_relay_test.go'
  # --- Patch 0008: 22-protocol manual-input catalog & live protocol switcher (also editor, node_reference_view, node_templates_*, nodes) ---
  'core/profile/node_templates_catalog_test.go'
  'lib/views/profiles/node_templates_catalog_extra.dart'
  'lib/views/profiles/node_templates_catalog_mainstream.dart'
  # --- Patch 0009: lovitus/easytier quic-hy2 & tls-stealth peer transports (also easytier.go, easytier_stub.go, toml.go, editor, node_reference_view, node_templates_*) ---
  'core/Clash.Meta/adapter/outbound/easytier_stealth_test.go'
  'core/Clash.Meta/component/easytier/platform.go'
  'core/Clash.Meta/component/easytier/stealth.go'
  'core/Clash.Meta/component/easytier/stealth_test.go'
  # --- Builder repository link rewrite ---
  'lib/common/constant.dart'
  'lib/views/about.dart'
)
# Rewritten by patch-app-links.sh to network-only capabilities when upstream grants cap_sys_ptrace.
LINUX_CAP_FILES=(
  'lib/common/system.dart'
  'linux/packaging/deb/make_config.yaml'
  'linux/packaging/rpm/make_config.yaml'
)
LINUX_NETWORK_CAPS='cap_net_admin,cap_net_bind_service,cap_net_raw=+ep'

# Format: 'relative/path/to/file::fixed substring anchor'
FEATURE_ANCHORS=(
  # --- Patch 0001: persistent-pin anchors ---
  'core/Clash.Meta/adapter/outboundgroup/parser.go::PersistentPin                   bool'
  'core/Clash.Meta/adapter/outboundgroup/parser.go::group:"persistent-pin,omitempty"'
  'core/Clash.Meta/adapter/outboundgroup/parser.go::group:"pin-unhealthy-log-interval,omitempty"'
  'core/Clash.Meta/adapter/outboundgroup/parser.go::group:"persistent-pin-auto-unfix-threshold,omitempty"'
  'core/Clash.Meta/adapter/outboundgroup/groupbase.go::proxy.AliveForTestUrl(url)'
  'core/Clash.Meta/adapter/outboundgroup/urltest.go::persistentPinAutoUnfixThreshold'
  'core/Clash.Meta/adapter/outboundgroup/fallback.go::persistentPinAutoUnfixThreshold'
  'core/Clash.Meta/hub/route/groups.go::PersistentPinAware'
  # --- Patch 0002: SOCKS converter & validation anchors ---
  'core/Clash.Meta/common/convert/socks.go::func parseSocksShareLink('
  'core/profile/nodes_import.go::isTelegramSocksURL'
  'core/profile/nodes_import.go::socks5+tls'
  'core/profile/socks_nodes.go::func validateNodeMapping('
  'core/profile/nodes.go::stripURIInputComments(text)'
  # --- Patch 0003: protocol template & reference anchors ---
  'lib/views/profiles/node_reference_view.dart::class NodeConfigReferenceView'
  'lib/views/profiles/nodes.dart::EditorPage buildNodeEditorPage('
  # --- Patch 0004: core injection guard anchors ---
  'core/profile/nodes_groups.go::combineGroupFilter'
  'core/profile/nodes_groups.go::canInsertExplicitProxy'
  'core/profile/nodes.go::dialerReachWithProviders('
  # --- Patch 0005: underlay mode, scripted-aware binding & cycle-prevention anchors ---
  'lib/views/profiles/node_group_binding.dart::frontBlockedGroupsOf'
  'lib/views/profiles/node_group_binding.dart::localFrontCandidatesOf'
  'lib/views/profiles/node_group_binding.dart::underlayChipLabelOf'
  'lib/views/profiles/edit_node.dart::script: _scripted ? sanitizedBinding ?? latest.script'
  # --- Patch 0006: EasyTier readiness & connect_error status anchors ---
  'core/Clash.Meta/adapter/outbound/easytier.go::func (e *EasyTier) waitRouteReady('
  'core/Clash.Meta/adapter/outbound/easytier.go::func (e *EasyTier) recordConnectError('
  'core/Clash.Meta/adapter/outbound/patch_overlay_easytier.go::result.State = OverlayStarting'
  # --- Patch 0007: EasyTier native relay-control flags anchors ---
  'core/Clash.Meta/component/easytier/toml.go::writeOptionalBoolField(&encoded, "disable_relay_data", c.DisableRelayData)'
  'core/Clash.Meta/component/easytier/toml.go::writeOptionalBoolField(&encoded, "disable_relay_kcp", c.DisableRelayKCP)'
  'core/Clash.Meta/component/easytier/toml.go::writeOptionalStringField(&encoded, "relay_network_whitelist", c.RelayNetworkWhitelist)'
  'core/Clash.Meta/adapter/outbound/easytier.go::proxy:"disable-relay-data,omitempty"'
  'core/Clash.Meta/adapter/outbound/easytier.go::proxy:"disable-relay-kcp,omitempty"'
  'core/Clash.Meta/adapter/outbound/easytier.go::proxy:"relay-network-whitelist,omitempty"'
  'core/Clash.Meta/adapter/outbound/easytier_stub.go::proxy:"relay-network-whitelist,omitempty"'
  "lib/views/profiles/node_templates_data.dart::key: 'disable-relay-data'"
  "lib/views/profiles/node_templates_data.dart::key: 'disable-relay-kcp'"
  "lib/views/profiles/node_templates_data.dart::key: 'relay-network-whitelist'"
  "lib/views/profiles/node_templates_data.dart::id: 'et-client-no-relay'"
  # --- Patch 0008: 22-protocol manual-input catalog & live protocol switcher anchors ---
  'lib/views/profiles/node_templates_data.dart::final List<NodeProtocolSpec> allNodeProtocolSpecs ='
  'lib/views/profiles/node_templates_data.dart::NodeProtocolSpec? detectYamlNodeProtocolSpec('
  "lib/views/profiles/node_templates_catalog_mainstream.dart::kind: 'vless'"
  "lib/views/profiles/node_templates_catalog_extra.dart::kind: 'wireguard'"
  'lib/views/profiles/node_reference_view.dart::final List<NodeProtocolSpec>? availableSpecs;'
  'lib/views/profiles/nodes.dart::bool enableProtocolSelector = false,'
  'core/profile/node_templates_catalog_test.go::func TestAll22DartNodeProtocolTemplatesParseCleanly('
  # --- Patch 0009: lovitus/easytier quic-hy2 & tls-stealth peer transports anchors ---
  'core/Clash.Meta/component/easytier/stealth.go::func ParseTransportPriority('
  'core/Clash.Meta/component/easytier/stealth.go::func (r *StealthRegistry) DialDirectTCP('
  'core/Clash.Meta/component/easytier/stealth.go::func dialQUICHy2('
  'core/Clash.Meta/component/easytier/stealth.go::func dialTLSStealth('
  'core/Clash.Meta/component/easytier/platform.go::func ServicesWithStealth('
  'core/Clash.Meta/component/easytier/toml.go::func (c Config) RenderTOMLWithStealth('
  'core/Clash.Meta/adapter/outbound/easytier.go::proxy:"transport-priority,omitempty"'
  'core/Clash.Meta/adapter/outbound/easytier_stub.go::proxy:"transport-priority,omitempty"'
  "lib/views/profiles/node_templates_data.dart::key: 'transport-priority'"
  "lib/views/profiles/node_templates_data.dart::key: 'peers (quic-hy2://)'"
  "lib/views/profiles/node_templates_data.dart::key: 'peers (tls-stealth://)'"
  "lib/views/profiles/node_templates_data.dart::id: 'et-lovitus-stealth'"
)
# ==============================================================================

source_root="${1:?usage: verify-source.sh SOURCE_ROOT UPSTREAM_COMMIT}"
upstream_commit="${2:?usage: verify-source.sh SOURCE_ROOT UPSTREAM_COMMIT}"
py_cmd="$(command -v python3 || command -v python)"
[[ -n "$py_cmd" ]] || { echo 'python3 or python is required' >&2; exit 1; }

cd "$source_root"

expected_subjects="$(printf '%s\n' "${PATCH_SUBJECTS[@]}" "$BUILDER_LINK_SUBJECT")"
actual_subjects="$(git log --reverse --format='%s' "${upstream_commit}..HEAD")"
if [[ "$actual_subjects" != "$expected_subjects" ]]; then
  echo "unexpected commits applied after upstream ${upstream_commit}" >&2
  diff -u <(printf '%s\n' "$expected_subjects") <(printf '%s\n' "$actual_subjects") || true
  exit 1
fi

expected_files="$(printf '%s\n' "${PATCHED_FILES[@]}" | LC_ALL=C sort -u)"
if git grep -q cap_sys_ptrace "$upstream_commit" -- lib/common/system.dart; then
  expected_files="$(printf '%s\n' "$expected_files" "${LINUX_CAP_FILES[@]}" | LC_ALL=C sort -u)"
  for path in "${LINUX_CAP_FILES[@]}"; do
    if ! grep -Fq "$LINUX_NETWORK_CAPS" "$path"; then
      echo "missing network-only Linux capabilities in ${path}" >&2
      exit 1
    fi
  done
fi
if grep -Fq cap_sys_ptrace "${LINUX_CAP_FILES[@]}"; then
  echo 'unexpected Linux process tracing capability (cap_sys_ptrace)' >&2
  exit 1
fi
# The retired lovitus/easytier v3 stealth wrapper must not come back through the templates.
if grep -Eq 'stealth-window-secs|stealth-protocols|policy_proxy|underlay-candidate-guard' lib/views/profiles/node_templates_*.dart; then
  echo 'retired EasyTier v3 stealth fields found in node templates' >&2
  exit 1
fi
actual_files="$(git diff --name-only "${upstream_commit}..HEAD" | LC_ALL=C sort)"
if [[ "$actual_files" != "$expected_files" ]]; then
  echo 'the patch series changed files outside the reviewed scope' >&2
  diff -u <(printf '%s\n' "$expected_files") <(printf '%s\n' "$actual_files") || true
  exit 1
fi

git diff --check "${upstream_commit}..HEAD"

grep -Fq "const repository = 'lovitus/Bettbox';" lib/common/constant.dart
grep -Fq 'https://github.com/lovitus/Bettbox' lib/views/about.dart
if grep -Fq 'https://github.com/appshubcc/Bettbox' lib/views/about.dart; then
  echo 'the About view still points to the upstream release repository' >&2
  exit 1
fi

# Installed previews should move to the stable release even at the same package version,
# and AppUpdater must continue verifying sha256sums.txt from the builder repository.
grep -Fq 'https://github.com/$repository/releases/latest' lib/common/request.dart
grep -Fq 'compared == 0 && globalState.isPreRelease' lib/common/request.dart
grep -Fq "_checksumsName = 'sha256sums.txt'" lib/common/updater.dart

for entry in "${FEATURE_ANCHORS[@]}"; do
  target_file="${entry%%::*}"
  anchor="${entry#*::}"
  if ! grep -Fq "$anchor" "$target_file"; then
    echo "missing expected feature anchor in ${target_file}: ${anchor}" >&2
    exit 1
  fi
done

mapfile -t touched_go_files < <(git diff --name-only --diff-filter=ACMR "${upstream_commit}..HEAD" -- '*.go')
if (( ${#touched_go_files[@]} > 0 )); then
  unformatted="$(gofmt -l "${touched_go_files[@]}")"
  if [[ -n "$unformatted" ]]; then
    echo 'patched Go files are not gofmt-clean:' >&2
    printf '%s\n' "$unformatted" >&2
    exit 1
  fi
fi

"$py_cmd" - "$(git rev-parse --verify "${upstream_commit}^{commit}")" <<'PY'
import json
from pathlib import Path
import re
import sys

commit = sys.argv[1]

# Only these reviewed historical commits predate the v1.20.3 .fvmrc or Standard layout.
legacy_variants = {
    "5df714e0d5f133f3a4146dc2b1adfb2311f5f0d0": None,    # v1.19.7
    "88b9597ad88f597e61a2843ad6fe33d5bdee8950": "lite",  # v1.19.8
}
legacy_fvmrc_exempt = set(legacy_variants) | {
    "bd94edb933e0b87c968d91bc4cb2f2043999a061",          # v1.20.1
}
variant = legacy_variants.get(commit, "standard")

if commit not in legacy_fvmrc_exempt:
    fvmrc = Path(".fvmrc")
    if not fvmrc.is_file():
        raise SystemExit("upstream .fvmrc is missing")
    try:
        fvm_data = json.loads(fvmrc.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"invalid .fvmrc JSON: {exc}") from exc
    flutter_version = fvm_data.get("flutter") if isinstance(fvm_data, dict) else None
    if not isinstance(flutter_version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", flutter_version):
        raise SystemExit(f"unexpected Flutter version in .fvmrc: {flutter_version!r}")

workflow = Path(".github/workflows/build.yaml")
if not workflow.is_file():
    raise SystemExit("upstream build workflow is missing")

text = workflow.read_text(encoding="utf-8")
marker = "      matrix:\n        include:\n"
try:
    start = text.index(marker) + len(marker)
    end = text.index("\n    steps:", start)
except ValueError as exc:
    raise SystemExit("could not locate the upstream build matrix") from exc

entries = []
current = None
for line in text[start:end].splitlines():
    match = re.fullmatch(r"          - platform: (\S+)", line)
    if match:
        if current:
            entries.append(current)
        current = {"platform": match.group(1)}
        continue
    match = re.fullmatch(r"            (os|arch|compatible|lite|standard): (\S+)", line)
    if match and current is not None:
        key, value = match.groups()
        if key in current:
            raise SystemExit(f"duplicate matrix field: {line!r}")
        if key in {"compatible", "lite", "standard"}:
            if value not in {"true", "false"}:
                raise SystemExit(f"invalid boolean matrix field: {line!r}")
            value = value == "true"
        current[key] = value
        continue
    match = re.fullmatch(r"            sign: (.+)", line)
    if match and current is not None:
        if "sign" in current:
            raise SystemExit(f"duplicate matrix field: {line!r}")
        raw_sign = match.group(1).strip()
        if not re.fullmatch(r"true|false|\$\{\{[^{}\r\n]+\}\}", raw_sign):
            raise SystemExit(f"invalid sign matrix field: {line!r}")
        current["sign"] = raw_sign
        continue
    if line.strip() and not line.lstrip().startswith("#"):
        raise SystemExit(f"unreviewed upstream matrix syntax: {line!r}")
if current:
    entries.append(current)

expected = [
    {"platform": "android", "os": "ubuntu-24.04", "arch": "arm64"},
    {"platform": "android", "os": "ubuntu-24.04", "arch": "amd64"},
    {"platform": "android", "os": "ubuntu-24.04", "arch": "arm"},
    {"platform": "android", "os": "ubuntu-24.04", "arch": "universal"},
    {"platform": "windows", "os": "windows-2022", "arch": "amd64"},
    {"platform": "windows", "os": "windows-11-arm", "arch": "arm64"},
    {"platform": "windows", "os": "windows-2022", "arch": "amd64", "compatible": True},
    {"platform": "macos", "os": "macos-26", "arch": "arm64"},
    {"platform": "macos", "os": "macos-26", "arch": "amd64"},
    {"platform": "linux", "os": "ubuntu-22.04", "arch": "amd64"},
    {"platform": "linux", "os": "ubuntu-24.04-arm", "arch": "arm64"},
    {"platform": "linux", "os": "ubuntu-22.04", "arch": "amd64", "compatible": True},
]

for entry in entries:
    entry.pop("sign", None)  # Signing metadata does not change the artifact target.
plain = [entry for entry in entries if "lite" not in entry and "standard" not in entry]
marked = [entry for entry in entries if "lite" in entry or "standard" in entry]
expected_marked = [dict(entry, **{variant: True}) for entry in expected] if variant else []
if plain != expected or marked != expected_marked:
    raise SystemExit(
        "upstream build matrix changed; update and review this builder before publishing\n"
        f"expected_plain={expected!r}\nactual_plain={plain!r}\n"
        f"expected_marked={expected_marked!r}\nactual_marked={marked!r}"
    )

if variant == "standard":
    # Both plain Windows amd64 jobs (normal and compatible) produce a ZIP.
    portable_upload = """      - name: Upload Windows Portable Artifact
        if: matrix.platform == 'windows' && matrix.arch == 'amd64' && matrix.standard != true
        uses: actions/upload-artifact@v7
        with:
          name: Bettbox-${{ matrix.platform }}-${{ matrix.arch }}${{ matrix.compatible == true && '-compatible' || '' }}-portable
          path: ./dist/*.zip
          archive: false
          overwrite: true"""
    build_steps = text[end:].split("\n  upload:", 1)[0]
    steps = re.split(r"(?=^      - name: )", build_steps, flags=re.MULTILINE)
    if sum(step.rstrip() == portable_upload for step in steps) != 1:
        raise SystemExit("upstream Windows portable upload step changed")
    packager = Path("windows/packaging/exe/package_windows.dart").read_text(encoding="utf-8")
    for marker in (
        "  final makePortable =\n      (args['portable'] as bool?) ?? (arch == 'amd64' && !standard);",
        "  if (makePortable) {",
        "    final portableOutputBaseName =\n        'Bettbox-$appVersion-windows-$desc-portable.zip';",
    ):
        if f"\n{marker}\n" not in packager:
            raise SystemExit(f"upstream Windows portable packaging marker changed: {marker}")
PY
