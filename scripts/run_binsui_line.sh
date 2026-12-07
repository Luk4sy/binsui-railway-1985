#!/bin/sh
# Rebuild the full line using the project environments and the cached source snapshots.
set -eu
cd "$(dirname "$0")/.."
.venv/bin/python scripts/fetch_binsui_places.py
.venv/bin/python scripts/fetch_gaolingzi_rails.py
.venv/bin/python scripts/extract_binsui_tracks.py
.venv/bin/python scripts/prepare_binsui_candidates.py
tmp/mgeo-venv/bin/python scripts/rank_kaidao_candidates.py mgeo --output-dir outputs/full_line_matching
tmp/qwen-ranker-venv/bin/python scripts/rank_kaidao_candidates.py qwen --output-dir outputs/full_line_matching
.venv/bin/python scripts/check_binsui_line.py
.venv/bin/python scripts/evaluate_station_choices.py
.venv/bin/python scripts/build_line_overview.py
