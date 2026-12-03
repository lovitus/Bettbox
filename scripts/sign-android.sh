#!/usr/bin/env bash
set -euo pipefail

usage='usage: sign-android.sh INPUT_DIR OUTPUT_DIR RELEASE_TAG'
input_dir="${1:?$usage}"
output_dir="${2:?$usage}"
release_tag="${3:?$usage}"
[[ "$release_tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo 'invalid stable release tag' >&2; exit 1; }

sdk_root="${ANDROID_SDK_ROOT:-${ANDROID_HOME:-}}"
: "${sdk_root:?ANDROID_SDK_ROOT or ANDROID_HOME is required}"
: "${RUNNER_TEMP:?RUNNER_TEMP is required}"

py_cmd="$(command -v python3 || command -v python)"
[[ -n "$py_cmd" ]] || { echo 'python3 or python is required' >&2; exit 1; }

verified_build_tools_version="${ANDROID_BUILD_TOOLS_VERSION:-36.0.0}"
build_tools="$sdk_root/build-tools/$verified_build_tools_version"
if [[ ! -x "$build_tools/apksigner" || ! -x "$build_tools/zipalign" ]]; then
  if [[ -x "$sdk_root/cmdline-tools/latest/bin/sdkmanager" ]]; then
    yes | "$sdk_root/cmdline-tools/latest/bin/sdkmanager" "build-tools;${verified_build_tools_version}" >/dev/null 2>&1 || true
  fi
fi
if [[ ! -x "$build_tools/apksigner" && -d "$sdk_root/build-tools" ]]; then
  build_tools="$(find "$sdk_root/build-tools" -mindepth 1 -maxdepth 1 -type d | sort -V | tail -n 1)"
fi
zipalign="$build_tools/zipalign"
apksigner="$build_tools/apksigner"
[[ -x "$zipalign" ]] || { echo 'zipalign was not found' >&2; exit 1; }
[[ -x "$apksigner" ]] || { echo 'apksigner was not found' >&2; exit 1; }

# Keep artifact subdirectories separate so duplicate names cannot be overwritten
# during download. Validate the entire input set before touching signing secrets.
shopt -s globstar nullglob dotglob
apks=("$input_dir"/**/*.apk)
[[ ${#apks[@]} == 8 ]] || { echo "expected eight input APKs, found ${#apks[@]}" >&2; exit 1; }
inputs=()
for edition in '' '-standard'; do
  for abi in arm64-v8a x86_64 armeabi-v7a universal; do
    filename="Bettbox-${release_tag#v}-android$edition-$abi.apk"
    matches=("$input_dir"/**/"$filename")
    if [[ ${#matches[@]} != 1 || ! -f "${matches[0]:-}" || -L "${matches[0]:-}" || ! -s "${matches[0]:-}" ]]; then
      echo "expected exactly one nonempty regular input: $filename" >&2
      exit 1
    fi
    inputs+=("${matches[0]}")
  done
done

umask 077
mkdir -p "$output_dir"
work_dir="$(mktemp -d "$RUNNER_TEMP/bettbox-android-sign.XXXXXX")"
trap 'rm -rf "$work_dir"' EXIT

ks_type_args=()
if [[ -n "${KEYSTORE_BASE64:-}" ]]; then
  if [[ -z "${ANDROID_KEY_ALIAS:-}" || -z "${ANDROID_STORE_PASSWORD:-}" || -z "${ANDROID_KEY_PASSWORD:-}" ]]; then
    echo 'KEYSTORE is set, so KEY_ALIAS, STORE_PASSWORD, and KEY_PASSWORD are all required' >&2
    exit 1
  fi
  keystore="$work_dir/release.keystore"
  "$py_cmd" - "$keystore" <<'PY'
import base64
import os
from pathlib import Path
import re
import sys

raw = re.sub(r"\s+", "", os.environ["KEYSTORE_BASE64"])
data = base64.b64decode(raw, validate=True)
if not data:
    raise SystemExit("decoded KEYSTORE is empty")
target = Path(sys.argv[1])
target.write_bytes(data)
PY
  chmod 600 "$keystore"
  unset KEYSTORE_BASE64
  unset PR662_ANDROID_SIGNING
  export ANDROID_STORE_PASSWORD ANDROID_KEY_PASSWORD
  signing_mode='repository-owned keystore (KEYSTORE)'
elif [[ -n "${PR662_ANDROID_SIGNING:-}" ]]; then
  keystore="$work_dir/release.p12"
  meta_file="$work_dir/pkcs12-meta.sh"
  "$py_cmd" - "$keystore" "$meta_file" <<'PY'
import base64
import json
import os
from pathlib import Path
import re
import shlex
import sys

bundle = json.loads(os.environ["PR662_ANDROID_SIGNING"])
if not isinstance(bundle, dict):
    raise SystemExit("PR662_ANDROID_SIGNING must be a JSON object")

pkcs12_b64 = bundle.get("pkcs12")
password = bundle.get("password")
key_password = bundle.get("key_password") or password
alias = bundle.get("alias") or "test"

for field_name, val in (
    ("pkcs12", pkcs12_b64),
    ("password", password),
    ("key_password", key_password),
    ("alias", alias),
):
    if not isinstance(val, str) or not val.strip():
        raise SystemExit(f"PR662_ANDROID_SIGNING field {field_name!r} must be a nonempty string")

data = base64.b64decode(re.sub(r"\s+", "", pkcs12_b64), validate=True)
if not data:
    raise SystemExit("decoded PKCS#12 keystore is empty")

Path(sys.argv[1]).write_bytes(data)
Path(sys.argv[2]).write_text(
    f"ANDROID_KEY_ALIAS={shlex.quote(alias)}\n"
    f"ANDROID_STORE_PASSWORD={shlex.quote(password)}\n"
    f"ANDROID_KEY_PASSWORD={shlex.quote(key_password)}\n",
    encoding="utf-8",
)
PY
  chmod 600 "$keystore" "$meta_file"
  # shellcheck disable=SC1090
  source "$meta_file"
  rm -f "$meta_file"
  unset PR662_ANDROID_SIGNING
  export ANDROID_STORE_PASSWORD ANDROID_KEY_PASSWORD
  ks_type_args=(--ks-type PKCS12)
  signing_mode='repository-owned PKCS#12 keystore (PR662_ANDROID_SIGNING)'
else
  echo 'Android signing secret is required: configure KEYSTORE (+ KEY_ALIAS, STORE_PASSWORD, KEY_PASSWORD) or PR662_ANDROID_SIGNING' >&2
  exit 1
fi

expected_digest="$(printf '%s' "${EXPECTED_ANDROID_CERT_SHA256:-}" | tr 'A-F' 'a-f')"
if [[ -n "$expected_digest" && ! "$expected_digest" =~ ^[0-9a-f]{64}$ ]]; then
  echo 'EXPECTED_ANDROID_CERT_SHA256 must be a 64-character hex SHA-256 digest' >&2
  exit 1
fi

recorded_digest=""
for input in "${inputs[@]}"; do
  filename="${input##*/}"
  aligned="$work_dir/$filename"
  output="$output_dir/$filename"
  cert_report="$work_dir/$filename.certs"

  "$zipalign" -f -p 4 "$input" "$aligned"
  "$apksigner" sign \
    --ks "$keystore" \
    "${ks_type_args[@]}" \
    --ks-key-alias "$ANDROID_KEY_ALIAS" \
    --ks-pass env:ANDROID_STORE_PASSWORD \
    --key-pass env:ANDROID_KEY_PASSWORD \
    --v4-signing-enabled false \
    --out "$output" \
    "$aligned"
  rm -f "$output.idsig"
  "$apksigner" verify --verbose "$output"
  "$apksigner" verify --print-certs "$output" | tee "$cert_report"
  digest="$(sed -n 's/^Signer.* certificate SHA-256 digest: //p' "$cert_report" | head -n 1 | tr -d '[:space:]' | tr 'A-F' 'a-f')"
  [[ "$digest" =~ ^[0-9a-f]{64}$ ]] || {
    echo "failed to read Signer SHA-256 digest for $filename:" >&2
    cat "$cert_report" >&2
    exit 1
  }
  if [[ -z "$recorded_digest" ]]; then
    recorded_digest="$digest"
  elif [[ "$digest" != "$recorded_digest" ]]; then
    echo "signer certificate mismatch across APKs: $digest != $recorded_digest" >&2
    exit 1
  fi
  if [[ -n "$expected_digest" && "$digest" != "$expected_digest" ]]; then
    echo "signer certificate SHA-256 ($digest) does not match EXPECTED_ANDROID_CERT_SHA256 ($expected_digest)" >&2
    exit 1
  fi
  "$zipalign" -c -v 4 "$output" >/dev/null
done

outputs=("$output_dir"/*.apk)
all_entries=("$output_dir"/*)
[[ ${#outputs[@]} == 8 && ${#all_entries[@]} == 8 ]] || {
  echo "expected eight signed APKs and no extra files, found ${#outputs[@]} APKs / ${#all_entries[@]} entries" >&2
  exit 1
}

if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  {
    echo "signing_mode=$signing_mode"
    echo "cert_sha256=$recorded_digest"
  } >> "$GITHUB_OUTPUT"
fi
