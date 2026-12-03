"""Behavioral contracts for release assets, app link patching, Android dual-mode signing, and macOS 3-state signing."""
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = Path(os.environ.get(
    "ASSET_VALIDATOR", REPO_ROOT / "scripts/validate-release-assets.sh"
)).resolve()
PATCH_LINKS = (REPO_ROOT / "scripts/patch-app-links.sh").resolve()
SIGN_ANDROID = (REPO_ROOT / "scripts/sign-android.sh").resolve()
SIGN_MACOS = (REPO_ROOT / "scripts/sign-notarize-macos.sh").resolve()
CERT_SHA256 = "9c678ed6d30df7236f2f6cca33aa731607659629c137b0e7c2721edf762a5077"

SUFFIXES = (
    "android-arm64-v8a.apk", "android-armeabi-v7a.apk",
    "android-universal.apk", "android-x86_64.apk",
    "windows-amd64-setup.exe", "windows-arm64-setup.exe",
    "windows-amd64-compatible-setup.exe", "windows-amd64-compatible-portable.zip",
    "windows-amd64-portable.zip",
    "macos-arm64.dmg", "macos-amd64.dmg",
    "linux-amd64.AppImage", "linux-amd64.deb", "linux-amd64.rpm",
    "linux-arm64.deb", "linux-amd64-compatible.AppImage",
    "linux-amd64-compatible.deb", "linux-amd64-compatible.rpm",
    "android-standard-arm64-v8a.apk", "android-standard-armeabi-v7a.apk",
    "android-standard-universal.apk", "android-standard-x86_64.apk",
    "windows-amd64-standard-setup.exe", "windows-arm64-standard-setup.exe",
    "windows-amd64-compatible-standard-setup.exe",
    "macos-arm64-standard.dmg", "macos-amd64-standard.dmg",
    "linux-amd64-standard.AppImage", "linux-amd64-standard.deb", "linux-amd64-standard.rpm",
    "linux-arm64-standard.deb", "linux-amd64-compatible-standard.AppImage",
    "linux-amd64-compatible-standard.deb", "linux-amd64-compatible-standard.rpm",
)


def resolve_bash() -> str:
    if os.name == "nt":
        # Prefer Git/MSYS bash over the Windows System32 WSL stub when running locally on Windows.
        for candidate in (
            Path.home() / "scoop/shims/bash.exe",
            Path("C:/Program Files/Git/bin/bash.exe"),
            Path("C:/Program Files/Git/usr/bin/bash.exe"),
        ):
            if candidate.is_file():
                return str(candidate)
    found = shutil.which("bash")
    if not found:
        raise RuntimeError("bash executable was not found")
    return found


BASH = resolve_bash()


def bash_path(path: Path | str) -> str:
    p = Path(path).resolve()
    if os.name == "nt":
        drive = p.drive.rstrip(":").lower()
        rest = p.as_posix().split(":/", 1)[-1]
        return f"/{drive}/{rest}" if drive else p.as_posix()
    return str(p)


def write_executable(path: Path, body: str) -> None:
    path.write_text("#!/usr/bin/env bash\nset -eu\n" + body, encoding="utf-8", newline="\n")
    path.chmod(0o755)


