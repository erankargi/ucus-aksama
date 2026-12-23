-- Aktarmasını kaçıran yolcuların kaçı yeni uçuşa yerleşti? (onaylanan planlar)
SELECT TO_CHAR(t.gun, 'DD.MM.YYYY') || ' ' || t.gun_adi AS "Gün",
       SUM(a.yeni_ucus_gereken) AS "Kaçıran", SUM(a.yerlesen) AS "Yerleşen",
       ROUND(100 * SUM(a.yerlesen) / SUM(a.yeni_ucus_gereken), 1) AS "Yerleşen %",
       SUM(SUM(a.yerlesen)) OVER (ORDER BY t.gun) AS "Yerleşen, birikimli"
FROM ambar_aksama a JOIN ambar_tarih t ON t.tarih_id = a.tarih_id
WHERE a.durum = 'onaylandi' AND a.tur = 'gecikme'
GROUP BY t.gun, t.gun_adi
HAVING SUM(a.yeni_ucus_gereken) > 0
ORDER BY t.gun
