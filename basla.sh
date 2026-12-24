#!/bin/bash
# Uygulamayı açar: bash basla.sh   (durdurmak için Ctrl + C)
# Panoda Gemini anahtarı varsa macOS Anahtar Zinciri'ne kaydeder; dosyaya yazmaz.
cd "$(dirname "$0")" || exit 1
PORT=${PORT:-8010}
paketler=$(cat backend/requirements*.txt)
if [ "$paketler" != "$(cat backend/.venv/kurulan.txt 2> /dev/null)" ]; then
  echo "Python paketleri kuruluyor…"
  python3 -m venv backend/.venv && backend/.venv/bin/pip install -q -r backend/requirements-dev.txt || exit 1
  echo "$paketler" > backend/.venv/kurulan.txt
fi
(cd frontend && { [ -d node_modules ] || npm ci --no-audit --no-fund --loglevel=error; } && npm run -s build -- --logLevel warn) || exit 1

if command -v security > /dev/null; then
  pano=$(pbpaste | tr -d '[:space:]')
  if [[ $pano =~ ^(AQ\.|AIza)[0-9A-Za-z_.-]{20,}$ ]]; then
    # Komut satırında görünmesin diye anahtar standart girdiden verilir.
    echo "add-generic-password -U -a ucus-aksama -s ucus-gemini -w $pano" | security -i && pbcopy < /dev/null && echo "Anahtar kaydedildi, pano temizlendi."
  fi
  unset pano
  GEMINI_API_KEY=${GEMINI_API_KEY:-$(security find-generic-password -a ucus-aksama -s ucus-gemini -w 2> /dev/null)}
fi
export GEMINI_API_KEY
[ -n "$GEMINI_API_KEY" ] && echo "Asistan bağlı." || echo "Gemini anahtarı yok: plan ve haklar çalışır, açıklamalar ve mesajlar yazılmaz."

source scripts/ortam.sh
unset ORACLE_PASSWORD TEST_USER_PASSWORD   # uygulamaya yönetici şifresi gitmez
cd backend || exit 1
.venv/bin/python -m app.kur || exit 1
.venv/bin/python -m app.veri 2> /dev/null
echo "Uygulama: http://localhost:$PORT   (sonra Oracle'ı kapatmak için: bash scripts/kapat.sh)"
echo "Deneme hesapları: veri/deneme_hesaplari.csv"
exec .venv/bin/uvicorn app.main:app --port "$PORT" --log-level warning
