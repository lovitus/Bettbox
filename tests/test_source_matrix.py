"""Exercise the source gate against supported and unreviewed matrix and .fvmrc changes."""
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts/verify-source.sh"
CODE = SCRIPT.read_text(encoding="utf-8").split("<<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
V197 = "5df714e0d5f133f3a4146dc2b1adfb2311f5f0d0"
V198 = "88b9597ad88f597e61a2843ad6fe33d5bdee8950"
V1201 = "bd94edb933e0b87c968d91bc4cb2f2043999a061"
V1203 = "a8c275d9f02244dba7d959c759a7333030e857fa"
MAIN_V1204 = "84fa28168412576359eb72349a8825d42087f70f"
FVMRC = '{\n  "flutter": "3.47.9"\n}\n'
PORTABLE_UPLOAD = """      - name: Upload Windows Portable Artifact
        if: matrix.platform == 'windows' && matrix.arch == 'amd64' && matrix.standard != true
        uses: actions/upload-artifact@v7
        with:
          name: Bettbox-${{ matrix.platform }}-${{ matrix.arch }}${{ matrix.compatible == true && '-compatible' || '' }}-portable
          path: ./dist/*.zip
          archive: false
          overwrite: true
"""
PACKAGER = """void main() {
  final makePortable =
      (args['portable'] as bool?) ?? (arch == 'amd64' && !standard);
  if (makePortable) {
    final portableOutputBaseName =
        'Bettbox-$appVersion-windows-$desc-portable.zip';
  }
}
"""
TARGETS = [
    ("android", "ubuntu-24.04", arch, False)
    for arch in ("arm64", "amd64", "arm", "universal")
] + [
    ("windows", "windows-2022", "amd64", False),
    ("windows", "windows-11-arm", "arm64", False),
    ("windows", "windows-2022", "amd64", True),
    ("macos", "macos-26", "arm64", False),
    ("macos", "macos-26", "amd64", False),
    ("linux", "ubuntu-22.04", "amd64", False),
    ("linux", "ubuntu-24.04-arm", "arm64", False),
    ("linux", "ubuntu-22.04", "amd64", True),
]


def matrix(*variants):
    text = "jobs:\n  build:\n    strategy:\n      matrix:\n        include:\n"
    for platform in ("android", "windows", "macos", "linux"):
        for variant in variants:
            for name, os_name, arch, compatible in TARGETS:
                if name != platform:
                    continue
                text += f"          - platform: {name}\n            os: {os_name}\n            arch: {arch}\n"
                if compatible:
                    text += "            compatible: true\n"
                if variant:
                    text += f"            {variant}: true\n"
    return text + "\n    steps:\n" + PORTABLE_UPLOAD


class SourceMatrix(unittest.TestCase):
    def check_gate(self, workflow, accepted, commit=V1203, packager=PACKAGER, fvmrc=FVMRC):
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / ".github/workflows/build.yaml"
            target.parent.mkdir(parents=True)
            target.write_text(workflow, encoding="utf-8")
            package = Path(root) / "windows/packaging/exe/package_windows.dart"
            package.parent.mkdir(parents=True)
            package.write_text(packager, encoding="utf-8")
            if fvmrc is not None:
                (Path(root) / ".fvmrc").write_text(fvmrc, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-c", CODE, commit], cwd=root,
                capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(result.returncode == 0, accepted, result.stderr)

    def test_versioned_matrices(self):
        layouts = [(None,), (None, "lite"), (None, "standard"), (None, "standard")]
        for commit, expected in zip([V197, V198, V1201, V1203], layouts):
            for layout in [(None,), (None, "lite"), (None, "standard")]:
                with self.subTest(commit=commit, layout=layout):
                    fvmrc = FVMRC if commit == V1203 else None
                    self.check_gate(matrix(*layout), layout == expected, commit, fvmrc=fvmrc)

    def test_fvmrc_validation_on_modern_releases(self):
        current = matrix(None, "standard")
        for label, content, accepted in [
            ("valid fvmrc", FVMRC, True),
            ("missing fvmrc", None, False),
            ("malformed json", "{broken", False),
            ("missing flutter key", '{"dart": "3.13.0"}', False),
            ("non-semver flutter version", '{"flutter": "stable"}', False),
        ]:
            with self.subTest(label=label):
                self.check_gate(current, accepted, commit=MAIN_V1204, fvmrc=content)

    def test_supported_and_unreviewed_matrices(self):
        current = matrix(None, "standard")
        cases = [
            ("missing plain variant", matrix("standard"), False),
            ("duplicate complete variant", matrix(None, "standard", "standard"), False),
            ("unexpected third variant", matrix(None, "standard", "lite"), False),
            ("boolean signing metadata", current.replace("            arch: amd64\n", "            arch: amd64\n            sign: true\n", 1), True),
            (
                "expression signing metadata from upstream main 84fa281",
                current.replace(
                    "            os: windows-11-arm\n            arch: arm64\n",
                    "            os: windows-11-arm\n            arch: arm64\n            sign: ${{ !contains(github.ref_name, 'pre') }}\n",
                    1,
                ),
                True,
            ),
            (
                "invalid signing metadata literal",
                current.replace("            arch: amd64\n", "            arch: amd64\n            sign: maybe\n", 1),
                False,
            ),
            (
                "unterminated signing expression",
                current.replace("            arch: amd64\n", "            arch: amd64\n            sign: ${{ broken\n", 1),
                False,
            ),
            ("reordered extra target", current.replace("\n    steps:", "          - arch: amd64\n            platform: linux\n            os: ubuntu-22.04\n            compatible: true\n            lite: true\n\n    steps:"), False),
            ("unknown field", current.replace("            arch: arm64\n", "            arch: arm64\n            variant: other\n", 1), False),
            ("duplicate field", current.replace("            arch: arm64\n", "            arch: arm64\n            arch: arm64\n", 1), False),
            ("unknown architecture", current.replace("arch: arm64", "arch: riscv64", 1), False),
            ("missing Standard marker", current.replace("            standard: true\n", "", 1), False),
            ("false Standard marker", current.replace("standard: true", "standard: false", 1), False),
            ("changed runner", current.replace("os: macos-26", "os: macos-27", 1), False),
        ]
        for label, text, accepted in cases:
            with self.subTest(label=label):
                self.check_gate(text, accepted)

    def test_portable_contract(self):
        current = matrix(None, "standard")
        for marker in [PORTABLE_UPLOAD, " && matrix.standard != true", "-portable", "./dist/*.zip"]:
            with self.subTest(upload_marker=marker):
                self.check_gate(current.replace(marker, ""), False)
        self.check_gate(current.replace(" && matrix.arch", " && matrix.compatible == true && matrix.arch", 1), False)
        self.check_gate(current, False, packager=PACKAGER.replace("(arch ==", "(compatible && arch ==", 1))
        self.check_gate(current + PORTABLE_UPLOAD, False)
        for marker in [" && !standard", "if (makePortable)", "-portable.zip"]:
            with self.subTest(package_marker=marker):
                self.check_gate(current, False, packager=PACKAGER.replace(marker, ""))

    def test_patch_series_manifest_matches_patch_files(self):
        patch_files = sorted((REPO_ROOT / "patches").glob("*.patch"))
        self.assertEqual(len(patch_files), 5)

        script_text = SCRIPT.read_text(encoding="utf-8")
        subjects_block = script_text.split("PATCH_SUBJECTS=(\n", 1)[1].split("\n)", 1)[0]
        manifest_subjects = re.findall(r'^\s*"([^"]+)"\s*$', subjects_block, flags=re.MULTILINE)
        self.assertEqual(len(manifest_subjects), len(patch_files))

        actual_subjects = []
        for patch_file in patch_files:
            raw = patch_file.read_bytes()
            self.assertNotIn(b"\r\n", raw, f"CRLF line endings found in {patch_file.name}")
            header = raw.decode("utf-8").split("\n---\n", 1)[0]
            lines = header.splitlines()
            subject_parts = []
            in_subject = False
            for line in lines:
                if line.startswith("Subject: "):
                    in_subject = True
                    subject_parts.append(re.sub(r"^Subject:\s*\[PATCH[^\]]*\]\s*", "", line))
                elif in_subject and line.startswith(" "):
                    subject_parts.append(line.lstrip(" "))
                elif in_subject:
                    break
            actual_subjects.append(" ".join(subject_parts))
        self.assertEqual(actual_subjects, manifest_subjects)


if __name__ == "__main__":
    unittest.main()
