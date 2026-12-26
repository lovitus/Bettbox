"""Unit tests for scripts/check_upstream_drift.py (zero network access)."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import URLError

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts/check_upstream_drift.py"
SPEC = importlib.util.spec_from_file_location("check_upstream_drift", SCRIPT)
DRIFT = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = DRIFT
SPEC.loader.exec_module(DRIFT)

APPLY_SCRIPT = REPO_ROOT / "scripts/apply-upstream-patches.py"
APPLY_SPEC = importlib.util.spec_from_file_location("apply_upstream_patches_for_drift", APPLY_SCRIPT)
APPLY = importlib.util.module_from_spec(APPLY_SPEC)
APPLY_SPEC.loader.exec_module(APPLY)


CLEAN_V1206_FILES: dict[str, str] = {
    "core/Clash.Meta/adapter/outboundgroup/urltest.go": (
        "package outboundgroup\n\n"
        "func (u *URLTest) fast(touch bool) C.Proxy {\n"
        "\telm, _, _ := u.fastSingle.Do(func() (C.Proxy, error) {\n"
        "\t\tproxies := u.GetProxies(touch)\n"
        + APPLY.SMART_HOOK
        + "\t\tfast := proxies[0]\n"
        "\t\tminDelay := fast.LastDelayForTestUrl(u.testUrl)\n"
        "\t\t_ = minDelay\n"
        "\t\treturn fast, nil\n"
        "\t})\n"
        "\treturn elm\n"
        "}\n"
    ),
    "core/Clash.Meta/adapter/outboundgroup/fallback.go": (
        "package outboundgroup\n\n"
        "func (f *Fallback) findAliveProxy(touch bool) C.Proxy {\n"
        "\tproxies := f.GetProxies(touch)\n"
        "\tfor _, proxy := range proxies {\n"
        "\t\tif len(f.selected) == 0 && proxy.AliveForTestUrl(f.testUrl) {\n"
        "\t\t\treturn proxy\n"
        "\t\t}\n"
        "\t}\n"
        + APPLY.DUPLICATE_FIRST_ALIVE
        + "\treturn proxies[0]\n"
        "}\n"
    ),
    "core/Clash.Meta/adapter/outboundgroup/parser.go": (
        "package outboundgroup\n\n"
        "type GroupCommonOption struct {\n"
        "\tName string `group:\"name\"`\n"
        "}\n"
    ),
    "core/Clash.Meta/adapter/outboundgroup/groupbase.go": (
        "package outboundgroup\n\n"
        "type GroupBase struct{}\n"
    ),
    "core/Clash.Meta/hub/route/groups.go": (
        "package route\n\n"
        "func getGroupDelay(w http.ResponseWriter, r *http.Request) {\n"
        "\tquery := r.URL.Query()\n"
        '\tif query.Get("keep-fixed") != "true" {\n'
        "\t\tif selectAble, ok := proxy.Adapter().(outboundgroup.SelectAble); ok {\n"
        + APPLY.FORCE_SET
        + "\t\t}\n"
        "\t}\n"
        "}\n"
    ),
    "core/Clash.Meta/common/convert/converter.go": (
        "package convert\n\n"
        "func ConvertsV2Ray(buf []byte) ([]map[string]any, error) {\n"
        "\tswitch scheme {\n"
        '\tcase "socks", "socks5", "socks5h", "http", "https":\n'
        "\t\tif proxy, ok := parseSocksOrHTTPShareLine(scheme, line, names); ok {\n"
        "\t\t\tproxies = append(proxies, proxy)\n"
        "\t\t}\n"
        "\t}\n"
        "\treturn nil, nil\n"
        "}\n"
    ),
    "core/Clash.Meta/common/convert/patch_compat.go": (
        "package convert\n\n"
        "func splitShareLinkAuthority(line string) (string, string, string, bool) {\n"
        "\treturn \"\", \"\", line, false\n"
        "}\n\n"
        "func decodeShareCredentials(userinfo string) (string, string, bool) {\n"
        "\treturn userinfo, \"\", false\n"
        "}\n\n"
        "func isNumericPort(port string) bool { return port != \"\" }\n"
    ),
    "core/profile/nodes.go": (
        "package profile\n\n"
        "func dialerReach(dialer string, groups map[string]map[string]any, dialers map[string]string) map[string]bool {\n"
        "\treached := map[string]bool{dialer: true}\n"
        "\treturn reached\n"
        "}\n"
    ),
    "core/profile/nodes_import.go": (
        "package profile\n\n"
        "var shareLinkStart = regexp.MustCompile(`(?i)(?:socks5h?|socks)://`)\n\n"
        "func isSubscriptionURL(scheme, link string) bool { return false }\n\n"
        "func supportedShareScheme(scheme string) bool { return scheme == \"socks5\" }\n"
    ),
    "lib/views/profiles/edit_node.dart": (
        "class _BindingEditor extends StatelessWidget {\n"
        "  Widget build(BuildContext context) {\n"
        "    return Column(children: [for (final name in groups) Text(name)]);\n"
        "  }\n"
        "}\n\n"
        "class EditNodeViewState {\n"
        "  List<Widget> _buildProfile(Profile profile, List<Group> groups) {\n"
        "    return [\n"
        "      groups.isEmpty ? Text(appLocalizations.injectNodeEmpty) : const SizedBox(),\n"
        "    ];\n"
        "  }\n"
        "}\n"
    ),
    "lib/views/profiles/nodes.dart": (
        "class AddNodeView extends StatelessWidget {\n"
        "  List<String> get _overlayTemplates => ['tailscale', 'zerotier', 'easytier'];\n"
        "}\n\n"
        "class NodeItem extends ConsumerWidget {\n"
        "  Widget build(BuildContext context) {\n"
        "    final binding = node.bindingOf(profileId, managed: managed, scripted: scripted);\n"
        "    return Text(binding.toString());\n"
        "  }\n"
        "}\n"
    ),
    "core/Clash.Meta/adapter/outbound/easytier.go": (
        "package outbound\n\n"
        "type EasyTierOption struct {\n"
        "\tNetworkName string `proxy:\"network-name,omitempty\"`\n"
        "}\n\n"
        "func (e *EasyTier) peerNodes(ctx context.Context) ([]node, error) {\n"
        "\troutes, err := instance.ListRoute(ctx)\n"
        "\t_ = routes\n"
        "\treturn nil, err\n"
        "}\n\n"
        "func (e *EasyTier) DialContext(ctx context.Context, metadata *C.Metadata) (C.Conn, error) {\n"
        "\trelease, err := e.acquireUse(ctx)\n"
        "\tif err != nil {\n"
        "\t\treturn nil, err\n"
        "\t}\n"
        "\t_ = release\n"
        "\treturn nil, nil\n"
        "}\n\n"
        "func (e *EasyTier) ListenPacketContext(ctx context.Context, metadata *C.Metadata) (C.PacketConn, error) {\n"
        "\trelease, err := e.acquireUse(ctx)\n"
        "\tif err != nil {\n"
        "\t\treturn nil, err\n"
        "\t}\n"
        "\t_ = release\n"
        "\treturn nil, nil\n"
        "}\n"
    ),
    "core/Clash.Meta/adapter/outbound/easytier_stub.go": (
        "package outbound\n\n"
        "type EasyTierOption struct {\n"
        "\tNetworkName string `proxy:\"network-name,omitempty\"`\n"
        "}\n"
    ),
    "core/Clash.Meta/adapter/outbound/patch_overlay_easytier.go": (
        "package outbound\n\n"
        "func (e *EasyTier) overlayActivate(ctx context.Context) error {\n"
        "\treturn e.ensureStarted(ctx)\n"
        "}\n\n"
        "func (e *EasyTier) overlayStatus(ctx context.Context, activated bool) OverlayStatus {\n"
        "\tresult := OverlayStatus{State: OverlayIdle}\n"
        "\tresult.State = OverlayConnected\n"
        "\troutes, _ := instance.ListRoute(ctx)\n"
        "\t_ = routes\n"
        "\treturn result\n"
        "}\n"
    ),
    "core/Clash.Meta/component/easytier/toml.go": (
        "package easytier\n\n"
        "type Config struct {\n"
        "\tNetworkName string\n"
        "}\n"
    ),
    "core/Clash.Meta/component/easytier/platform.go": (
        "package easytier\n\n"
        "func Services(d C.Dialer) platform.Services { return platform.Services{} }\n\n"
        "type SocketFactory struct{ Dialer C.Dialer }\n\n"
        "func (s SocketFactory) ConnectTCP(ctx context.Context, options platform.TCPConnectOptions) (net.Conn, error) {\n"
        "\treturn nil, nil\n"
        "}\n"
    ),
}

CLEAN_MIHOMO_FILES: dict[str, str] = {
    "adapter/outboundgroup/urltest.go": (
        "package outboundgroup\n\n"
        "func (u *URLTest) fast(touch bool) C.Proxy {\n"
        "\telm, _, _ := u.fastSingle.Do(func() (C.Proxy, error) {\n"
        "\t\tproxies := u.GetProxies(touch)\n"
        "\t\tfast := proxies[0]\n"
        "\t\tminDelay := fast.LastDelayForTestUrl(u.testUrl)\n"
        "\t\t_ = minDelay\n"
        "\t\treturn fast, nil\n"
        "\t})\n"
        "\treturn elm\n"
        "}\n"
    ),
    "adapter/outboundgroup/fallback.go": (
        "package outboundgroup\n\n"
        "func (f *Fallback) findAliveProxy(touch bool) C.Proxy {\n"
        "\tproxies := f.GetProxies(touch)\n"
        "\tfor _, proxy := range proxies {\n"
        "\t\tif len(f.selected) == 0 && proxy.AliveForTestUrl(f.testUrl) {\n"
        "\t\t\treturn proxy\n"
        "\t\t}\n"
        "\t}\n"
        "\treturn proxies[0]\n"
        "}\n"
    ),
    "adapter/outboundgroup/parser.go": "package outboundgroup\n",
    "adapter/outboundgroup/groupbase.go": "package outboundgroup\n",
    "hub/route/groups.go": (
        "package route\n\n"
        "func getGroupDelay(w http.ResponseWriter, r *http.Request) {\n"
        "\tif selectAble, ok := proxy.Adapter().(outboundgroup.SelectAble); ok {\n"
        '\t\tselectAble.ForceSet("")\n'
        '\t\tcachefile.Cache().SetSelected(proxy.Name(), "")\n'
        "\t}\n"
        "}\n"
    ),
    "common/convert/converter.go": (
        "package convert\n\n"
        "func ConvertsV2Ray(buf []byte) ([]map[string]any, error) {\n"
        "\tswitch scheme {\n"
        '\tcase "socks", "socks5", "socks5h", "http", "https":\n'
        "\t\treturn nil, nil\n"
        "\t}\n"
        "\treturn nil, nil\n"
        "}\n"
    ),
}


def write_tree(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
    return root


def status_map(report: DRIFT.DriftReport) -> dict[str, DRIFT.PatchCheckResult]:
    return {p.patch_id: p for p in report.patches}


class CleanTreeAndReleaseGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.tree = write_tree(self.tmp / "bettbox", CLEAN_V1206_FILES)

    def test_clean_v1206_tree_has_zero_false_positives_and_no_network(self):
        with patch.object(DRIFT, "urlopen", side_effect=AssertionError("network must not be called")):
            md_path = self.tmp / "gate.md"
            json_path = self.tmp / "gate.json"
            rc = DRIFT.main([
                "--mode", "release-gate",
                "--pristine-dir", str(self.tree),
                "--bettbox-ref", "v1.20.6",
                "--output-md", str(md_path),
                "--json-output", str(json_path),
            ])
        self.assertEqual(rc, 0)
        data = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertFalse(data["actionable"])
        self.assertEqual([p["status"] for p in data["patches"]], [DRIFT.STATUS_OK] * 9)
        md = md_path.read_text(encoding="utf-8")
        self.assertIn("CLEAN", md)
        self.assertIn("| `0007` | `easytier-relay-control` | `OK` |", md)
        self.assertIn("| `0008` | `manual-input-protocol-catalog` | `OK` |", md)
        self.assertIn("| `0009` | `easytier-stealth-transports` | `OK` |", md)


class SyntheticOverlapTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def _run_with_mutation(self, rel: str, content: str, extra: dict[str, str] | None = None) -> DRIFT.DriftReport:
        files = dict(CLEAN_V1206_FILES)
        files[rel] = content
        if extra:
            files.update(extra)
        tree = write_tree(self.tmp / f"case_{abs(hash((rel, content))) % 100000}", files)
        return DRIFT.run_release_gate(tree, ref_label="v1.20.7")

    def test_0001_persistent_pin_overlap(self):
        for rel, snippet in [
            ("core/Clash.Meta/adapter/outboundgroup/urltest.go", "persistentPinAutoUnfixThreshold int"),
            ("core/Clash.Meta/adapter/outboundgroup/fallback.go", "persistent-pin"),
            ("core/Clash.Meta/hub/route/groups.go", "outboundgroup.PersistentPinAware"),
        ]:
            with self.subTest(rel=rel):
                report = self._run_with_mutation(rel, CLEAN_V1206_FILES[rel] + f"\n// {snippet}\n")
                by_id = status_map(report)
                self.assertEqual(by_id["0001"].status, DRIFT.STATUS_OVERLAP_ADOPTED)
                self.assertEqual(by_id["0001"].recommendation, "Drop patch (adopted upstream)")
                self.assertTrue(report.actionable)

    def test_0001_anchor_drift_detected(self):
        broken_smart = CLEAN_V1206_FILES["core/Clash.Meta/adapter/outboundgroup/urltest.go"].replace(
            "u.fastNode = pick", "u.fastNode = pick // changed"
        )
        report = self._run_with_mutation("core/Clash.Meta/adapter/outboundgroup/urltest.go", broken_smart)
        self.assertEqual(status_map(report)["0001"].status, DRIFT.STATUS_APPLY_CONFLICT)
        self.assertTrue(report.actionable)

    def test_0002_socks_share_links_overlap_and_anchor_drift(self):
        cases = [
            ("core/Clash.Meta/common/convert/converter.go", CLEAN_V1206_FILES["core/Clash.Meta/common/convert/converter.go"] + '\ncase "tg": // tg://socks\n'),
            ("core/Clash.Meta/common/convert/converter.go", CLEAN_V1206_FILES["core/Clash.Meta/common/convert/converter.go"].replace('"socks5h"', '"socks5h", "socks5s", "socks5+tls"')),
            ("core/profile/nodes_import.go", CLEAN_V1206_FILES["core/profile/nodes_import.go"] + "\nfunc stripURIInputComments(s string) string { return s }\n"),
        ]
        for rel, content in cases:
            with self.subTest(rel=rel):
                report = self._run_with_mutation(rel, content)
                self.assertEqual(status_map(report)["0002"].status, DRIFT.STATUS_OVERLAP_ADOPTED)
                self.assertTrue(report.actionable)

        drifted_import = CLEAN_V1206_FILES["core/profile/nodes_import.go"].replace("isSubscriptionURL", "isSubLink")
        report = self._run_with_mutation("core/profile/nodes_import.go", drifted_import)
        self.assertEqual(status_map(report)["0002"].status, DRIFT.STATUS_APPLY_CONFLICT)

    def test_0003_protocol_templates_overlap(self):
        cases = [
            ("lib/views/profiles/node_reference_view.dart", "class NodeConfigReferenceView {}\n"),
            ("lib/views/profiles/nodes.dart", CLEAN_V1206_FILES["lib/views/profiles/nodes.dart"].replace("'easytier'", "'easytier', 'socks5'")),
            ("lib/views/profiles/edit_node.dart", CLEAN_V1206_FILES["lib/views/profiles/edit_node.dart"] + "\n// NodeProtocolSpec\n"),
        ]
        for rel, content in cases:
            with self.subTest(rel=rel):
                report = self._run_with_mutation(rel, content)
                self.assertEqual(status_map(report)["0003"].status, DRIFT.STATUS_OVERLAP_ADOPTED)

    def test_0004_core_injection_guards_overlap(self):
        cases = [
            ("core/profile/nodes.go", CLEAN_V1206_FILES["core/profile/nodes.go"] + "\nfunc dialerReachWithProviders() {}\n"),
            ("core/profile/nodes.go", "package profile\nfunc combineGroupFilter() {}\n"),
            (
                "core/profile/nodes.go",
                "package profile\nfunc dialerReach(dialer string, raw ProxyProvider) map[string]bool { return nil }\n",
            ),
        ]
        for rel, content in cases:
            with self.subTest(rel=rel):
                report = self._run_with_mutation(rel, content)
                self.assertEqual(status_map(report)["0004"].status, DRIFT.STATUS_OVERLAP_ADOPTED)

    def test_0005_underlay_and_local_fronts_overlap_and_anchor_drift(self):
        overlap_cases = [
            ("lib/views/profiles/edit_node.dart", CLEAN_V1206_FILES["lib/views/profiles/edit_node.dart"] + "\n// 仅入网\n"),
            (
                "lib/views/profiles/edit_node.dart",
                CLEAN_V1206_FILES["lib/views/profiles/edit_node.dart"].replace(
                    "return Column(",
                    "final x = binding.copyWith(all: false, groups: const []); return Column(",
                ),
            ),
            ("lib/views/profiles/nodes.dart", CLEAN_V1206_FILES["lib/views/profiles/nodes.dart"] + "\n// localFrontCandidatesOf\n"),
        ]
        for rel, content in overlap_cases:
            with self.subTest(overlap=rel):
                report = self._run_with_mutation(rel, content)
                self.assertEqual(status_map(report)["0005"].status, DRIFT.STATUS_OVERLAP_ADOPTED)

        # Removing NodeItem / bindingOf triggers APPLY_CONFLICT anchor drift.
        drifted_nodes = CLEAN_V1206_FILES["lib/views/profiles/nodes.dart"].replace("class NodeItem", "class RenamedTile")
        report = self._run_with_mutation("lib/views/profiles/nodes.dart", drifted_nodes)
        self.assertEqual(status_map(report)["0005"].status, DRIFT.STATUS_APPLY_CONFLICT)

    def test_0006_easytier_readiness_and_status_overlap_and_anchor_drift(self):
        cases = [
            ("core/Clash.Meta/adapter/outbound/easytier.go", CLEAN_V1206_FILES["core/Clash.Meta/adapter/outbound/easytier.go"] + "\nfunc (e *EasyTier) waitRouteReady() {}\n"),
            (
                "core/Clash.Meta/adapter/outbound/easytier.go",
                CLEAN_V1206_FILES["core/Clash.Meta/adapter/outbound/easytier.go"].replace(
                    "return nil, nil\n}\n\nfunc (e *EasyTier) ListenPacketContext",
                    "_, _ = instance.ListRoute(ctx)\n\treturn nil, nil\n}\n\nfunc (e *EasyTier) ListenPacketContext",
                ),
            ),
            (
                "core/Clash.Meta/adapter/outbound/patch_overlay_easytier.go",
                CLEAN_V1206_FILES["core/Clash.Meta/adapter/outbound/patch_overlay_easytier.go"].replace(
                    "\treturn result",
                    "\tif len(result.Peers) == 0 { result.State = OverlayStarting }\n\treturn result",
                ),
            ),
        ]
        for rel, content in cases:
            with self.subTest(rel=rel):
                report = self._run_with_mutation(rel, content)
                self.assertEqual(status_map(report)["0006"].status, DRIFT.STATUS_OVERLAP_ADOPTED)

        drifted_et = CLEAN_V1206_FILES["core/Clash.Meta/adapter/outbound/easytier.go"].replace(
            "e.acquireUse(ctx)", "e.ensureStarted(ctx)"
        )
        report = self._run_with_mutation("core/Clash.Meta/adapter/outbound/easytier.go", drifted_et)
        self.assertEqual(status_map(report)["0006"].status, DRIFT.STATUS_APPLY_CONFLICT)

    def test_0007_easytier_relay_control_overlap(self):
        cases = [
            ("core/Clash.Meta/component/easytier/toml.go", CLEAN_V1206_FILES["core/Clash.Meta/component/easytier/toml.go"] + '\n// disable_relay_data\n'),
            ("core/Clash.Meta/adapter/outbound/easytier.go", CLEAN_V1206_FILES["core/Clash.Meta/adapter/outbound/easytier.go"] + '\n// disable-relay-kcp\n'),
            ("core/Clash.Meta/adapter/outbound/easytier_stub.go", CLEAN_V1206_FILES["core/Clash.Meta/adapter/outbound/easytier_stub.go"] + '\n// relay-network-whitelist\n'),
        ]
        for rel, content in cases:
            with self.subTest(rel=rel):
                report = self._run_with_mutation(rel, content)
                self.assertEqual(status_map(report)["0007"].status, DRIFT.STATUS_OVERLAP_ADOPTED)

    def test_0008_manual_input_protocol_catalog_overlap(self):
        cases = [
            ("lib/views/profiles/node_templates_catalog_mainstream.dart", "final vlessProtocolSpec = null;\n"),
            ("lib/views/profiles/node_templates_catalog_extra.dart", "final wireguardProtocolSpec = null;\n"),
            ("lib/views/profiles/nodes.dart", CLEAN_V1206_FILES["lib/views/profiles/nodes.dart"] + "\n// allNodeProtocolSpecs\n"),
        ]
        for rel, content in cases:
            with self.subTest(rel=rel):
                report = self._run_with_mutation(rel, content)
                self.assertEqual(status_map(report)["0008"].status, DRIFT.STATUS_OVERLAP_ADOPTED)
                self.assertTrue(report.actionable)

    def test_0009_easytier_stealth_transports_overlap_and_anchor_drift(self):
        cases = [
            ("core/Clash.Meta/component/easytier/stealth.go", "package easytier\n"),
            ("core/Clash.Meta/component/easytier/toml.go", CLEAN_V1206_FILES["core/Clash.Meta/component/easytier/toml.go"] + "\n// transport-priority\n"),
            ("core/Clash.Meta/adapter/outbound/easytier.go", CLEAN_V1206_FILES["core/Clash.Meta/adapter/outbound/easytier.go"] + "\n// quic-hy2\n"),
        ]
        for rel, content in cases:
            with self.subTest(rel=rel):
                report = self._run_with_mutation(rel, content)
                self.assertEqual(status_map(report)["0009"].status, DRIFT.STATUS_OVERLAP_ADOPTED)
                self.assertTrue(report.actionable)

        drifted_plat = CLEAN_V1206_FILES["core/Clash.Meta/component/easytier/platform.go"].replace(
            "ConnectTCP(", "DialStream("
        )
        report = self._run_with_mutation("core/Clash.Meta/component/easytier/platform.go", drifted_plat)
        self.assertEqual(status_map(report)["0009"].status, DRIFT.STATUS_APPLY_CONFLICT)

    def test_release_gate_cli_exits_nonzero_on_adoption(self):
        tree = write_tree(
            self.tmp / "adopted",
            {
                **CLEAN_V1206_FILES,
                "core/Clash.Meta/component/easytier/toml.go": CLEAN_V1206_FILES["core/Clash.Meta/component/easytier/toml.go"]
                + "\n// relay_network_whitelist\n",
            },
        )
        rc = DRIFT.main(["--mode", "release-gate", "--pristine-dir", str(tree)])
        self.assertEqual(rc, 1)


class MihomoUpstreamTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bettbox = write_tree(self.tmp / "bettbox", CLEAN_V1206_FILES)

    def test_clean_mihomo_reports_no_notices_or_adoptions(self):
        mihomo = write_tree(self.tmp / "mihomo_clean", CLEAN_MIHOMO_FILES)
        report = DRIFT.run_full_check(
            self.bettbox, mihomo, allow_network=False, skip_dry_run=True
        )
        self.assertFalse(report.actionable)
        self.assertEqual(report.mihomo.adopted_patches, [])
        self.assertEqual(report.mihomo.notices, [])
        self.assertEqual([p.status for p in report.patches], [DRIFT.STATUS_OK] * 9)

    def test_mihomo_pr_2627_merged_via_api_marks_0001_adopted(self):
        mihomo = write_tree(self.tmp / "mihomo_pr", CLEAN_MIHOMO_FILES)
        merged_pr = {"state": "closed", "merged": True, "merged_at": "2027-01-05T00:00:00Z", "url": DRIFT.MIHOMO_PR_2627_URL}
        with patch.object(DRIFT, "fetch_mihomo_pr_2627_state", return_value=merged_pr):
            report = DRIFT.run_full_check(
                self.bettbox, mihomo, allow_network=True, skip_dry_run=True
            )
        self.assertTrue(report.actionable)
        self.assertTrue(report.actionable_mihomo)
        self.assertIn("0001", report.mihomo.adopted_patches)
        self.assertEqual(status_map(report)["0001"].status, DRIFT.STATUS_OVERLAP_ADOPTED)

    def test_mihomo_socks_adoption_marks_0002_adopted(self):
        files = dict(CLEAN_MIHOMO_FILES)
        files["common/convert/converter.go"] = files["common/convert/converter.go"].replace(
            '"socks5h"', '"socks5h", "socks5+tls"'
        )
        mihomo = write_tree(self.tmp / "mihomo_socks", files)
        report = DRIFT.run_full_check(
            self.bettbox, mihomo, allow_network=False, skip_dry_run=True
        )
        self.assertTrue(report.actionable_mihomo)
        self.assertIn("0002", report.mihomo.adopted_patches)
        self.assertEqual(status_map(report)["0002"].status, DRIFT.STATUS_OVERLAP_ADOPTED)

    def test_mihomo_refactor_without_adoption_emits_non_blocking_notice(self):
        files = dict(CLEAN_MIHOMO_FILES)
        files["adapter/outboundgroup/urltest.go"] = (
            "package outboundgroup\n\nfunc (u *URLTest) fast(touch bool) C.Proxy {\n\treturn u.pickRefactored()\n}\n"
        )
        mihomo = write_tree(self.tmp / "mihomo_notice", files)
        report = DRIFT.run_full_check(
            self.bettbox, mihomo, allow_network=False, skip_dry_run=True
        )
        self.assertFalse(report.actionable)
        self.assertEqual(status_map(report)["0001"].status, DRIFT.STATUS_MIHOMO_NOTICE)
        self.assertEqual(status_map(report)["0001"].recommendation, "Review mihomo diff")
        md = DRIFT.render_markdown_report(report)
        self.assertIn("MIHOMO_UPSTREAM_NOTICE", md)
        self.assertIn("[NOTICE]", md)

    def test_mihomo_api_network_failure_degrades_gracefully(self):
        with patch.object(DRIFT, "urlopen", side_effect=URLError("offline")):
            state = DRIFT.fetch_mihomo_pr_2627_state()
        self.assertIn("error", state)
        self.assertFalse(state.get("merged", False))


class SyntheticDryRunConflictTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def _git(self, cwd: Path, *args: str) -> str:
        env = {**os.environ, **DRIFT.GIT_ENV}
        return subprocess.check_output(["git", *args], cwd=cwd, env=env, text=True, encoding="utf-8")

    def test_dry_run_detects_git_am_conflict_and_fails_with_flag(self):
        # Build a synthetic git repo and 8 minimal format-patch files where 0002 conflicts.
        base = write_tree(self.tmp / "base", CLEAN_V1206_FILES)
        self._git(base, "init", "-q")
        self._git(base, "config", "core.autocrlf", "false")
        self._git(base, "add", "-A")
        self._git(base, "commit", "-q", "-m", "upstream base")

        patches_dir = self.tmp / "patches"
        patches_dir.mkdir()
        for idx, (pid, slug, _) in enumerate(DRIFT.PATCH_SPECS, start=1):
            if pid == "0002":
                target = base / "core/profile/nodes.go"
                target.write_text(
                    CLEAN_V1206_FILES["core/profile/nodes.go"].replace("return reached", "return reached // patched"),
                    encoding="utf-8",
                    newline="\n",
                )
            else:
                (base / f"synthetic_{pid}.txt").write_text(f"patch {pid} {slug}\n", encoding="utf-8", newline="\n")
            self._git(base, "add", "-A")
            self._git(base, "commit", "-q", "-m", f"feat: synthetic {pid} {slug}")
            patch_bytes = subprocess.check_output(
                ["git", "format-patch", "-1", "--stdout", "HEAD"],
                cwd=base,
                env={**os.environ, **DRIFT.GIT_ENV},
            )
            (patches_dir / f"{pid}-feat-{slug}.patch").write_bytes(patch_bytes)

        # Now create a drifted target repo where core/profile/nodes.go conflicts with 0002.
        drifted_files = dict(CLEAN_V1206_FILES)
        drifted_files["core/profile/nodes.go"] = "package profile\nfunc dialerReach(d string) { /* rewritten upstream */ }\n"
        drifted = write_tree(self.tmp / "drifted", drifted_files)
        self._git(drifted, "init", "-q")
        self._git(drifted, "config", "core.autocrlf", "false")
        self._git(drifted, "add", "-A")
        self._git(drifted, "commit", "-q", "-m", "drifted upstream")

        md_out = self.tmp / "report.md"
        rc = DRIFT.main([
            "--mode", "full",
            "--bettbox-dir", str(drifted),
            "--patches-dir", str(patches_dir),
            "--output-md", str(md_out),
            "--no-network",
            "--fail-on-drift",
        ])
        self.assertEqual(rc, 1)
        md = md_out.read_text(encoding="utf-8")
        self.assertIn("ACTION REQUIRED", md)
        self.assertIn("| `0002` | `socks-share-links` | `APPLY_CONFLICT` |", md)
        self.assertIn("Rebase patch", md)


if __name__ == "__main__":
    unittest.main()
