#!/bin/bash
# Ambar raporları: bash scripts/rapor.sh          (son aktarılan veriyle)
#                  bash scripts/rapor.sh aktar    (önce ambarı günceller)
#                  bash scripts/rapor.sh ornek    (ayrı kullanıcıda, uydurma 60 aksamayla)
cd "$(dirname "$0")/.." || exit 1
source scripts/ortam.sh
exec backend/.venv/bin/python -m app.rapor "$@"
