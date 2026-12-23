CREATE OR REPLACE PACKAGE ambar_pkg AS
  -- Yeni ve değişen aksamaları ambara yazar, kaç aksama yazdığını döner. Yinelenirse aynı sonucu verir.
  FUNCTION aktar RETURN NUMBER;
  -- Gece işi: aktarır, kaydeder, sonucu ambar_aktarim'e yazar
  PROCEDURE gece;
END;
/
CREATE OR REPLACE PACKAGE BODY ambar_pkg AS
  FUNCTION aktar RETURN NUMBER IS
    v_ucuslar SYS.ODCINUMBERLIST;
    v_adet NUMBER;
  BEGIN
    LOCK TABLE ambar_aksama IN EXCLUSIVE MODE;  -- aynı anda iki aktarım çalışmasın

    -- Günler Türkiye saatine (UTC+3) göre
    INSERT INTO ambar_tarih
      SELECT TO_NUMBER(TO_CHAR(g, 'YYYYMMDD')), g, EXTRACT(YEAR FROM g), EXTRACT(MONTH FROM g),
             g - TRUNC(g, 'IW') + 1, TO_CHAR(g, 'FMDay', 'NLS_DATE_LANGUAGE=TURKISH')
      FROM (SELECT DISTINCT TRUNC(kalkis + 3/24) g FROM ucus)
      WHERE g NOT IN (SELECT gun FROM ambar_tarih);

    INSERT INTO ambar_hat (nereden, nereye, ad, ic_hat, mesafe_km)
      SELECT u.nereden, u.nereye, a.sehir || ' - ' || b.sehir, a.ulke = 'TR' AND b.ulke = 'TR',
             ROUND(aksama_pkg.mesafe_km(u.nereden, u.nereye))
      FROM (SELECT DISTINCT nereden, nereye FROM ucus) u
      JOIN havalimani a ON a.kod = u.nereden JOIN havalimani b ON b.kod = u.nereye
      WHERE NOT EXISTS (SELECT 1 FROM ambar_hat h WHERE h.nereden = u.nereden AND h.nereye = u.nereye);

    MERGE INTO ambar_ucus x
    USING (SELECT t.tarih_id, h.hat_id, COUNT(*) sefer, COUNT(CASE WHEN u.durum = 'iptal' THEN 1 END) iptal,
                  COUNT(CASE WHEN u.durum = 'planli' AND u.gecikme_dk > 0 THEN 1 END) geciken
           FROM ucus u JOIN ambar_hat h ON h.nereden = u.nereden AND h.nereye = u.nereye
           JOIN ambar_tarih t ON t.gun = TRUNC(u.kalkis + 3/24)
           GROUP BY t.tarih_id, h.hat_id) k
    ON (x.tarih_id = k.tarih_id AND x.hat_id = k.hat_id)
    WHEN MATCHED THEN UPDATE SET x.sefer = k.sefer, x.iptal = k.iptal, x.geciken = k.geciken
      WHERE x.sefer <> k.sefer OR x.iptal <> k.iptal OR x.geciken <> k.geciken
    WHEN NOT MATCHED THEN INSERT VALUES (k.tarih_id, k.hat_id, k.sefer, k.iptal, k.geciken);

    -- Yeni bir plan aynı uçuşun eski satırını da değiştirebilir, bu yüzden uçuşun bütün aksamaları yazılır
    SELECT DISTINCT a.ucus_id BULK COLLECT INTO v_ucuslar
    FROM aksama a LEFT JOIN ambar_aksama x ON x.aksama_id = a.aksama_id
    WHERE x.aksama_id IS NULL OR x.durum = 'taslak' OR x.durum <> a.durum;

    MERGE INTO ambar_aksama x
    USING (
      WITH a AS (
        SELECT * FROM aksama WHERE ucus_id IN (SELECT column_value FROM TABLE(v_ucuslar))
      ), y AS (
        SELECT y.aksama_id, COUNT(*) gereken, COUNT(CASE WHEN y.durum = 'uygulandi' THEN 1 END) yerlesen,
               NVL(SUM(CASE WHEN y.durum = 'uygulandi'
                            THEN ROUND((y.yeni_kalkis - b.kalkis) * 1440) END), 0) bekleme,
               NVL(SUM(CASE WHEN y.durum = 'uygulandi' THEN h.gec_varis_dk END), 0) gec
        FROM yerlestirme y JOIN a ON a.aksama_id = y.aksama_id
        JOIN ucus b ON b.ucus_id = y.bozulan_ucus_id
        JOIN hak h ON h.aksama_id = y.aksama_id AND h.rezervasyon_id = y.rezervasyon_id
        WHERE NOT EXISTS (
          SELECT 1 FROM aksama s JOIN yerlestirme sy ON sy.aksama_id = s.aksama_id
          WHERE s.ucus_id = a.ucus_id AND s.durum = 'onaylandi' AND s.aksama_id > a.aksama_id
            AND sy.rezervasyon_id = y.rezervasyon_id)
        GROUP BY y.aksama_id
      ), h AS (
        SELECT h.aksama_id, COUNT(*) etkilenen, COUNT(CASE WHEN h.tazminat_avro > 0 THEN 1 END) alan,
               NVL(SUM(h.tazminat_avro), 0) avro, NVL(SUM(NVL(h.indirimli_avro, h.tazminat_avro)), 0) en_az,
               COUNT(CASE WHEN h.tazminat_avro IS NULL THEN 1 END) belirsiz,
               COUNT(CASE WHEN h.konaklama THEN 1 END) otel
        FROM hak h JOIN a ON a.aksama_id = h.aksama_id
        WHERE NOT EXISTS (
          SELECT 1 FROM aksama s JOIN hak sh ON sh.aksama_id = s.aksama_id
          WHERE s.ucus_id = a.ucus_id AND s.durum = 'onaylandi' AND s.aksama_id > a.aksama_id
            AND sh.rezervasyon_id = h.rezervasyon_id)
        GROUP BY h.aksama_id
      )
      SELECT a.aksama_id, t.tarih_id, ht.hat_id, a.tur, a.neden, a.durum, a.gecikme_dk,
             ROUND((a.karar_zamani - a.olusturma) * 1440) karar_dk, NVL(h.etkilenen, 0) etkilenen,
             NVL(y.gereken, 0) gereken, NVL(y.yerlesen, 0) yerlesen, NVL(y.bekleme, 0) bekleme,
             NVL(y.gec, 0) gec, NVL(h.alan, 0) alan, NVL(h.avro, 0) avro, NVL(h.en_az, 0) en_az,
             NVL(h.belirsiz, 0) belirsiz, NVL(h.otel, 0) otel
      FROM a JOIN ucus u ON u.ucus_id = a.ucus_id
      JOIN ambar_hat ht ON ht.nereden = u.nereden AND ht.nereye = u.nereye
      JOIN ambar_tarih t ON t.gun = TRUNC(u.kalkis + 3/24)
      LEFT JOIN y ON y.aksama_id = a.aksama_id LEFT JOIN h ON h.aksama_id = a.aksama_id
    ) k
    ON (x.aksama_id = k.aksama_id)
    WHEN MATCHED THEN UPDATE SET
      x.durum = k.durum, x.karar_dk = k.karar_dk, x.etkilenen = k.etkilenen, x.yeni_ucus_gereken = k.gereken,
      x.yerlesen = k.yerlesen, x.bekleme_dk = k.bekleme, x.gec_varis_dk = k.gec, x.tazminat_alan = k.alan,
      x.tazminat_avro = k.avro, x.tazminat_en_az_avro = k.en_az, x.tutari_belirsiz = k.belirsiz, x.otel = k.otel
    WHEN NOT MATCHED THEN INSERT VALUES (
      k.aksama_id, k.tarih_id, k.hat_id, k.tur, k.neden, k.durum, k.gecikme_dk, k.karar_dk, k.etkilenen,
      k.gereken, k.yerlesen, k.bekleme, k.gec, k.alan, k.avro, k.en_az, k.belirsiz, k.otel);
    v_adet := SQL%ROWCOUNT;
    RETURN v_adet;
  END;

  PROCEDURE gece IS
    v_no NUMBER;
    v_adet NUMBER;
    v_hata VARCHAR2(400 CHAR);
  BEGIN
    INSERT INTO ambar_aktarim (bitti) VALUES (NULL) RETURNING aktarim_id INTO v_no;
    COMMIT;
    v_adet := aktar;
    UPDATE ambar_aktarim SET bitti = SYS_EXTRACT_UTC(SYSTIMESTAMP), aksama = v_adet WHERE aktarim_id = v_no;
    COMMIT;
  EXCEPTION
    WHEN OTHERS THEN
      v_hata := SUBSTR(SQLERRM, 1, 400);
      ROLLBACK;  -- yarım aktarım kalmaz
      UPDATE ambar_aktarim SET hata = v_hata WHERE aktarim_id = v_no;
      COMMIT;
      RAISE;
  END;
END;
/
