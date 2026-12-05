#!/usr/bin/env bash
# Copy the memory-chain plugin into the Hermes user plugin dir ($HERMES_HOME/plugins/memory-chain).
# It still has to be enabled (plugins.enabled in config.yaml) and needs the core seam applied (core-seam/).
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
dest="${HERMES_HOME:-$HOME/.hermes}/plugins/memory-chain"
mkdir -p "$(dirname "$dest")"
rm -rf "$dest"
cp -R "$here/memory-chain" "$dest"
find "$dest" -name __pycache__ -type d -prune -exec rm -rf {} +
echo "installed to $dest"
echo "next: add 'memory-chain' under plugins.enabled in ${HERMES_HOME:-$HOME/.hermes}/config.yaml"
