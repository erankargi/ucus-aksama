-- Yeni uçuşa yerleşen yolcu ortalama kaç saat bekliyor? (onaylanan planlar)
SELECT CASE WHEN h.ic_hat THEN 'İç hat uçuşu' ELSE 'Dış hat uçuşu' END AS "Aksayan uçuş", a.tur AS "Tür",
       SUM(a.yerlesen) AS "Yerleşen",
       ROUND(SUM(a.bekleme_dk) / SUM(a.yerlesen) / 60, 1) AS "Kalkışı kaç saat geç",
       ROUND(SUM(a.gec_varis_dk) / SUM(a.yerlesen) / 60, 1) AS "Varışı kaç saat geç"
FROM ambar_aksama a JOIN ambar_hat h ON h.hat_id = a.hat_id
WHERE a.durum = 'onaylandi'
GROUP BY h.ic_hat, a.tur
HAVING SUM(a.yerlesen) > 0
ORDER BY 1 DESC, 2
