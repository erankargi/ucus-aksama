-- Ajanlar ne kadar sürede cevap veriyor, ne kadar hata alıyor? (son 7 gün)
SELECT ajan AS "Ajan", COUNT(*) AS "İstek", COUNT(hata) AS "Hata",
       ROUND(100 * COUNT(hata) / COUNT(*), 1) AS "Hata %",
       ROUND(MEDIAN(CASE WHEN hata IS NULL THEN sure_ms END) / 1000, 1) AS "Ortanca sn",
       ROUND(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY CASE WHEN hata IS NULL THEN sure_ms END) / 1000, 1)
         AS "En yavaş %5 sn",
       NVL(SUM(girdi_token), 0) AS "Giden token", NVL(SUM(cikti_token), 0) AS "Gelen token"
FROM model_istegi
WHERE zaman > SYS_EXTRACT_UTC(SYSTIMESTAMP) - 7
GROUP BY ajan
ORDER BY ajan
