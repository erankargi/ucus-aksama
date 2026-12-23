# Oracle'ı açar ve bağlantı bilgilerini yükler. Diğer betikler "source" ile kullanır.
source scripts/sifreler.sh
set -a; . ./.env; set +a
docker info > /dev/null 2>&1 || colima start --cpu 2 --memory 3 --disk 20 --vm-type vz > /dev/null 2>&1 || { echo "Colima açılmadı."; exit 1; }
if docker container inspect ucus-oracle > /dev/null 2>&1; then docker start ucus-oracle > /dev/null
else docker run -d --name ucus-oracle -p 127.0.0.1:1521:1521 --env-file .env -v ucus-oracle:/opt/oracle/oradata gvenzl/oracle-free:slim > /dev/null; fi
export PYTHONPATH=$PWD/backend
for _ in $(seq 1 60); do
  backend/.venv/bin/python -c "import oracledb;from app.veritabani import ayarlar;oracledb.connect(**ayarlar())" 2> /dev/null && hazir=1 && break
  sleep 2
done
[ -n "$hazir" ] || { echo "Oracle 2 dakikada açılmadı: docker logs ucus-oracle"; exit 1; }
