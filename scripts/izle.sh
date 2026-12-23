#!/bin/bash
# Yapay zekâ isteklerinin süresi, hatası, günlük sınırı ve geri çevrilen cevaplar: bash scripts/izle.sh
cd "$(dirname "$0")/.." || exit 1
source scripts/ortam.sh
exec backend/.venv/bin/python -m app.rapor izleme