class ReleaseAssets(unittest.TestCase):
    def test_shell_scripts_have_executable_git_mode(self):
        git_dir = REPO_ROOT / ".git"
        if not git_dir.exists():
            return
        out = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "ls-files", "-s", "scripts/*.sh"],
            text=True, encoding="utf-8",
        )
        rows = [line.split() for line in out.strip().splitlines() if line.strip()]
        self.assertGreaterEqual(len(rows), 6)
        for row in rows:
            self.assertEqual(row[0], "100755", f"Expected 100755 executable git mode for {row[-1]}, got {row[0]}")

    def test_upstream_release_contract(self):
        extra_names = [
            "Bettbox-1.20.3-macos-amd64-compatible.dmg",
            "Bettbox-1.19.4-macos-arm64.dmg",
            "Bettbox-1.20.3-windows-amd64-compatible-standard-portable.zip",
            "Bettbox-1.20.3-windows-amd64-standard-portable.zip",
            "Bettbox-1.20.3-windows-arm64-portable.zip",
            "Bettbox-1.20.3-android-arm64-v8a-standard.apk",
            "Bettbox-1.20.3-linux-amd64-standard-compatible.rpm",
            "raw-macos-payload.tar.gz",
            ".unexpected",
        ]
        if os.name != "nt":
            extra_names.append("unexpected\nasset")

        cases = [("complete", None)]
        cases += [("missing", suffix) for suffix in SUFFIXES]
        cases += [("empty", SUFFIXES[0])]
        if os.name != "nt":
            cases += [("symlink", SUFFIXES[0])]
        cases += [("extra", name) for name in extra_names]
        cases += [("wrong_version", None)]

        for operation, value in cases:
            with self.subTest(operation=operation, value=value), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                for suffix in SUFFIXES:
                    (root / f"Bettbox-1.20.3-{suffix}").write_bytes(b"artifact fixture\n")
                if operation in ("missing", "empty", "symlink"):
                    target = root / f"Bettbox-1.20.3-{value}"
                    if operation == "empty":
                        target.write_bytes(b"")
                    else:
                        target.unlink()
                        if operation == "symlink":
                            target.symlink_to(root / "Bettbox-1.20.3-macos-arm64.dmg")
                elif operation == "extra":
                    (root / value).write_bytes(b"unreviewed artifact\n")
                version = "v1.19.4" if operation == "wrong_version" else "v1.20.3"
                result = subprocess.run(
                    [BASH, bash_path(VALIDATOR), bash_path(root), version],
                    capture_output=True, text=True, timeout=15,
                )
                if operation == "complete":
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                else:
                    self.assertNotEqual(result.returncode, 0, operation)


