#!/usr/bin/env python3
"""Apply the reviewed patch series to an upstream Bettbox checkout (run from its root).

Patch 0001 (persistent pin) stays byte-identical across upstream releases. Only the reviewed
upstream routing changes around it are adapted here, each with an exact single-match edit:

* v1.20.5+ SmartPick hook in url-test: removed before 0001 is replayed and re-inserted after
  the pin handling, so a pin keeps priority, SmartPick still beats latency, and dead picks
  are rejected.
* v1.20.4+ duplicate ``firstAliveProxy`` block in fallback: the patched loop already checks
  every member, and the block re-reads ``f.selected`` without the lock.
* v1.20.5+ ``keep-fixed`` delay-test query: the PersistentPinAware guard is placed inside it.

Fix-ups are folded into the 0001 commit with ``git commit --amend`` so the commit subject and
reviewed file scope stay unchanged. The remaining patches are replayed with ``git am --3way``.
"""
import argparse
from pathlib import Path
import subprocess
import sys

CORE = Path("core/Clash.Meta")
URLTEST = CORE / "adapter/outboundgroup/urltest.go"
FALLBACK = CORE / "adapter/outboundgroup/fallback.go"
ROUTE = CORE / "hub/route/groups.go"
PATCHES = Path(__file__).resolve().parents[1] / "patches"

SMART_HOOK = (
    "\t\tif pick := u.smartPick(proxies); pick != nil {\n"
    "\t\t\tu.fastNode = pick\n"
    "\t\t\treturn pick, nil\n"
    "\t\t}\n"
    "\n"
)
PINNED_SMART_HOOK = (
    "\t\tif pick := u.smartPick(proxies); pick != nil && pick.AliveForTestUrl(u.testUrl) {\n"
    "\t\t\tu.setFastNode(pick)\n"
    "\t\t\treturn pick, nil\n"
    "\t\t}\n"
    "\n"
)
# First line of the latency selection block that 0001 introduces in urltest.go.
SMART_BOUNDARY = "\t\tvar (\n\t\t\tfast         C.Proxy\n"
DUPLICATE_FIRST_ALIVE = (
    '\tif f.selected != "" {\n'
    "\t\tif proxy := firstAliveProxy(proxies, f.testUrl); proxy != nil {\n"
    "\t\t\treturn proxy\n"
    "\t\t}\n"
    "\t}\n"
    "\n"
)
KEEP_FIXED = 'if query.Get("keep-fixed") != "true" {'
FORCE_SET = '\t\t\tselectAble.ForceSet("")\n\t\t\tcachefile.Cache().SetSelected(proxy.Name(), "")\n'
PIN_GUARD = (
    "\t\t\tif pinAware, ok := proxy.Adapter().(outboundgroup.PersistentPinAware); "
    "!ok || !pinAware.PersistentPin() {\n"
)


def replace_once(text, old, new):
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"Unexpected upstream context ({count} matches): {old!r}")
    return text.replace(old, new)


def strip_smart_pick(text):
    return replace_once(text, SMART_HOOK, "")


def restore_smart_pick(text):
    return replace_once(text, SMART_BOUNDARY, PINNED_SMART_HOOK + SMART_BOUNDARY)


def drop_duplicate_first_alive(text):
    return replace_once(text, DUPLICATE_FIRST_ALIVE, "")


def guard_keep_fixed(text):
    indented = "".join("\t" + line for line in FORCE_SET.splitlines(True))
    return replace_once(text, FORCE_SET, PIN_GUARD + indented + "\t\t\t}\n")


def read(path):
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def write(path, text):
    path.write_text(text, encoding="utf-8", newline="\n")


def git(*args):
    subprocess.run(["git", *args], check=True)


def apply_persistent_pin(patch):
    has_smart = "u.smartPick(" in read(URLTEST)
    has_keep_fixed = KEEP_FIXED in read(ROUTE)
    excludes = []
    if has_smart:
        # Replay against the selection boundary of older tags; the hook is restored below.
        write(URLTEST, strip_smart_pick(read(URLTEST)))
        git("apply", f"--include={URLTEST.as_posix()}", str(patch))
        excludes.append(URLTEST)
    if has_keep_fixed:
        excludes.append(ROUTE)
    git("am", "--3way", *(f"--exclude={path.as_posix()}" for path in excludes), str(patch))

    changed = []
    if has_smart:
        write(URLTEST, restore_smart_pick(read(URLTEST)))
        changed.append(URLTEST)
    if has_keep_fixed:
        write(ROUTE, guard_keep_fixed(read(ROUTE)))
        changed.append(ROUTE)
    if "firstAliveProxy(proxies, f.testUrl)" in read(FALLBACK):
        write(FALLBACK, drop_duplicate_first_alive(read(FALLBACK)))
        changed.append(FALLBACK)
    if changed:
        git("add", "--", *(path.as_posix() for path in changed))
        git("commit", "--amend", "--no-edit", "--quiet")
    return {"smart_pick": has_smart, "keep_fixed": has_keep_fixed,
            "amended": [path.as_posix() for path in changed]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--patches", type=Path, default=PATCHES, help="patch directory")
    args = parser.parse_args(argv)
    patches = sorted(args.patches.resolve().glob("*.patch"))
    if not patches or not patches[0].name.startswith("0001-"):
        raise SystemExit(f"expected 0001-*.patch first in {args.patches}")
    result = apply_persistent_pin(patches[0])
    print(f"0001 adapted: {result}", file=sys.stderr)
    for patch in patches[1:]:
        git("am", "--3way", str(patch))


if __name__ == "__main__":
    main()
