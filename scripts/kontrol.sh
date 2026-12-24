#!/bin/bash
# Bütün kontroller: bash scripts/kontrol.sh
cd "$(dirname "$0")/.." || exit 1
source scripts/ortam.sh
gunluk=$(mktemp -d)
bicim() { cd backend && .venv/bin/ruff format --check . && .venv/bin/ruff check -q . && .venv/bin/mypy; }
# Testler üç parça hâlinde, ayrı Oracle kullanıcılarında aynı anda çalışır; yeni dosya "testler" parçasına düşer
asistan() { cd backend && TEST_KULLANICI=ucus_test2 .venv/bin/pytest -q -p no:cacheprovider tests/test_asistan.py tests/test_api.py; }
ambar() { cd backend && TEST_KULLANICI=ucus_test3 .venv/bin/pytest -q -p no:cacheprovider tests/test_ambar.py tests/test_mcp.py tests/test_giris.py tests/test_bildirim.py; }
testler() { cd backend && .venv/bin/pytest -q --ignore=tests/test_asistan.py --ignore=tests/test_api.py --ignore=tests/test_ambar.py --ignore=tests/test_mcp.py --ignore=tests/test_giris.py --ignore=tests/test_bildirim.py; }
arayuz() { cd frontend && npm run -s lint && npm run -s build -- --logLevel warn; }
gizli() {
  if git ls-files -co --exclude-standard -z | xargs -0 grep -IlE 'AIza[0-9A-Za-z_-]{35}|AQ\.[0-9A-Za-z_-]{30,}|-----BEGIN [A-Z ]*PRIVATE KEY-----'; then
    echo "Yukarıdaki dosyalarda gizli anahtar var."; return 1
  fi
}
isler=(gizli bicim testler asistan ambar arayuz)
for i in "${isler[@]}"; do ($i > "$gunluk/$i" 2>&1; echo $? > "$gunluk/$i.kod") & done
wait
sonuc=0
for i in "${isler[@]}"; do
  if [ "$(cat "$gunluk/$i.kod")" = 0 ]; then echo "✓ $i $(tail -1 "$gunluk/$i")"; else echo "✗ $i"; tail -${SATIR:-60} "$gunluk/$i"; sonuc=1; fi
done
exit $sonuc
