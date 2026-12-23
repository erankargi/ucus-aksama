#!/bin/bash
# Kapsayıcının içinde çalışır: 20 oturum aynı anda, her biri 10 yolcu için koltuk ister.
# Kullanım: yaris.sh [koltuk_ayir | koltuk_ayir_korumasiz]
# 200 istek, 100 koltuk. Beklenen: tam 100 başarılı, hiçbir koltuk iki kez verilmemiş.
F="${1:-koltuk_ayir}"
B="$APP_USER/$APP_USER_PASSWORD@localhost/FREEPDB1"
for o in $(seq 0 19); do
  sqlplus -s "$B" <<SQL > "/tmp/yaris_$o.log" 2>&1 &
DECLARE k NUMBER;
BEGIN
  DBMS_SESSION.SLEEP(GREATEST(0, 3 - MOD(EXTRACT(SECOND FROM SYSTIMESTAMP), 3)));
  FOR i IN 1..10 LOOP
    k := $F('HV203', $o * 10 + i);
    IF k IS NOT NULL THEN INSERT INTO deneme_sonuc VALUES ($o * 10 + i, k); END IF;
    DBMS_SESSION.SLEEP(0.02);
    COMMIT;
  END LOOP;
END;
/
EXIT
SQL
done
wait
cat /tmp/yaris_*.log | grep -E "ORA-|PLS-" | sort | uniq -c
sqlplus -s "$B" <<'SQL'
SET HEADING OFF FEEDBACK OFF PAGESIZE 0
SELECT 'basarili istek: ' || COUNT(*) FROM deneme_sonuc;
SELECT 'iki kez verilen koltuk: ' || COUNT(*) FROM (SELECT koltuk_no FROM deneme_sonuc GROUP BY koltuk_no HAVING COUNT(*) > 1);
SELECT 'dolu koltuk: ' || COUNT(yolcu_id) || ' / ' || COUNT(*) FROM ucus_koltuk;
SELECT 'kayitla tutmayan: ' || COUNT(*) FROM deneme_sonuc d LEFT JOIN ucus_koltuk k ON k.koltuk_no = d.koltuk_no AND k.yolcu_id = d.yolcu_id WHERE k.yolcu_id IS NULL;
EXIT
SQL
