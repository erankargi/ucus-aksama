#!/bin/bash
# Oracle'ı ve uygulamayı Docker'da birlikte açar: bash scripts/docker.sh   (durdurmak için Ctrl + C)
# Gereken tek şey Docker. Python ve Node.js kurulu olmasa da çalışır.
cd "$(dirname "$0")/.." || exit 1
source scripts/sifreler.sh
if [ -z "$GEMINI_API_KEY" ] && command -v security > /dev/null; then
  GEMINI_API_KEY=$(security find-generic-password -a ucus-aksama -s ucus-gemini -w 2> /dev/null)
fi
export GEMINI_API_KEY
echo "Açılınca adres: http://localhost:${PORT:-8010}   (ilk açılış birkaç dakika sürer)"
echo "Deneme hesapları: veri/deneme_hesaplari.csv"
exec docker compose up --build
