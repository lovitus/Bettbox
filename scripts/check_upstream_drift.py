#!/usr/bin/env python3
"""Detect upstream semantic overlap, patch drift, and mihomo changes for lovitus/Bettbox.

Two operating modes:

* ``release-gate``: 100% local, zero-network, deterministic fail-closed check run inside
  ``sync-build-release.yml`` on the pristine upstream tag checkout right BEFORE
  ``scripts/apply-upstream-patches.py``. Fails non-zero if upstream appears to have
  natively adopted any of patches 0001-0009 or broken reviewed adaptation anchors.
* ``full``: Weekly / on-demand drift audit against ``appshubcc/Bettbox@main`` and
  ``MetaCubeX/mihomo@Meta``. Runs semantic overlap detection, a dry-run patch apply +
  ``patch-app-links.sh`` + ``verify-source.sh`` gate in an isolated temporary copy,
  and read-only ``mihomo`` inspection (plus optional PR #2627 GitHub API check).
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import difflib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any
from urllib.error import URLError
from urllib.request import Request, urlopen

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
PATCHES_DIR = REPO_ROOT / "patches"

STATUS_OK = "OK"
STATUS_OVERLAP_ADOPTED = "OVERLAP_ADOPTED"
STATUS_APPLY_CONFLICT = "APPLY_CONFLICT"
STATUS_MIHOMO_NOTICE = "MIHOMO_UPSTREAM_NOTICE"

RECOMMENDATIONS = {
    STATUS_OK: "Keep",
    STATUS_OVERLAP_ADOPTED: "Drop patch (adopted upstream)",
    STATUS_APPLY_CONFLICT: "Rebase patch",
    STATUS_MIHOMO_NOTICE: "Review mihomo diff",
}

PATCH_SPECS: tuple[tuple[str, str, str], ...] = (
    ("0001", "persistent-pin", "0001-feat-core-persistent-pin.patch"),
    ("0002", "socks-share-links", "0002-feat-nodes-socks-share-links.patch"),
    ("0003", "protocol-templates", "0003-feat-nodes-protocol-templates.patch"),
    ("0004", "core-injection-guards", "0004-feat-core-node-injection-guards.patch"),
    ("0005", "underlay-and-local-fronts", "0005-feat-nodes-underlay-and-local-fronts.patch"),
    ("0006", "easytier-readiness-and-status", "0006-feat-easytier-readiness-and-status.patch"),
    ("0007", "easytier-relay-control", "0007-feat-easytier-relay-control.patch"),
    ("0008", "manual-input-protocol-catalog", "0008-feat-nodes-manual-input-protocol-catalog.patch"),
    ("0009", "easytier-stealth-transports", "0009-feat-easytier-stealth-transports.patch"),
)

MIHOMO_PR_2627_API = "https://api.github.com/repos/MetaCubeX/mihomo/pulls/2627"
MIHOMO_PR_2627_URL = "https://github.com/MetaCubeX/mihomo/pull/2627"

GIT_ENV = {
    "GIT_AUTHOR_NAME": "bettbox-drift-check",
    "GIT_AUTHOR_EMAIL": "actions@users.noreply.github.com",
    "GIT_COMMITTER_NAME": "bettbox-drift-check",
    "GIT_COMMITTER_EMAIL": "actions@users.noreply.github.com",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_TERMINAL_PROMPT": "0",
}


def _load_apply_module():
    script = SCRIPTS_DIR / "apply-upstream-patches.py"
    spec = importlib.util.spec_from_file_location("apply_upstream_patches", script)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load {script}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


APPLY_MODULE = _load_apply_module()


@dataclass
class PatchCheckResult:
    patch_id: str
    slug: str
    patch_file: str
    status: str = STATUS_OK
    recommendation: str = RECOMMENDATIONS[STATUS_OK]
    touched_files: list[str] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)
    overlap_detected: bool = False
    apply_conflict: bool = False

    def add_file(self, rel_path: str) -> None:
        if rel_path and rel_path not in self.touched_files:
            self.touched_files.append(rel_path)

    def mark_overlap(self, message: str, rel_path: str = "") -> None:
        self.overlap_detected = True
        self.status = STATUS_OVERLAP_ADOPTED
        self.recommendation = RECOMMENDATIONS[STATUS_OVERLAP_ADOPTED]
        self.findings.append(message)
        if rel_path:
            self.add_file(rel_path)

    def mark_conflict(self, message: str, rel_path: str = "") -> None:
        self.apply_conflict = True
        if not self.overlap_detected:
            self.status = STATUS_APPLY_CONFLICT
            self.recommendation = RECOMMENDATIONS[STATUS_APPLY_CONFLICT]
        self.findings.append(message)
        if rel_path:
            self.add_file(rel_path)

    def mark_mihomo_notice(self, message: str, rel_path: str = "") -> None:
        if self.status == STATUS_OK:
            self.status = STATUS_MIHOMO_NOTICE
            self.recommendation = RECOMMENDATIONS[STATUS_MIHOMO_NOTICE]
        self.findings.append(message)
        if rel_path:
            self.add_file(rel_path)

    def to_dict(self) -> dict[str, Any]:
        return {
            "patch_id": self.patch_id,
            "slug": self.slug,
            "patch_file": self.patch_file,
            "status": self.status,
            "recommendation": self.recommendation,
            "touched_files": list(self.touched_files),
            "findings": list(self.findings),
            "overlap_detected": self.overlap_detected,
            "apply_conflict": self.apply_conflict,
        }


@dataclass
class MihomoCheckResult:
    checked: bool = False
    commit: str = ""
    pr_2627: dict[str, Any] | None = None
    adopted_patches: list[str] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    diff_stats: dict[str, int] = field(default_factory=dict)
    findings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "checked": self.checked,
            "commit": self.commit,
            "pr_2627": self.pr_2627,
            "adopted_patches": list(self.adopted_patches),
            "notices": list(self.notices),
            "diff_stats": dict(self.diff_stats),
            "findings": list(self.findings),
        }


@dataclass
class BuilderGateResult:
    ran: bool = False
    patch_links_ok: bool | None = None
    verify_source_ok: bool | None = None
    details: list[str] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return self.patch_links_ok is False or self.verify_source_ok is False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ran": self.ran,
            "patch_links_ok": self.patch_links_ok,
            "verify_source_ok": self.verify_source_ok,
            "details": list(self.details),
        }


@dataclass
class DriftReport:
    mode: str
    bettbox_dir: str
    bettbox_commit: str
    bettbox_ref: str
    patches: list[PatchCheckResult]
    mihomo: MihomoCheckResult = field(default_factory=MihomoCheckResult)
    builder_gate: BuilderGateResult = field(default_factory=BuilderGateResult)

    @property
    def actionable_bettbox(self) -> bool:
        return any(p.overlap_detected or p.apply_conflict for p in self.patches) or self.builder_gate.failed

    @property
    def actionable_mihomo(self) -> bool:
        return bool(self.mihomo.adopted_patches)

    @property
    def actionable(self) -> bool:
        return self.actionable_bettbox or self.actionable_mihomo

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "bettbox_dir": self.bettbox_dir,
            "bettbox_commit": self.bettbox_commit,
            "bettbox_ref": self.bettbox_ref,
            "actionable": self.actionable,
            "actionable_bettbox": self.actionable_bettbox,
            "actionable_mihomo": self.actionable_mihomo,
            "patches": [p.to_dict() for p in self.patches],
            "mihomo": self.mihomo.to_dict(),
            "builder_gate": self.builder_gate.to_dict(),
        }


def read_text_lf(path: Path) -> str | None:
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")


def git_rev_parse(repo_dir: Path, ref: str = "HEAD") -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", ref],
            cwd=repo_dir,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
        )
        return out.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown"


def _extract_braced_block(text: str, open_brace_idx: int) -> str | None:
    """Return substring starting at ``open_brace_idx`` through its matching ``}``."""
    if open_brace_idx < 0 or open_brace_idx >= len(text) or text[open_brace_idx] != "{":
        return None
    depth = 0
    i = open_brace_idx
    n = len(text)
    in_str: str | None = None
    while i < n:
        ch = text[i]
        if in_str is not None:
            if in_str == "`":
                if ch == "`":
                    in_str = None
            else:
                if ch == "\\" and i + 1 < n:
                    i += 2
                    continue
                if ch == in_str:
                    in_str = None
            i += 1
            continue
        if ch == "/" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "/":
                nl = text.find("\n", i + 2)
                if nl == -1:
                    break
                i = nl + 1
                continue
            if nxt == "*":
                end = text.find("*/", i + 2)
                if end == -1:
                    break
                i = end + 2
                continue
        if ch in ('"', "'", "`"):
            in_str = ch
            i += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[open_brace_idx : i + 1]
        i += 1
    return None


def extract_go_func(text: str, func_pattern: str) -> str | None:
    """Extract a Go function header + body matching ``func_pattern``."""
    match = re.search(func_pattern, text)
    if not match:
        return None
    brace = text.find("{", match.end())
    body = _extract_braced_block(text, brace)
    if body is None:
        return None
    return text[match.start() : brace] + body


def extract_dart_class(text: str, class_name: str) -> str | None:
    """Extract a Dart class declaration + body by exact class name."""
    match = re.search(rf"\bclass\s+{re.escape(class_name)}\b[^{{]*\{{", text)
    if not match:
        return None
    brace = match.end() - 1
    body = _extract_braced_block(text, brace)
    if body is None:
        return None
    return text[match.start() : brace] + body


def _make_initial_results() -> dict[str, PatchCheckResult]:
    return {
        pid: PatchCheckResult(patch_id=pid, slug=slug, patch_file=pfile)
        for pid, slug, pfile in PATCH_SPECS
    }


def _check_0001_persistent_pin(root: Path, res: PatchCheckResult) -> None:
    overlap_tokens = (
        "persistent-pin",
        "PersistentPinAware",
        "PersistentPin",
        "persistentPinAutoUnfixThreshold",
        "pin-unhealthy-log-interval",
        "persistent-pin-auto-unfix-threshold",
    )
    checked_files = (
        "core/Clash.Meta/adapter/outboundgroup/urltest.go",
        "core/Clash.Meta/adapter/outboundgroup/fallback.go",
        "core/Clash.Meta/adapter/outboundgroup/parser.go",
        "core/Clash.Meta/adapter/outboundgroup/groupbase.go",
        "core/Clash.Meta/hub/route/groups.go",
    )
    texts: dict[str, str | None] = {}
    for rel in checked_files:
        text = read_text_lf(root / rel)
        texts[rel] = text
        if text is None:
            continue
        found = [tok for tok in overlap_tokens if tok in text]
        if found:
            res.mark_overlap(
                f"Pristine `{rel}` already contains persistent-pin symbol(s): {', '.join(found)}",
                rel,
            )

    if res.overlap_detected:
        return

    # Verify exact upstream anchors that scripts/apply-upstream-patches.py adapts.
    urltest_rel = "core/Clash.Meta/adapter/outboundgroup/urltest.go"
    fallback_rel = "core/Clash.Meta/adapter/outboundgroup/fallback.go"
    route_rel = "core/Clash.Meta/hub/route/groups.go"

    urltest = texts[urltest_rel]
    if urltest is None:
        res.mark_conflict(f"Expected file missing: `{urltest_rel}`", urltest_rel)
    elif "u.smartPick(" in urltest and urltest.count(APPLY_MODULE.SMART_HOOK) != 1:
        res.mark_conflict(
            f"`{urltest_rel}` has `u.smartPick(` but drifted from the exact SMART_HOOK anchor expected by apply-upstream-patches.py",
            urltest_rel,
        )

    fallback = texts[fallback_rel]
    if fallback is None:
        res.mark_conflict(f"Expected file missing: `{fallback_rel}`", fallback_rel)
    elif (
        "firstAliveProxy(proxies, f.testUrl)" in fallback
        and fallback.count(APPLY_MODULE.DUPLICATE_FIRST_ALIVE) != 1
    ):
        res.mark_conflict(
            f"`{fallback_rel}` has `firstAliveProxy(proxies, f.testUrl)` but drifted from DUPLICATE_FIRST_ALIVE anchor",
            fallback_rel,
        )

    route = texts[route_rel]
    if route is None:
        res.mark_conflict(f"Expected file missing: `{route_rel}`", route_rel)
    elif APPLY_MODULE.KEEP_FIXED in route and route.count(APPLY_MODULE.FORCE_SET) != 1:
        res.mark_conflict(
            f"`{route_rel}` has `keep-fixed` query handling but drifted from FORCE_SET anchor",
            route_rel,
        )


def _check_0002_socks_share_links(root: Path, res: PatchCheckResult) -> None:
    convert_dir = root / "core/Clash.Meta/common/convert"
    candidates: list[Path] = []
    if convert_dir.is_dir():
        candidates.extend(
            sorted(p for p in convert_dir.glob("*.go") if not p.name.endswith("_test.go"))
        )
    for rel in (
        "core/nodes.go",
        "core/nodes_import.go",
        "core/proxy_share.go",
        "core/socks_nodes.go",
        "core/profile/nodes.go",
        "core/profile/nodes_import.go",
        "core/profile/proxy_share.go",
        "core/profile/socks_nodes.go",
    ):
        p = root / rel
        if p.is_file():
            candidates.append(p)

    # Check if our newly added files already exist natively upstream.
    for created_rel in ("core/Clash.Meta/common/convert/socks.go", "core/socks_nodes.go", "core/profile/socks_nodes.go"):
        if (root / created_rel).is_file():
            res.mark_overlap(f"Pristine upstream already provides `{created_rel}`", created_rel)

    patterns: tuple[tuple[str, re.Pattern[str]], ...] = (
        ("tg://socks", re.compile(r'tg://socks|case\s+"tg"\s*:|parseTelegramSocksLink')),
        ("socks5s / socks5+tls", re.compile(r'socks5s://|socks5\+tls://|"socks5s"|"socks5\+tls"')),
        ("stripURIInputComments", re.compile(r"\bstripURIInputComments\b")),
        ("parseSocksShareLink", re.compile(r"\bparseSocksShareLink\b")),
        ("validateNodeMapping", re.compile(r"\bvalidateNodeMapping\b")),
    )
    for path in candidates:
        text = read_text_lf(path)
        if text is None:
            continue
        rel = path.relative_to(root).as_posix()
        hits = [label for label, pat in patterns if pat.search(text)]
        if hits:
            res.mark_overlap(
                f"Pristine `{rel}` natively handles SOCKS share-link feature(s): {', '.join(hits)}",
                rel,
            )

    if res.overlap_detected:
        return

    # Verify structural anchors in v1.20.6+ core/profile/nodes_import.go.
    nodes_import_rel = "core/profile/nodes_import.go"
    nodes_import = read_text_lf(root / nodes_import_rel)
    if nodes_import is None:
        res.mark_conflict(f"Expected file missing: `{nodes_import_rel}`", nodes_import_rel)
    else:
        missing = [
            a for a in ("shareLinkStart", "isSubscriptionURL", "supportedShareScheme")
            if a not in nodes_import
        ]
        if missing:
            res.mark_conflict(
                f"`{nodes_import_rel}` is missing expected anchor(s): {', '.join(missing)}",
                nodes_import_rel,
            )


def _check_0003_protocol_templates(root: Path, res: PatchCheckResult) -> None:
    profiles_dir = root / "lib/views/profiles"
    for created_rel in (
        "lib/views/profiles/node_reference_view.dart",
        "lib/views/profiles/node_templates_data.dart",
    ):
        if (root / created_rel).is_file():
            res.mark_overlap(f"Pristine upstream already provides `{created_rel}`", created_rel)

    if profiles_dir.is_dir():
        for path in sorted(profiles_dir.glob("*.dart")):
            text = read_text_lf(path)
            if text is None:
                continue
            rel = path.relative_to(root).as_posix()
            for symbol in ("NodeConfigReferenceView", "NodeProtocolSpec", "buildNodeEditorPage"):
                if symbol in text:
                    res.mark_overlap(
                        f"Pristine `{rel}` already contains `{symbol}`",
                        rel,
                    )

    nodes_rel = "lib/views/profiles/nodes.dart"
    nodes_text = read_text_lf(root / nodes_rel)
    if nodes_text is not None:
        add_view = extract_dart_class(nodes_text, "AddNodeView")
        if add_view and re.search(
            r"""(?i)(type:\s*socks5?\b|_handleSocks\b|\bsocksDesc\b|['"]socks5?['"])""",
            add_view,
        ):
            res.mark_overlap(
                f"Pristine `{nodes_rel}` AddNodeView natively includes a SOCKS quick-add template/entry",
                nodes_rel,
            )


def _check_0004_core_injection_guards(root: Path, res: PatchCheckResult) -> None:
    for created_rel in ("core/nodes_groups.go", "core/profile/nodes_groups.go"):
        if (root / created_rel).is_file():
            res.mark_overlap(f"Pristine upstream already provides `{created_rel}`", created_rel)

    symbols = (
        "dialerReachWithProviders",
        "extractProviderDialers",
        "combineGroupFilter",
        "canInsertExplicitProxy",
    )
    for rel in (
        "core/nodes.go",
        "core/nodes_groups.go",
        "core/profile/nodes.go",
        "core/profile/nodes_groups.go",
    ):
        text = read_text_lf(root / rel)
        if text is None:
            continue
        found = [s for s in symbols if s in text]
        if found:
            res.mark_overlap(
                f"Pristine `{rel}` already contains injection-guard symbol(s): {', '.join(found)}",
                rel,
            )
            continue
        fn = extract_go_func(text, r"func\s+dialerReach\s*\(")
        if fn and re.search(r"ProxyProvider|providerDialer|groupUsedProviders|dialer-proxy", fn):
            res.mark_overlap(
                f"Pristine `{rel}` `dialerReach` natively traverses proxy-provider dialers",
                rel,
            )


def _check_0005_underlay_and_local_fronts(root: Path, res: PatchCheckResult) -> None:
    binding_rel = "lib/views/profiles/node_group_binding.dart"
    if (root / binding_rel).is_file():
        res.mark_overlap(f"Pristine upstream already provides `{binding_rel}`", binding_rel)

    edit_rel = "lib/views/profiles/edit_node.dart"
    nodes_rel = "lib/views/profiles/nodes.dart"
    edit_text = read_text_lf(root / edit_rel)
    nodes_text = read_text_lf(root / nodes_rel)

    overlap_tokens = (
        "underlayChipLabelOf",
        "localFrontCandidatesOf",
        "frontBlockedGroupsOf",
        "仅入网",
        "Underlay only",
        "underlayOnly",
    )
    for rel, text in ((edit_rel, edit_text), (nodes_rel, nodes_text)):
        if text is None:
            continue
        found = [tok for tok in overlap_tokens if tok in text]
        if found:
            res.mark_overlap(
                f"Pristine `{rel}` already contains underlay/local-front symbol(s): {', '.join(found)}",
                rel,
            )

    if edit_text is not None and not res.overlap_detected:
        binding_editor = extract_dart_class(edit_text, "_BindingEditor")
        if binding_editor and re.search(
            r"groups:\s*const\s*\[\s*\]|selected\.isEmpty|binding\.groups\.isEmpty",
            binding_editor,
        ):
            res.mark_overlap(
                f"Pristine `{edit_rel}` `_BindingEditor` natively supports empty-group underlay binding",
                edit_rel,
            )

    if res.overlap_detected:
        return

    # Verify structural anchors needed by patch 0005.
    if edit_text is None:
        res.mark_conflict(f"Expected file missing: `{edit_rel}`", edit_rel)
    else:
        missing_edit = [a for a in ("_buildProfile(", "class _BindingEditor") if a not in edit_text]
        if missing_edit:
            res.mark_conflict(
                f"`{edit_rel}` is missing expected anchor(s): {', '.join(missing_edit)}",
                edit_rel,
            )

    if nodes_text is None:
        res.mark_conflict(f"Expected file missing: `{nodes_rel}`", nodes_rel)
    else:
        missing_nodes = [a for a in ("bindingOf(", "class NodeItem") if a not in nodes_text]
        if missing_nodes:
            res.mark_conflict(
                f"`{nodes_rel}` is missing expected anchor(s): {', '.join(missing_nodes)}",
                nodes_rel,
            )


def _check_0006_easytier_readiness_and_status(root: Path, res: PatchCheckResult) -> None:
    et_rel = "core/Clash.Meta/adapter/outbound/easytier.go"
    ov_rel = "core/Clash.Meta/adapter/outbound/patch_overlay_easytier.go"
    et_text = read_text_lf(root / et_rel)
    ov_text = read_text_lf(root / ov_rel)

    direct_tokens = (
        "waitRouteReady",
        "recordConnectError",
        "easyTierDialReadyWait",
        "easyTierActivateReadyWait",
        'case "connect_error":',
    )
    for rel, text in ((et_rel, et_text), (ov_rel, ov_text)):
        if text is None:
            continue
        found = [tok for tok in direct_tokens if tok in text]
        if found:
            res.mark_overlap(
                f"Pristine `{rel}` already contains EasyTier readiness/status symbol(s): {', '.join(found)}",
                rel,
            )

    if et_text is not None:
        for fn_name in ("DialContext", "ListenPacketContext"):
            fn = extract_go_func(et_text, rf"func\s+\([^)]*\*EasyTier\)\s+{fn_name}\s*\(")
            if fn and re.search(r"\bListRoute\s*\(|waitRoute|routeReady", fn):
                res.mark_overlap(
                    f"Pristine `{et_rel}` `{fn_name}` natively checks/waits for route readiness",
                    et_rel,
                )

    if ov_text is not None:
        act_fn = extract_go_func(ov_text, r"func\s+\([^)]*\*EasyTier\)\s+overlayActivate\s*\(")
        if act_fn and re.search(r"\bListRoute\s*\(|waitRoute|routeReady", act_fn):
            res.mark_overlap(
                f"Pristine `{ov_rel}` `overlayActivate` natively waits for route readiness",
                ov_rel,
            )

        status_fn = extract_go_func(ov_text, r"func\s+\([^)]*\*EasyTier\)\s+overlayStatus\s*\(")
        if status_fn:
            if re.search(r"len\(\s*result\.Peers\s*\)\s*==\s*0", status_fn) and "OverlayStarting" in status_fn:
                res.mark_overlap(
                    f"Pristine `{ov_rel}` `overlayStatus` already guards `OverlayStarting` on `len(result.Peers) == 0`",
                    ov_rel,
                )
            elif "OverlayConnected" in status_fn and "ListRoute" in status_fn:
                first_connected = status_fn.find("OverlayConnected")
                first_list_route = status_fn.find("ListRoute")
                if first_connected > first_list_route:
                    res.mark_overlap(
                        f"Pristine `{ov_rel}` `overlayStatus` now defers `OverlayConnected` until after `ListRoute`",
                        ov_rel,
                    )

    if res.overlap_detected:
        return

    # Verify structural anchors in v1.20.6+ easytier.go (idle reclaim acquireUse hooks).
    if et_text is None:
        res.mark_conflict(f"Expected file missing: `{et_rel}`", et_rel)
    else:
        missing_et = [
            a for a in ("acquireUse(", "func (e *EasyTier) DialContext(", "func (e *EasyTier) ListenPacketContext(")
            if a not in et_text
        ]
        if missing_et:
            res.mark_conflict(
                f"`{et_rel}` is missing expected anchor(s): {', '.join(missing_et)}",
                et_rel,
            )


def _check_0007_easytier_relay_control(root: Path, res: PatchCheckResult) -> None:
    tokens = (
        "disable-relay-data",
        "disable_relay_data",
        "DisableRelayData",
        "disable-relay-kcp",
        "disable_relay_kcp",
        "DisableRelayKCP",
        "relay-network-whitelist",
        "relay_network_whitelist",
        "RelayNetworkWhitelist",
    )
    for rel in (
        "core/Clash.Meta/component/easytier/toml.go",
        "core/Clash.Meta/adapter/outbound/easytier.go",
        "core/Clash.Meta/adapter/outbound/easytier_stub.go",
    ):
        text = read_text_lf(root / rel)
        if text is None:
            continue
        found = [tok for tok in tokens if tok in text]
        if found:
            res.mark_overlap(
                f"Pristine `{rel}` natively defines EasyTier relay-control option(s): {', '.join(found)}",
                rel,
            )


def _check_0008_manual_input_protocol_catalog(root: Path, res: PatchCheckResult) -> None:
    for created_rel in (
        "lib/views/profiles/node_templates_catalog_mainstream.dart",
        "lib/views/profiles/node_templates_catalog_extra.dart",
        "core/profile/node_templates_catalog_test.go",
    ):
        if (root / created_rel).is_file():
            res.mark_overlap(f"Pristine upstream already provides `{created_rel}`", created_rel)

    profiles_dir = root / "lib/views/profiles"
    catalog_symbols = (
        "allNodeProtocolSpecs",
        "availableNodeProtocolSpecs",
        "detectYamlNodeProtocolSpec",
        "NodeProtocolGroup",
        "enableProtocolSelector",
        "vlessProtocolSpec",
        "wireguardProtocolSpec",
    )
    if profiles_dir.is_dir():
        for path in sorted(profiles_dir.glob("*.dart")):
            text = read_text_lf(path)
            if text is None:
                continue
            rel = path.relative_to(root).as_posix()
            found = [sym for sym in catalog_symbols if sym in text]
            if found:
                res.mark_overlap(
                    f"Pristine `{rel}` already contains manual-input protocol catalog symbol(s): {', '.join(found)}",
                    rel,
                )


def _check_0009_easytier_stealth_transports(root: Path, res: PatchCheckResult) -> None:
    for created_rel in (
        "core/Clash.Meta/component/easytier/stealth.go",
        "core/Clash.Meta/component/easytier/stealth_test.go",
        "core/Clash.Meta/adapter/outbound/easytier_stealth_test.go",
    ):
        if (root / created_rel).is_file():
            res.mark_overlap(f"Pristine upstream already provides `{created_rel}`", created_rel)

    tokens = (
        "transport-priority",
        "transport_priority",
        "TransportPriority",
        "quic-hy2",
        "tls-stealth",
        "StealthRegistry",
        "ServicesWithStealth",
        "RenderTOMLWithStealth",
    )
    for rel in (
        "core/Clash.Meta/component/easytier/platform.go",
        "core/Clash.Meta/component/easytier/toml.go",
        "core/Clash.Meta/adapter/outbound/easytier.go",
        "core/Clash.Meta/adapter/outbound/easytier_stub.go",
    ):
        text = read_text_lf(root / rel)
        if text is None:
            continue
        found = [tok for tok in tokens if tok in text]
        if found:
            res.mark_overlap(
                f"Pristine `{rel}` already defines EasyTier stealth-transport symbol(s): {', '.join(found)}",
                rel,
            )

    if res.overlap_detected:
        return

    plat_rel = "core/Clash.Meta/component/easytier/platform.go"
    plat_text = read_text_lf(root / plat_rel)
    if plat_text is None:
        res.mark_conflict(f"Expected file missing: `{plat_rel}`", plat_rel)
    else:
        missing = [a for a in ("func Services(", "func (s SocketFactory) ConnectTCP(") if a not in plat_text]
        if missing:
            res.mark_conflict(
                f"`{plat_rel}` is missing expected anchor(s): {', '.join(missing)}",
                plat_rel,
            )


def check_pristine_semantic_overlap(pristine_dir: Path) -> list[PatchCheckResult]:
    """Run deterministic, zero-network semantic overlap & anchor checks on a pristine upstream tree."""
    results = _make_initial_results()
    _check_0001_persistent_pin(pristine_dir, results["0001"])
    _check_0002_socks_share_links(pristine_dir, results["0002"])
    _check_0003_protocol_templates(pristine_dir, results["0003"])
    _check_0004_core_injection_guards(pristine_dir, results["0004"])
    _check_0005_underlay_and_local_fronts(pristine_dir, results["0005"])
    _check_0006_easytier_readiness_and_status(pristine_dir, results["0006"])
    _check_0007_easytier_relay_control(pristine_dir, results["0007"])
    _check_0008_manual_input_protocol_catalog(pristine_dir, results["0008"])
    _check_0009_easytier_stealth_transports(pristine_dir, results["0009"])
    return [results[pid] for pid, _, _ in PATCH_SPECS]


def _run_cmd(cmd: list[str], cwd: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    merged_env = dict(os.environ)
    merged_env.update(GIT_ENV)
    if env:
        merged_env.update(env)
    return subprocess.run(
        cmd,
        cwd=cwd,
        env=merged_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _summarize_git_error(output: str) -> tuple[str, list[str]]:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    interesting: list[str] = []
    files: list[str] = []
    for line in lines:
        if any(
            line.startswith(prefix)
            for prefix in ("error:", "CONFLICT", "fatal:", "Patch failed", "Unexpected upstream context")
        ):
            interesting.append(line)
        m = re.search(r"error:\s+([^\s:]+):|CONFLICT \([^)]*\):.*?(?:in|for)\s+([^\s]+)", line)
        if m:
            candidate = (m.group(1) or m.group(2) or "").strip("'\"")
            if candidate and "/" in candidate and candidate not in files:
                files.append(candidate)
    if not interesting:
        interesting = lines[:4]
    return "; ".join(interesting[:4]) or "git apply/am failed", files


def _reset_worktree(work_dir: Path) -> None:
    _run_cmd(["git", "am", "--abort"], work_dir)
    _run_cmd(["git", "reset", "--hard", "HEAD"], work_dir)
    _run_cmd(["git", "clean", "-fd"], work_dir)


def _find_bash() -> str | None:
    if os.name == "nt":
        try:
            exec_path = subprocess.check_output(
                ["git", "--exec-path"],
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
            ).strip()
            git_root = Path(exec_path).resolve()
            for candidate in (
                git_root.parents[2] / "bin/bash.exe",
                git_root.parents[2] / "usr/bin/bash.exe",
                git_root.parents[1] / "bin/bash.exe",
            ):
                if candidate.is_file():
                    return str(candidate)
        except (subprocess.CalledProcessError, FileNotFoundError, IndexError, OSError):
            pass
    found = shutil.which("bash")
    if os.name == "nt" and found and "system32" in found.lower():
        return None
    return found


def run_dry_run_apply_gate(
    bettbox_dir: Path,
    results: list[PatchCheckResult],
    patches_dir: Path = PATCHES_DIR,
) -> BuilderGateResult:
    """Dry-run apply all 8 patches + patch-app-links.sh + verify-source.sh in an isolated temp copy."""
    gate = BuilderGateResult(ran=True)
    by_id = {r.patch_id: r for r in results}
    patches = sorted(patches_dir.resolve().glob("*.patch"))
    if len(patches) != len(PATCH_SPECS):
        gate.patch_links_ok = False
        gate.details.append(f"Expected {len(PATCH_SPECS)} patch files in {patches_dir}, found {len(patches)}")
        return gate

    bash_exe = _find_bash()

    with tempfile.TemporaryDirectory(prefix="bettbox-drift-") as tmp_root:
        work_dir = Path(tmp_root) / "source"
        shutil.copytree(bettbox_dir, work_dir, symlinks=True)

        _run_cmd(["git", "config", "user.name", GIT_ENV["GIT_AUTHOR_NAME"]], work_dir)
        _run_cmd(["git", "config", "user.email", GIT_ENV["GIT_AUTHOR_EMAIL"]], work_dir)
        _run_cmd(["git", "config", "core.autocrlf", "false"], work_dir)
        # Ensure LF checkout matches the index cleanly even if the source clone used autocrlf=true.
        _run_cmd(["git", "checkout-index", "--force", "--all"], work_dir)
        _run_cmd(["git", "reset", "--hard", "HEAD"], work_dir)

        rev = _run_cmd(["git", "rev-parse", "HEAD"], work_dir)
        if rev.returncode != 0:
            gate.patch_links_ok = False
            gate.details.append(f"Target directory is not a valid git checkout: {rev.stderr.strip()}")
            return gate
        upstream_sha = rev.stdout.strip()

        applied_count = 0
        # 1. Apply 0001 using apply-upstream-patches.py logic in a subprocess so cwd/git stay isolated.
        patch_0001 = patches[0]
        p0001_code = (
            "import importlib.util, pathlib; "
            f"spec = importlib.util.spec_from_file_location('a', {str(SCRIPTS_DIR / 'apply-upstream-patches.py')!r}); "
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); "
            f"print(m.apply_persistent_pin(pathlib.Path({str(patch_0001)!r})))"
        )
        proc = _run_cmd([sys.executable, "-c", p0001_code], work_dir)
        if proc.returncode == 0:
            applied_count += 1
        else:
            summary, files = _summarize_git_error(proc.stderr + "\n" + proc.stdout)
            by_id["0001"].mark_conflict(f"Dry-run apply of 0001 failed: {summary}")
            for f in files:
                by_id["0001"].add_file(f)
            _reset_worktree(work_dir)

        # 2. Apply 0002..0009 sequentially, recovering after any failure so every patch is checked.
        for patch_path in patches[1:]:
            pid = patch_path.name[:4]
            proc = _run_cmd(["git", "am", "--3way", str(patch_path)], work_dir)
            if proc.returncode == 0:
                applied_count += 1
            else:
                summary, files = _summarize_git_error(proc.stderr + "\n" + proc.stdout)
                note = f"Dry-run `git am --3way` failed: {summary}"
                if applied_count < int(pid) - 1:
                    note += " (note: earlier patch(es) did not apply)"
                by_id[pid].mark_conflict(note)
                for f in files:
                    by_id[pid].add_file(f)
                _reset_worktree(work_dir)

        # 3. Check patch-app-links.sh (and verify-source.sh when all patches applied cleanly).
        if not bash_exe:
            gate.details.append("`bash` not found on PATH; skipped patch-app-links.sh and verify-source.sh")
            return gate

        patch_links_script = (SCRIPTS_DIR / "patch-app-links.sh").as_posix()
        verify_source_script = (SCRIPTS_DIR / "verify-source.sh").as_posix()

        if applied_count == len(patches):
            link_proc = _run_cmd([bash_exe, patch_links_script, "."], work_dir)
            if link_proc.returncode == 0:
                gate.patch_links_ok = True
                add_files = [
                    "lib/common/constant.dart",
                    "lib/views/about.dart",
                    "lib/common/system.dart",
                    "linux/packaging/deb/make_config.yaml",
                    "linux/packaging/rpm/make_config.yaml",
                ]
                existing_add = [f for f in add_files if (work_dir / f).is_file()]
                _run_cmd(["git", "add", "--", *existing_add], work_dir)
                _run_cmd(
                    ["git", "commit", "-m", "chore(builder): point updates and releases to lovitus/Bettbox"],
                    work_dir,
                )
                verify_proc = _run_cmd(
                    [bash_exe, verify_source_script, work_dir.as_posix(), upstream_sha],
                    REPO_ROOT,
                )
                if verify_proc.returncode == 0:
                    gate.verify_source_ok = True
                    gate.details.append(f"All {len(patches)} patches, patch-app-links.sh, and verify-source.sh passed cleanly.")
                else:
                    gate.verify_source_ok = False
                    err_lines = [
                        l.strip()
                        for l in (verify_proc.stderr + "\n" + verify_proc.stdout).splitlines()
                        if l.strip()
                    ]
                    gate.details.append(
                        f"verify-source.sh failed: {'; '.join(err_lines[:4]) or 'non-zero exit'}"
                    )
            else:
                gate.patch_links_ok = False
                err_lines = [l.strip() for l in (link_proc.stderr + "\n" + link_proc.stdout).splitlines() if l.strip()]
                gate.details.append(f"patch-app-links.sh failed: {'; '.join(err_lines[:4]) or 'non-zero exit'}")
        else:
            # Still verify patch-app-links.sh on pristine HEAD so link/capability drift is visible too.
            _run_cmd(["git", "reset", "--hard", upstream_sha], work_dir)
            _run_cmd(["git", "clean", "-fd"], work_dir)
            link_proc = _run_cmd([bash_exe, patch_links_script, "."], work_dir)
            gate.patch_links_ok = link_proc.returncode == 0
            if not gate.patch_links_ok:
                err_lines = [l.strip() for l in (link_proc.stderr + "\n" + link_proc.stdout).splitlines() if l.strip()]
                gate.details.append(f"patch-app-links.sh failed: {'; '.join(err_lines[:4]) or 'non-zero exit'}")
            gate.verify_source_ok = None
            gate.details.append(
                f"Applied {applied_count}/{len(patches)} patches cleanly; skipped verify-source.sh due to patch conflict(s)."
            )

    return gate


def fetch_mihomo_pr_2627_state(timeout: float = 10.0) -> dict[str, Any]:
    """Query GitHub REST API for MetaCubeX/mihomo PR #2627 state, degrading gracefully if offline."""
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "bettbox-mesh-drift-monitor",
    }
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = Request(MIHOMO_PR_2627_API, headers=headers)
    try:
        with urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return {
            "state": data.get("state", "unknown"),
            "merged": bool(data.get("merged", False)),
            "merged_at": data.get("merged_at"),
            "url": data.get("html_url", MIHOMO_PR_2627_URL),
        }
    except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        return {"error": str(exc), "url": MIHOMO_PR_2627_URL}


def check_mihomo_upstream(
    mihomo_dir: Path,
    bettbox_dir: Path | None,
    results: list[PatchCheckResult],
    allow_network: bool = True,
) -> MihomoCheckResult:
    """Inspect MetaCubeX/mihomo@Meta for PR #2627 / SOCKS adoption and early-notice anchor drift."""
    info = MihomoCheckResult(checked=True, commit=git_rev_parse(mihomo_dir))
    by_id = {r.patch_id: r for r in results}

    # 1. Optional GitHub PR #2627 API check.
    if allow_network:
        pr = fetch_mihomo_pr_2627_state()
        info.pr_2627 = pr
        if pr.get("merged"):
            if "0001" not in info.adopted_patches:
                info.adopted_patches.append("0001")
            msg = f"MetaCubeX/mihomo PR #2627 is MERGED ({pr.get('merged_at') or 'date unknown'}): {pr.get('url')}"
            info.findings.append(msg)
            by_id["0001"].mark_overlap(msg, "core/Clash.Meta/adapter/outboundgroup/urltest.go")

    # 2. Check mihomo@Meta source for persistent-pin (0001) adoption.
    pin_tokens = (
        "persistent-pin",
        "PersistentPinAware",
        "PersistentPin",
        "persistentPinAutoUnfixThreshold",
        "pin-unhealthy-log-interval",
    )
    pin_files = (
        "adapter/outboundgroup/urltest.go",
        "adapter/outboundgroup/fallback.go",
        "adapter/outboundgroup/parser.go",
        "adapter/outboundgroup/groupbase.go",
        "hub/route/groups.go",
    )
    for rel in pin_files:
        text = read_text_lf(mihomo_dir / rel)
        if text is None:
            continue
        found = [tok for tok in pin_tokens if tok in text]
        if found:
            if "0001" not in info.adopted_patches:
                info.adopted_patches.append("0001")
            msg = f"`mihomo@Meta` `{rel}` contains persistent-pin symbol(s): {', '.join(found)}"
            info.findings.append(msg)
            by_id["0001"].mark_overlap(msg, f"core/Clash.Meta/{rel}")

    # 3. Check mihomo@Meta source for SOCKS share-link (0002) adoption.
    convert_dir = mihomo_dir / "common/convert"
    socks_pat = re.compile(r'tg://socks|case\s+"tg"\s*:|parseTelegramSocksLink|socks5s://|socks5\+tls://|"socks5s"|"socks5\+tls"')
    if convert_dir.is_dir():
        for path in sorted(p for p in convert_dir.glob("*.go") if not p.name.endswith("_test.go")):
            text = read_text_lf(path)
            if text is None:
                continue
            m = socks_pat.search(text)
            if m:
                if "0002" not in info.adopted_patches:
                    info.adopted_patches.append("0002")
                rel = path.relative_to(mihomo_dir).as_posix()
                msg = f"`mihomo@Meta` `{rel}` natively handles `{m.group(0)}`"
                info.findings.append(msg)
                by_id["0002"].mark_overlap(msg, f"core/Clash.Meta/{rel}")

    # 4. Early-notice function anchor check on mihomo@Meta (detects upcoming breaking syncs).
    anchor_checks: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
        (
            "0001",
            "adapter/outboundgroup/urltest.go",
            r"func\s+\(u\s+\*URLTest\)\s+fast\s*\(",
            ("u.fastSingle.Do(", "fast := proxies[0]", "LastDelayForTestUrl"),
        ),
        (
            "0001",
            "adapter/outboundgroup/fallback.go",
            r"func\s+\(f\s+\*Fallback\)\s+findAliveProxy\s*\(",
            ("AliveForTestUrl(f.testUrl)", "f.selected"),
        ),
        (
            "0001",
            "hub/route/groups.go",
            r"func\s+getGroupDelay\s*\(",
            ('selectAble.ForceSet("")', 'cachefile.Cache().SetSelected(proxy.Name(), "")'),
        ),
        (
            "0002",
            "common/convert/converter.go",
            r"func\s+ConvertsV2Ray\s*\(",
            ('case "socks", "socks5", "socks5h", "http", "https":',),
        ),
    )
    for pid, rel, fn_pat, required_snippets in anchor_checks:
        if pid in info.adopted_patches:
            continue
        text = read_text_lf(mihomo_dir / rel)
        if text is None:
            notice = f"`mihomo@Meta` is missing `{rel}` (early notice for patch {pid})"
            info.notices.append(notice)
            by_id[pid].mark_mihomo_notice(notice, f"core/Clash.Meta/{rel}")
            continue
        fn = extract_go_func(text, fn_pat)
        if fn is None:
            notice = f"`mihomo@Meta` `{rel}` refactored/removed function matching `{fn_pat}`"
            info.notices.append(notice)
            by_id[pid].mark_mihomo_notice(notice, f"core/Clash.Meta/{rel}")
            continue
        missing = [s for s in required_snippets if s not in fn]
        if missing:
            notice = f"`mihomo@Meta` `{rel}` changed key anchor(s) touched by patch {pid}: {', '.join(missing)}"
            info.notices.append(notice)
            by_id[pid].mark_mihomo_notice(notice, f"core/Clash.Meta/{rel}")

    # 5. Informational diff line counts between Bettbox's embedded Clash.Meta and mihomo@Meta.
    if bettbox_dir is not None:
        for rel in (
            "adapter/outboundgroup/urltest.go",
            "adapter/outboundgroup/fallback.go",
            "hub/route/groups.go",
            "common/convert/converter.go",
        ):
            b_text = read_text_lf(bettbox_dir / "core/Clash.Meta" / rel)
            m_text = read_text_lf(mihomo_dir / rel)
            if b_text is not None and m_text is not None:
                diff_lines = list(
                    difflib.unified_diff(
                        b_text.splitlines(),
                        m_text.splitlines(),
                        fromfile=f"bettbox/{rel}",
                        tofile=f"mihomo/{rel}",
                        n=0,
                    )
                )
                info.diff_stats[rel] = len(diff_lines)

    return info