class PatchAppLinks(unittest.TestCase):
    def test_rewrites_repository_constant_and_about_url_to_lovitus_bettbox(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            constant = root / "lib/common/constant.dart"
            about = root / "lib/views/about.dart"
            constant.parent.mkdir(parents=True)
            about.parent.mkdir(parents=True)
            constant.write_text("const repository = 'appshubcc/Bettbox';\n", encoding="utf-8")
            about.write_text("onTap: () => openUrl('https://github.com/appshubcc/Bettbox'),\n", encoding="utf-8")

            res = subprocess.run(
                [BASH, bash_path(PATCH_LINKS), bash_path(root)],
                capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(constant.read_bytes(), b"const repository = 'lovitus/Bettbox';\n")
            self.assertNotIn(b"\r\n", about.read_bytes())
            self.assertIn("https://github.com/lovitus/Bettbox", about.read_text(encoding="utf-8"))

            # Re-running on an already-patched tree must fail because upstream marker count == 0.
            res_repeat = subprocess.run(
                [BASH, bash_path(PATCH_LINKS), bash_path(root)],
                capture_output=True, text=True, timeout=15,
            )
            self.assertNotEqual(res_repeat.returncode, 0)


class AndroidSigning(unittest.TestCase):
    def _create_fixture(self, root: Path):
        tools = root / "build-tools/36.0.0"
        tools.mkdir(parents=True)
        write_executable(
            tools / "zipalign",
            'case "$1" in -f) cp "$4" "$5" ;; -c) test -s "$4" ;; esac\n',
        )
        write_executable(
            tools / "apksigner",
            (
                'if [ "$1" = verify ]; then\n'
                '  apk_arg="${!#}"\n'
                '  if [ "$2" = "--print-certs" ]; then\n'
                '    basename "$apk_arg" >> "$VERIFY_LOG"\n'
                f'    echo "Signer #1 certificate SHA-256 digest: {CERT_SHA256}"\n'
                '  fi\n'
                '  exit 0\n'
                'fi\n'
                'ks_type="auto"\n'
                'while [ $# -gt 0 ]; do\n'
                '  case "$1" in\n'
                '    --ks-type) ks_type="$2"; shift 2 ;;\n'
                '    --out) out="$2"; in_apk="$3"; break ;;\n'
                '    *) shift ;;\n'
                '  esac\n'
                'done\n'
                'echo "$ks_type" >> "$KS_TYPE_LOG"\n'
                'cp "$in_apk" "$out"\n'
                'echo "sidecar" > "$out.idsig"\n'
            ),
        )
        raw = root / "raw"
        names = [f"Bettbox-1.20.3-{s}" for s in SUFFIXES if s.endswith(".apk")]
        for i, name in enumerate(names):
            artifact = raw / str(i)
            artifact.mkdir(parents=True)
            (artifact / name).write_text(name, encoding="utf-8")
        return raw, names

    def test_dual_mode_signing_and_failure_guards(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            raw, names = self._create_fixture(root)
            keystore_b64 = base64.b64encode(b"mock-jks-bytes").decode("ascii")
            pr662_json = json.dumps({
                "pkcs12": base64.b64encode(b"mock-pkcs12-bytes").decode("ascii"),
                "password": "mock-password",
            })

            base_env = dict(
                os.environ,
                ANDROID_SDK_ROOT=bash_path(root),
                RUNNER_TEMP=bash_path(root),
            )
            for k in ("ANDROID_HOME", "KEYSTORE_BASE64", "ANDROID_KEY_ALIAS", "ANDROID_STORE_PASSWORD",
                      "ANDROID_KEY_PASSWORD", "PR662_ANDROID_SIGNING", "EXPECTED_ANDROID_CERT_SHA256"):
                base_env.pop(k, None)

            # 0. Fail-closed when neither ANDROID_SDK_ROOT nor ANDROID_HOME is set, or build-tools is absent.
            env_no_sdk = dict(base_env)
            env_no_sdk.pop("ANDROID_SDK_ROOT", None)
            res_no_sdk = subprocess.run(
                [BASH, bash_path(SIGN_ANDROID), bash_path(raw), bash_path(root / "out-nosdk"), "v1.20.3"],
                env=env_no_sdk, capture_output=True, text=True, timeout=15,
            )
            self.assertNotEqual(res_no_sdk.returncode, 0)
            self.assertIn("ANDROID_SDK_ROOT or ANDROID_HOME is required", res_no_sdk.stderr)

            empty_sdk = root / "empty-sdk"
            empty_sdk.mkdir()
            res_no_bt = subprocess.run(
                [BASH, bash_path(SIGN_ANDROID), bash_path(raw), bash_path(root / "out-nobt"), "v1.20.3"],
                env=dict(env_no_sdk, ANDROID_HOME=bash_path(empty_sdk)),
                capture_output=True, text=True, timeout=15,
            )
            self.assertNotEqual(res_no_bt.returncode, 0)
            self.assertIn("zipalign was not found", res_no_bt.stderr)

            # 1. Fail-closed when neither secret set is configured.
            res_none = subprocess.run(
                [BASH, bash_path(SIGN_ANDROID), bash_path(raw), bash_path(root / "out-none"), "v1.20.3"],
                env=base_env, capture_output=True, text=True, timeout=15,
            )
            self.assertNotEqual(res_none.returncode, 0)
            self.assertIn("Android signing secret is required", res_none.stderr)

            # 2. Fail-closed when KEYSTORE is set without passwords/alias.
            res_partial = subprocess.run(
                [BASH, bash_path(SIGN_ANDROID), bash_path(raw), bash_path(root / "out-partial"), "v1.20.3"],
                env=dict(base_env, KEYSTORE_BASE64=keystore_b64),
                capture_output=True, text=True, timeout=15,
            )
            self.assertNotEqual(res_partial.returncode, 0)

            # 3. Mode 1 (KEYSTORE_BASE64) signs all 8 APKs, strips .idsig sidecars, and emits provenance outputs.
            out_mode1 = root / "signed-mode1"
            verify_log1 = root / "verify1.log"
            type_log1 = root / "type1.log"
            gh_out1 = root / "gh-out1.txt"
            env_mode1 = dict(
                base_env,
                KEYSTORE_BASE64=keystore_b64,
                ANDROID_KEY_ALIAS="upload",
                ANDROID_STORE_PASSWORD="pw1",
                ANDROID_KEY_PASSWORD="pw2",
                EXPECTED_ANDROID_CERT_SHA256=CERT_SHA256,
                VERIFY_LOG=bash_path(verify_log1),
                KS_TYPE_LOG=bash_path(type_log1),
                GITHUB_OUTPUT=bash_path(gh_out1),
            )
            res_mode1 = subprocess.run(
                [BASH, bash_path(SIGN_ANDROID), bash_path(raw), bash_path(out_mode1), "v1.20.3"],
                env=env_mode1, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(res_mode1.returncode, 0, res_mode1.stderr)
            self.assertCountEqual([p.name for p in out_mode1.iterdir()], names)
            self.assertCountEqual(verify_log1.read_text(encoding="utf-8").splitlines(), names)
            self.assertEqual(set(type_log1.read_text(encoding="utf-8").splitlines()), {"auto"})
            self.assertIn("signing_mode=repository-owned keystore (KEYSTORE)", gh_out1.read_text(encoding="utf-8"))
            self.assertIn(f"cert_sha256={CERT_SHA256}", gh_out1.read_text(encoding="utf-8"))

            # 4. Mode 2 (PR662_ANDROID_SIGNING JSON PKCS#12 + ANDROID_HOME fallback) signs all 8 APKs.
            out_mode2 = root / "signed-mode2"
            verify_log2 = root / "verify2.log"
            type_log2 = root / "type2.log"
            gh_out2 = root / "gh-out2.txt"
            env_mode2 = dict(
                env_no_sdk,
                ANDROID_HOME=bash_path(root),
                PR662_ANDROID_SIGNING=pr662_json,
                EXPECTED_ANDROID_CERT_SHA256=CERT_SHA256,
                VERIFY_LOG=bash_path(verify_log2),
                KS_TYPE_LOG=bash_path(type_log2),
                GITHUB_OUTPUT=bash_path(gh_out2),
            )
            res_mode2 = subprocess.run(
                [BASH, bash_path(SIGN_ANDROID), bash_path(raw), bash_path(out_mode2), "v1.20.3"],
                env=env_mode2, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(res_mode2.returncode, 0, res_mode2.stderr)
            self.assertCountEqual([p.name for p in out_mode2.iterdir()], names)
            self.assertCountEqual(verify_log2.read_text(encoding="utf-8").splitlines(), names)
            self.assertEqual(set(type_log2.read_text(encoding="utf-8").splitlines()), {"PKCS12"})
            self.assertIn("PR662_ANDROID_SIGNING", gh_out2.read_text(encoding="utf-8"))

            # 5. Certificate pin mismatch aborts cleanly.
            res_mismatch = subprocess.run(
                [BASH, bash_path(SIGN_ANDROID), bash_path(raw), bash_path(root / "out-badcert"), "v1.20.3"],
                env=dict(env_mode2, EXPECTED_ANDROID_CERT_SHA256="0" * 64),
                capture_output=True, text=True, timeout=15,
            )
            self.assertNotEqual(res_mismatch.returncode, 0)

            # 6. Duplicate/missing APK input aborts before touching signing tools.
            verify_log_dup = root / "verify-dup.log"
            target = raw / "0" / names[0]
            duplicate = raw / "0" / names[-1]
            target.rename(duplicate)
            res_dup = subprocess.run(
                [BASH, bash_path(SIGN_ANDROID), bash_path(raw), bash_path(root / "out-dup"), "v1.20.3"],
                env=dict(env_mode2, VERIFY_LOG=bash_path(verify_log_dup)),
                capture_output=True, text=True, timeout=15,
            )
            self.assertNotEqual(res_dup.returncode, 0)
            self.assertFalse(verify_log_dup.exists())


class MacOSSigning(unittest.TestCase):
    def _create_payload(self, root: Path, dmg_name: str = "Bettbox-1.20.3-macos-arm64-standard.dmg") -> Path:
        stage = root / "stage"
        app = stage / "Bettbox.app/Contents/MacOS"
        helpers_dir = stage / "Bettbox.app/Contents/Resources/LaunchAtLogin_LaunchAtLogin.bundle/Contents/Resources"
        app.mkdir(parents=True)
        helpers_dir.mkdir(parents=True)
        (app / "Bettbox").write_text("macho-binary", encoding="utf-8")
        for zname in ("LaunchAtLoginHelper.zip", "LaunchAtLoginHelper-with-runtime.zip"):
            (helpers_dir / zname).write_bytes(b"mock-helper-zip")
        (stage / "macos-dmg-name.txt").write_text(f"{dmg_name}\n", encoding="utf-8", newline="\n")

        payload_dir = root / "raw-macos"
        payload_dir.mkdir(parents=True)
        with tarfile.open(payload_dir / "macos-payload.tar.gz", "w:gz") as tf:
            tf.add(stage / "Bettbox.app", arcname="Bettbox.app")
            tf.add(stage / "macos-dmg-name.txt", arcname="macos-dmg-name.txt")
        return payload_dir

    def test_rejects_partial_secrets_and_supports_adhoc_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dmg_name = "Bettbox-1.20.3-macos-arm64-standard.dmg"
            payload_dir = self._create_payload(root, dmg_name)

            mock_bin = root / "mock-bin"
            mock_bin.mkdir()
            write_executable(
                mock_bin / "ditto",
                (
                    'if [ "$1" = "-x" ]; then\n'
                    '  mkdir -p "$4/LaunchAtLoginHelper.app/Contents/MacOS"\n'
                    '  echo "helper" > "$4/LaunchAtLoginHelper.app/Contents/MacOS/LaunchAtLoginHelper"\n'
                    'elif [ "$1" = "-c" ]; then\n'
                    '  echo "repacked" > "$5"\n'
                    'else\n'
                    '  mkdir -p "$2"\n'
                    '  cp -r "$1"/* "$2"/\n'
                    'fi\n'
                ),
            )
            write_executable(
                mock_bin / "file",
                'case "$2" in *Bettbox|*LaunchAtLoginHelper) echo "Mach-O 64-bit executable arm64" ;; *) echo "data" ;; esac\n',
            )
            write_executable(
                mock_bin / "codesign",
                (
                    'if [ "$1" = "-d" ]; then\n'
                    '  echo "warning: speculative stderr noise from codesign -d" >&2\n'
                    '  exit 0\n'
                    'fi\n'
                    'echo "$*" >> "$CODESIGN_LOG"\n'
                ),
            )
            write_executable(
                mock_bin / "hdiutil",
                (
                    'case "$1" in\n'
                    '  create)\n'
                    '    out="${!#}"\n'
                    '    echo "dmg-bytes" > "$out"\n'
                    '    ;;\n'
                    '  attach)\n'
                    '    while [ $# -gt 0 ]; do\n'
                    '      case "$1" in\n'
                    '        -mountpoint) mp="$2"; shift 2 ;;\n'
                    '        *) shift ;;\n'
                    '      esac\n'
                    '    done\n'
                    '    mkdir -p "$mp/Bettbox.app"\n'
                    '    ;;\n'
                    '  detach)\n'
                    '    exit 0\n'
                    '    ;;\n'
                    'esac\n'
                ),
            )
            write_executable(
                mock_bin / "xcrun",
                'echo "UNEXPECTED_XCRUN" >> "$CODESIGN_LOG"; exit 1\n',
            )
            if os.name == "nt":
                # MSYS ln -s copies the target when native symlinks are off, requiring /Applications to exist.
                write_executable(
                    mock_bin / "ln",
                    'touch "${!#}"\n',
                )

            base_env = dict(os.environ, RUNNER_TEMP=bash_path(root))
            for k in (
                "MACOS_CERTIFICATE_P12", "MACOS_CERTIFICATE_PASSWORD", "MACOS_SIGN_IDENTITY",
                "APP_STORE_CONNECT_API_KEY_P8", "APP_STORE_CONNECT_KEY_ID", "APP_STORE_CONNECT_ISSUER_ID",
            ):
                base_env.pop(k, None)
            # Prepend mock_bin cleanly inside bash via MOCK_BIN so Windows Python PATH conversion cannot interfere.
            base_env["MOCK_BIN"] = bash_path(mock_bin)

            # 1. Partial secrets (e.g. 2 of 6) MUST fail-closed immediately.
            res_partial = subprocess.run(
                [BASH, "-c", 'export PATH="$MOCK_BIN:$PATH"; exec "$0" "$@"',
                 bash_path(SIGN_MACOS), bash_path(payload_dir), bash_path(root / "out-partial"), dmg_name],
                env=dict(base_env, MACOS_CERTIFICATE_P12="abc", MACOS_SIGN_IDENTITY="Developer ID"),
                capture_output=True, text=True, timeout=15,
            )
            self.assertNotEqual(res_partial.returncode, 0)
            self.assertIn("partial macOS signing secrets configured (2/6)", res_partial.stderr)

            # 2. Zero secrets -> verified ad-hoc DMG fallback without calling notarytool/xcrun.
            codesign_log = root / "codesign.log"
            gh_out = root / "gh-macos-out.txt"
            out_adhoc = root / "signed-macos"
            res_adhoc = subprocess.run(
                [BASH, "-c", 'export PATH="$MOCK_BIN:$PATH"; exec "$0" "$@"',
                 bash_path(SIGN_MACOS), bash_path(payload_dir), bash_path(out_adhoc), dmg_name],
                env=dict(base_env, CODESIGN_LOG=bash_path(codesign_log), GITHUB_OUTPUT=bash_path(gh_out)),
                capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(res_adhoc.returncode, 0, res_adhoc.stderr)
            self.assertTrue((out_adhoc / dmg_name).is_file())
            log_text = codesign_log.read_text(encoding="utf-8")
            self.assertIn("--sign -", log_text)
            self.assertNotIn("UNEXPECTED_XCRUN", log_text)
            gh_text = gh_out.read_text(encoding="utf-8")
            self.assertIn("signing_mode=adhoc", gh_text)
            self.assertIn("notarized=false", gh_text)
            self.assertIn("signing_status=unsigned (ad-hoc bundle signature; not notarized)", gh_text)


if __name__ == "__main__":
    unittest.main()
