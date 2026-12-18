#!/usr/bin/env bash
# Construit sparkslyse-rootfs.tar.gz pour `wsl --import`.
# Usage : wsl/build-rootfs.sh [dossier de sortie]   (podman ou docker)
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
out="${1:-$here/dist}"
engine="$(command -v podman || command -v docker)"
tag="sparkslyse-rootfs:build"

mkdir -p "$out"
"$engine" build --platform linux/amd64 -t "$tag" -f "$here/Containerfile" "$here"
id="$("$engine" create --platform linux/amd64 "$tag" /bin/true)"
trap '"$engine" rm -f "$id" >/dev/null' EXIT
"$engine" export "$id" | gzip -6 > "$out/sparkslyse-rootfs.tar.gz"
sha256sum "$out/sparkslyse-rootfs.tar.gz" | tee "$out/sparkslyse-rootfs.tar.gz.sha256"
du -h "$out/sparkslyse-rootfs.tar.gz"
