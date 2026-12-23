-- Aksamalar kaça mal oluyor? (onaylanan planların tazminatı, avro)
SELECT CASE WHEN GROUPING(tur) = 1 THEN 'Toplam' ELSE tur END AS "Tür",
       CASE WHEN GROUPING(neden) = 1 THEN 'hepsi' ELSE neden END AS "Neden",
       COUNT(*) AS "Plan", SUM(etkilenen) AS "Etkilenen", SUM(tazminat_alan) AS "Tazminat alan",
       SUM(tazminat_avro) AS "Tazminat", SUM(tazminat_en_az_avro) AS "İndirimle en az",
       SUM(tutari_belirsiz) AS "Tutarı belirsiz", SUM(otel) AS "Otele giden"
FROM ambar_aksama
WHERE durum = 'onaylandi'
GROUP BY ROLLUP (tur, neden)
ORDER BY GROUPING(tur), tur, GROUPING(neden), SUM(tazminat_avro) DESC, neden
