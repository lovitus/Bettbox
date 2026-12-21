#!/usr/bin/env bash
set -euo pipefail

source_root="${1:-.}"
py_cmd="$(command -v python3 || command -v python)"

"$py_cmd" - "$source_root" <<'PY'
from pathlib import Path
import sys

root = Path(sys.argv[1])
replacements = {
    root / "lib/common/constant.dart": (
        "const repository = 'appshubcc/Bettbox';",
        "const repository = 'lovitus/Bettbox';",
    ),
    root / "lib/views/about.dart": (
        "https://github.com/appshubcc/Bettbox",
        "https://github.com/lovitus/Bettbox",
    ),
}

# Keep the installer and the in-app authorization prompt on the same network-only policy;
# scripts/verify-linux-packages.sh requires exactly these three capabilities.
system = root / "lib/common/system.dart"
if system.is_file() and "cap_sys_ptrace" in system.read_text(encoding="utf-8"):
    network = "cap_net_admin,cap_net_bind_service,cap_net_raw"
    for path in (system, root / "linux/packaging/deb/make_config.yaml", root / "linux/packaging/rpm/make_config.yaml"):
        replacements[path] = (network + ",cap_sys_ptrace=+ep", network + "=+ep")

system_check = (
    "output.contains('cap_net_admin') &&\n            output.contains('cap_sys_ptrace');",
    "output.contains('cap_net_admin') &&\n            output.contains('cap_net_bind_service') &&\n            output.contains('cap_net_raw');",
)

for path, (old, new) in replacements.items():
    if not path.is_file():
        raise SystemExit(f"required upstream file is missing: {path}")
    text = path.read_text(encoding="utf-8")
    count = text.count(old)
    if count != 1:
        raise SystemExit(
            f"expected exactly one occurrence of {old!r} in {path}, found {count}"
        )
    text = text.replace(old, new)
    if path == system:
        if text.count(system_check[0]) != 1:
            raise SystemExit(f"expected exactly one cap_sys_ptrace check in {path}")
        text = text.replace(*system_check)
    if "cap_sys_ptrace" in text:
        raise SystemExit(f"unexpected Linux capability declaration in {path}")
    path.write_text(text, encoding="utf-8", newline="\n")
PY
