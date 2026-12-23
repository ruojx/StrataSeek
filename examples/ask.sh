#!/usr/bin/env bash
# 密钥从当前终端继承，避免将明文写入命令历史或仓库。
set -euo pipefail
cd "$(dirname "$0")/.."
export STRATASEEK_URL="${STRATASEEK_URL:-http://127.0.0.1:18000}"
: "${STRATASEEK_KEY:?请先签发密钥并导出 STRATASEEK_KEY，详见 README}"
uv run --no-sync python sdk/example.py "${1:-星港观测站门票多少钱}"
