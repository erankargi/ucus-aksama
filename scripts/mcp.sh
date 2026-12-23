#!/bin/bash
# MCP sunucusu. Claude bunu kendisi başlatır; standart çıktıya MCP iletisi dışında bir şey yazılmamalı.
cd "$(dirname "$0")/.." || exit 1
if [ -z "$GEMINI_API_KEY" ] && command -v security > /dev/null; then
  GEMINI_API_KEY=$(security find-generic-password -a ucus-aksama -s ucus-gemini -w 2> /dev/null)
fi
export GEMINI_API_KEY PYTHONPATH=$PWD/backend
[ -f .env ] || { echo "Önce uygulama bir kez açılmalı: bash basla.sh" >&2; exit 1; }
set -a; . ./.env; set +a
unset ORACLE_PASSWORD TEST_USER_PASSWORD
exec backend/.venv/bin/python -m app.mcp_sunucu
