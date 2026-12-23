#!/bin/bash
# Gerçek Gemini ile ölçüm: bash scripts/olc.sh   (yaklaşık 100 istek, ücretsiz sınır günde 500)
cd "$(dirname "$0")/.." || exit 1
GEMINI_API_KEY=${GEMINI_API_KEY:-$(security find-generic-password -a ucus-aksama -s ucus-gemini -w 2> /dev/null)}
[ -n "$GEMINI_API_KEY" ] || { echo "Gemini anahtarı yok. Anahtarı kopyalayıp basla.sh'i çalıştır."; exit 1; }
export GEMINI_API_KEY
source scripts/ortam.sh
exec backend/.venv/bin/python olcum/olc.py "$@"
