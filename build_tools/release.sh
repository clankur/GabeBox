#!/usr/bin/env bash
# Build the redistributable GabeBox package from a layout made by
# build_tools/prepare_big_picture_library.py. Valve's files are removed, the
# rest is packed and signed, and the result is named for a GitHub Release.
# Upload both files to a release; .github/workflows/gabebox-release.yml then
# adds the framework dependencies, a single zip and SHA256SUMS.
set -euo pipefail
if (( $# != 2 )); then
    echo 'Usage: release.sh APPX_LAYOUT NEW_OUTPUT_DIR' >&2
    exit 2
fi
root=$(cd "$(dirname "$0")/.." && pwd)
layout=$(realpath "$1")
output=$2
[[ ! -e $output ]] || { echo "Use a new output directory: $output" >&2; exit 2; }
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

cd "$root"
python3 -m build_tools.package_release strip "$layout" "$work/layout"
bash build_tools/package.sh --layout "$work/layout" "$work/signed"
appx=("$work"/signed/*.appx)
cer=("$work"/signed/*.cer)
version=$(python3 -m build_tools.package_release version "${appx[0]}")
stem="GabeBox_${version}_x64"
mkdir -p "$output"
cp "${appx[0]}" "$output/$stem.appx"
cp "${cer[0]}" "$output/$stem.cer"
python3 -m build_tools.package_release check --titles "$output/$stem.appx"
(cd "$output" && shasum -a 256 "$stem.appx" "$stem.cer" > SHA256SUMS)
echo "Upload with: gh release create v$version --draft $output/$stem.appx $output/$stem.cer"
