-- Denetim hangi cevapları geri çevirdi? (son 7 gün)
SELECT ajan AS "Ajan", REGEXP_REPLACE(neden, '[0-9]+([.,][0-9]+)?', '…') AS "Neden", COUNT(*) AS "Kaç kez"
FROM asistan_ret
WHERE zaman > SYS_EXTRACT_UTC(SYSTIMESTAMP) - 7
GROUP BY ajan, REGEXP_REPLACE(neden, '[0-9]+([.,][0-9]+)?', '…')
ORDER BY 3 DESC, 1, 2
FETCH FIRST 20 ROWS ONLY
