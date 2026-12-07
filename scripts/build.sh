#!/usr/bin/env bash
# Build both language sites into ./site (same layout as GitHub Pages):
#   site/index.html        -> redirect to /guides/
#   site/guides/           -> English
#   site/pt/guides/        -> Portuguese
set -euo pipefail
cd "$(dirname "$0")/.."
ZENSICAL="${ZENSICAL:-zensical}"

# Images and CSS live only in docs/en; the PT site gets a build-time copy.
rm -rf docs/pt/assets
cp -r docs/en/assets docs/pt/assets

rm -rf site
"$ZENSICAL" build --clean -f zensical.toml
"$ZENSICAL" build --clean -f zensical.pt.toml
cp root/* site/
echo "Built: $(find site -name index.html | wc -l) pages"
