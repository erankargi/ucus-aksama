-- Bugün kaç istek kullanıldı? (ücretsiz sınır model başına günde 500, gün Pasifik saatiyle değişir)
SELECT model AS "Model", COUNT(*) AS "Bugünkü istek", COUNT(CASE WHEN hata LIKE 'HTTP 429%' THEN 1 END) AS "Sınıra takılan"
FROM model_istegi
WHERE TRUNC(CAST(FROM_TZ(CAST(zaman AS TIMESTAMP), 'UTC') AT TIME ZONE 'America/Los_Angeles' AS DATE))
    = TRUNC(CAST(SYSTIMESTAMP AT TIME ZONE 'America/Los_Angeles' AS DATE))
GROUP BY model
ORDER BY model
