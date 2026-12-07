#!/usr/bin/env bash
# Render the maintained PlantUML architecture sources as scalable SVG assets.
# Usage: ./scripts/render_architecture_diagrams.sh [svg|png]
set -euo pipefail

format="${1:-svg}"
case "$format" in
  svg|png) ;;
  *)
    echo "Usage: $0 [svg|png]" >&2
    exit 2
    ;;
esac

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
architecture_dir="$repo_root/docs/architecture"
output_dir="$architecture_dir/rendered"

mkdir -p "$output_dir"

docker run --rm \
  --volume "$architecture_dir:/data" \
  --workdir /data \
  plantuml/plantuml:latest \
  "-t$format" \
  -o rendered \
  component_diagram.puml clinical_data_flow.puml

echo "Generated $format diagrams in $output_dir"