def render_markdown_report(report: DriftReport) -> str:
    """Render a concise, actionable Markdown summary report."""
    lines: list[str] = []
    if report.mode == "release-gate":
        heading = "Upstream Overlap Release-Gate Report"
    else:
        heading = "Upstream Drift & Semantic-Overlap Report"

    verdict = "ACTION REQUIRED" if report.actionable else "CLEAN"
    lines.append(f"## {heading} ({verdict})")
    lines.append("")
    lines.append(f"- **Mode**: `{report.mode}`")
    lines.append(f"- **Upstream Bettbox**: `{report.bettbox_ref}` (`{report.bettbox_commit}`)")
    if report.mihomo.checked:
        pr_summary = "skipped (`--no-network`)"
        if report.mihomo.pr_2627 is not None:
            pr = report.mihomo.pr_2627
            if "error" in pr:
                pr_summary = f"API unavailable ({pr['error']})"
            else:
                state_str = "merged" if pr.get("merged") else pr.get("state", "unknown")
                pr_summary = f"[{state_str}]({pr.get('url', MIHOMO_PR_2627_URL)})"
        lines.append(
            f"- **Upstream mihomo (`Meta`)**: `{report.mihomo.commit}` | PR #2627: {pr_summary}"
        )
    if report.builder_gate.ran:
        link_str = {True: "PASS", False: "FAIL", None: "SKIPPED"}[report.builder_gate.patch_links_ok]
        verify_str = {True: "PASS", False: "FAIL", None: "SKIPPED"}[report.builder_gate.verify_source_ok]
        lines.append(f"- **Builder Dry-Run Gate**: `patch-app-links.sh`: **{link_str}** | `verify-source.sh`: **{verify_str}**")
    lines.append("")

    lines.append("| Patch | Feature | Status | Affected Files | Recommendation |")
    lines.append("|---|---|---|---|---|")
    for p in report.patches:
        files_cell = ", ".join(f"`{f}`" for f in p.touched_files[:4])
        if len(p.touched_files) > 4:
            files_cell += f" (+{len(p.touched_files) - 4} more)"
        if not files_cell:
            files_cell = "—"
        lines.append(
            f"| `{p.patch_id}` | `{p.slug}` | `{p.status}` | {files_cell} | {p.recommendation} |"
        )
    lines.append("")

    detailed = [p for p in report.patches if p.findings]
    if detailed:
        lines.append("### Findings")
        lines.append("")
        for p in detailed:
            lines.append(f"- **`{p.patch_id}` ({p.slug}) — `{p.status}`**")
            for item in p.findings:
                lines.append(f"  - {item}")
        lines.append("")

    if report.builder_gate.details:
        lines.append("### Builder Gate Details")
        lines.append("")
        for detail in report.builder_gate.details:
            lines.append(f"- {detail}")
        lines.append("")

    if report.mihomo.checked and (report.mihomo.findings or report.mihomo.notices or report.mihomo.diff_stats):
        lines.append("### MetaCubeX/mihomo@Meta Notes")
        lines.append("")
        for item in report.mihomo.findings:
            lines.append(f"- **[ACTIONABLE]** {item}")
        for item in report.mihomo.notices:
            lines.append(f"- **[NOTICE]** {item}")
        if report.mihomo.diff_stats:
            stats = ", ".join(f"`{k}`: {v} diff lines" for k, v in sorted(report.mihomo.diff_stats.items()))
            lines.append(f"- Informational diff vs Bettbox `core/Clash.Meta`: {stats}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def run_release_gate(pristine_dir: Path, ref_label: str = "pristine") -> DriftReport:
    results = check_pristine_semantic_overlap(pristine_dir)
    return DriftReport(
        mode="release-gate",
        bettbox_dir=str(pristine_dir),
        bettbox_commit=git_rev_parse(pristine_dir),
        bettbox_ref=ref_label,
        patches=results,
    )


def run_full_check(
    bettbox_dir: Path,
    mihomo_dir: Path | None = None,
    *,
    bettbox_ref: str = "main",
    patches_dir: Path = PATCHES_DIR,
    allow_network: bool = True,
    skip_dry_run: bool = False,
) -> DriftReport:
    results = check_pristine_semantic_overlap(bettbox_dir)
    gate = BuilderGateResult(ran=False)
    if not skip_dry_run:
        gate = run_dry_run_apply_gate(bettbox_dir, results, patches_dir=patches_dir)
    mihomo_res = MihomoCheckResult(checked=False)
    if mihomo_dir is not None:
        mihomo_res = check_mihomo_upstream(
            mihomo_dir,
            bettbox_dir,
            results,
            allow_network=allow_network,
        )
    return DriftReport(
        mode="full",
        bettbox_dir=str(bettbox_dir),
        bettbox_commit=git_rev_parse(bettbox_dir),
        bettbox_ref=bettbox_ref,
        patches=results,
        mihomo=mihomo_res,
        builder_gate=gate,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--mode",
        choices=("release-gate", "full"),
        required=True,
        help="release-gate (local zero-network fail-closed check) or full (drift + dry-run + mihomo)",
    )
    parser.add_argument(
        "--pristine-dir",
        type=Path,
        help="Pristine upstream Bettbox checkout directory (for --mode release-gate)",
    )
    parser.add_argument(
        "--bettbox-dir",
        type=Path,
        help="Upstream Bettbox checkout directory (for --mode full)",
    )
    parser.add_argument(
        "--bettbox-ref",
        default="main",
        help="Display label for the checked Bettbox ref (default: main)",
    )
    parser.add_argument(
        "--mihomo-dir",
        type=Path,
        default=None,
        help="Optional MetaCubeX/mihomo@Meta checkout directory (for --mode full)",
    )
    parser.add_argument(
        "--patches-dir",
        type=Path,
        default=PATCHES_DIR,
        help="Patch directory (default: repo patches/)",
    )
    parser.add_argument(
        "--output-md",
        type=Path,
        default=None,
        help="Optional file path to write the Markdown report",
    )
    parser.add_argument(
        "--json-output",
        type=Path,
        default=None,
        help="Optional file path to write structured JSON results",
    )
    parser.add_argument(
        "--fail-on-drift",
        action="store_true",
        help="In full mode, exit non-zero if any actionable drift or overlap is detected",
    )
    parser.add_argument(
        "--no-network",
        action="store_true",
        help="Disable optional GitHub API checks (e.g., mihomo PR #2627)",
    )
    parser.add_argument(
        "--skip-dry-run",
        action="store_true",
        help="In full mode, skip temporary dry-run patch apply gate",
    )
    args = parser.parse_args(argv)
    if args.mode == "release-gate" and args.pristine_dir is None:
        parser.error("--pristine-dir is required for --mode release-gate")
    if args.mode == "full" and args.bettbox_dir is None:
        parser.error("--bettbox-dir is required for --mode full")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.mode == "release-gate":
        report = run_release_gate(args.pristine_dir.resolve(), ref_label=args.bettbox_ref)
    else:
        mihomo_dir = args.mihomo_dir.resolve() if args.mihomo_dir is not None else None
        report = run_full_check(
            args.bettbox_dir.resolve(),
            mihomo_dir,
            bettbox_ref=args.bettbox_ref,
            patches_dir=args.patches_dir.resolve(),
            allow_network=not args.no_network,
            skip_dry_run=args.skip_dry_run,
        )

    markdown = render_markdown_report(report)
    sys.stdout.write(markdown)

    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(markdown, encoding="utf-8", newline="\n")

    if args.json_output is not None:
        args.json_output.parent.mkdir(parents=True, exist_ok=True)
        args.json_output.write_text(
            json.dumps(report.to_dict(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )

    if args.mode == "release-gate":
        if report.actionable:
            sys.stderr.write(
                "Release gate FAILED: upstream semantic overlap or anchor drift detected before patching.\n"
            )
            return 1
        return 0

    if args.fail_on_drift and report.actionable:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
