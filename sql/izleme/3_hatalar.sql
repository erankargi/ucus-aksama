-- İstekler neden hata alıyor? (son 7 gün)
SELECT REGEXP_SUBSTR(hata, '^(HTTP [0-9]+|[^:]+)') AS "Hata", COUNT(*) AS "Kaç kez",
       TO_CHAR(MAX(zaman) + 3/24, 'DD.MM.YYYY HH24:MI') AS "Son görülme"
FROM model_istegi
WHERE hata IS NOT NULL AND zaman > SYS_EXTRACT_UTC(SYSTIMESTAMP) - 7
GROUP BY REGEXP_SUBSTR(hata, '^(HTTP [0-9]+|[^:]+)')
ORDER BY 2 DESC, 1
