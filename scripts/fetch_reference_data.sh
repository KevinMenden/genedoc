#!/usr/bin/env bash
# Download HPO reference files into data/reference (about 80 MB).
set -euo pipefail
DEST="${1:-$(dirname "$0")/../data/reference}"
mkdir -p "$DEST"
BASE=https://github.com/obophenotype/human-phenotype-ontology/releases/latest/download
for f in hp.json genes_to_phenotype.txt phenotype.hpoa; do
  echo "Downloading $f"
  curl -fsSL -o "$DEST/$f" "$BASE/$f"
done
echo "Downloading German HPO labels"
curl -fsSL -o "$DEST/hp-de.babelon.tsv" \
  https://raw.githubusercontent.com/obophenotype/hpo-translations/main/babelon/hp-de.babelon.tsv
echo "Done: $DEST"
