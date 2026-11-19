#!/usr/bin/env bash
# ハーネス：PYTHONPATH=src を付けて compileall と unittest discover を順に実行する（詳細設計 §11・§14）
# 終了コード：0 = すべて成功 / 0 以外 = どちらかが失敗
set -euo pipefail

cd "$(dirname "$0")/.."

export PYTHONPATH="src${PYTHONPATH:+:${PYTHONPATH}}"

python3 -m compileall -q src
python3 -m unittest discover -s tests
