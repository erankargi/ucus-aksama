-- En çok hangi hatlar aksıyor?
SELECT RANK() OVER (ORDER BY SUM(u.iptal + u.geciken) / SUM(u.sefer) DESC) AS "Sıra",
       h.ad AS "Hat", SUM(u.sefer) AS "Sefer", SUM(u.iptal) AS "İptal", SUM(u.geciken) AS "Geciken",
       ROUND(100 * SUM(u.iptal + u.geciken) / SUM(u.sefer), 1) AS "Aksayan %"
FROM ambar_ucus u JOIN ambar_hat h ON h.hat_id = u.hat_id
GROUP BY h.hat_id, h.ad
HAVING SUM(u.iptal + u.geciken) > 0
ORDER BY 1, 2
FETCH FIRST 10 ROWS WITH TIES
