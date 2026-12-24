CREATE OR REPLACE PACKAGE aksama_pkg AS
  AKTARMA_DK       CONSTANT PLS_INTEGER := 60;    -- varsayım: iki uçuş arasında gereken en az süre
  UFUK_GUN         CONSTANT PLS_INTEGER := 3;     -- yeni uçuş en çok bu kadar gün sonrasında aranır

  FUNCTION mesafe_km(p_a CHAR, p_b CHAR) RETURN NUMBER;
  -- p_kural boşsa en yeni kural
  FUNCTION tazminat_tutari(p_nereden CHAR, p_nereye CHAR, p_kural NUMBER DEFAULT NULL) RETURN NUMBER;
  FUNCTION koltuk_ayir(p_ucus NUMBER, p_rezervasyon NUMBER) RETURN NUMBER;

  -- Aksamayı kaydeder ve plan önerir. Hiçbir yolcunun koltuğunu değiştirmez.
  -- p_kullanici boşsa planı bir kişi değil sistem yapıyordur: deneme hesabı ya da ölçüm.
  FUNCTION planla(p_ucus NUMBER, p_tur VARCHAR2, p_gecikme_dk NUMBER, p_neden VARCHAR2, p_bildirim DATE,
                  p_kullanici NUMBER DEFAULT NULL) RETURN NUMBER;
  -- Bir yolcunun binebileceği yollar, en erken varan önce
  FUNCTION secenekler(p_aksama NUMBER, p_rez NUMBER, p_adet NUMBER) RETURN SYS_REFCURSOR;
  -- Taslak planda bir yolcunun yeni uçuşunu değiştirir. p_u2 tek uçuşluk yolda NULL.
  PROCEDURE yolcu_degistir(p_aksama NUMBER, p_rez NUMBER, p_u1 NUMBER, p_u2 NUMBER, p_kullanici NUMBER);
  -- Planın tamamını uygular ya da hata verir. COMMIT çağırana aittir. Planı hazırlayan ya da değiştiren onaylayamaz.
  -- p_surum: kişinin ekranda gördüğü son iz_id. Plan o zamandan beri değiştiyse karar geçmez; boşsa bakılmaz.
  PROCEDURE onayla(p_aksama NUMBER, p_kullanici NUMBER, p_surum NUMBER DEFAULT NULL);
  PROCEDURE reddet(p_aksama NUMBER, p_kullanici NUMBER, p_surum NUMBER DEFAULT NULL);
END;
/
CREATE OR REPLACE PACKAGE BODY aksama_pkg AS

  FUNCTION dk(p_fark NUMBER) RETURN NUMBER IS
  BEGIN
    RETURN ROUND(p_fark * 1440);
  END;

  -- Kişinin adını döner; rolü uymuyorsa ya da hesabı kapalıysa durdurur
  FUNCTION yetkili(p_kullanici NUMBER, p_rol VARCHAR2) RETURN VARCHAR2 IS
    v_ad kullanici.ad%TYPE;
  BEGIN
    SELECT ad INTO v_ad FROM kullanici WHERE kullanici_id = p_kullanici AND rol = p_rol AND aktif;
    RETURN v_ad;
  EXCEPTION
    WHEN NO_DATA_FOUND THEN RAISE_APPLICATION_ERROR(-20030, 'Bu işlem için yetkin yok.');
  END;

  FUNCTION kural(p_no NUMBER) RETURN kural_surumu%ROWTYPE IS
    k kural_surumu%ROWTYPE;
  BEGIN
    SELECT * INTO k FROM kural_surumu WHERE p_no IS NULL OR kural_no = p_no
    ORDER BY baslangic DESC FETCH FIRST 1 ROW ONLY;
    RETURN k;
  END;

  -- Uçuş günü yürürlükte olan kural
  FUNCTION gunun_kurali(p_kalkis DATE) RETURN NUMBER IS
    v_no NUMBER;
  BEGIN
    SELECT kural_no INTO v_no FROM kural_surumu WHERE baslangic <= p_kalkis + 3/24
    ORDER BY baslangic DESC FETCH FIRST 1 ROW ONLY;
    RETURN v_no;
  EXCEPTION
    WHEN NO_DATA_FOUND THEN RAISE_APPLICATION_ERROR(-20003, 'Bu tarihte yürürlükte bir kural yok.');
  END;

  -- Yönetmelik madde 4: büyük çember, yarıçap 3962,6 mil
  FUNCTION mesafe_km(p_a CHAR, p_b CHAR) RETURN NUMBER IS
    a havalimani%ROWTYPE;
    b havalimani%ROWTYPE;
    r CONSTANT NUMBER := ACOS(-1) / 180;
  BEGIN
    SELECT * INTO a FROM havalimani WHERE kod = p_a;
    SELECT * INTO b FROM havalimani WHERE kod = p_b;
    RETURN 3962.6 * 1.609344 * ACOS(LEAST(1,
      SIN(a.enlem * r) * SIN(b.enlem * r)
      + COS(a.enlem * r) * COS(b.enlem * r) * COS((a.boylam - b.boylam) * r)));
  END;

  FUNCTION ic_hat(p_a CHAR, p_b CHAR) RETURN BOOLEAN IS
    n NUMBER;
  BEGIN
    SELECT COUNT(*) INTO n FROM havalimani WHERE kod IN (p_a, p_b) AND ulke = 'TR';
    RETURN n = 2;
  END;

  -- Madde 8/1
  FUNCTION tazminat_tutari(p_nereden CHAR, p_nereye CHAR, p_kural NUMBER DEFAULT NULL) RETURN NUMBER IS
    km NUMBER;
    k kural_surumu%ROWTYPE := kural(p_kural);
  BEGIN
    IF ic_hat(p_nereden, p_nereye) THEN
      RETURN k.ic_hat_avro;
    END IF;
    km := mesafe_km(p_nereden, p_nereye);
    RETURN CASE WHEN km <= 1500 THEN k.kisa_avro WHEN km <= 3500 THEN k.orta_avro ELSE k.uzun_avro END;
  END;

  -- Madde 7/1 ve 8/3'teki 2, 3, 4 saatlik sınırlar
  FUNCTION sinir_dk(p_nereden CHAR, p_nereye CHAR) RETURN NUMBER IS
    km NUMBER;
  BEGIN
    IF ic_hat(p_nereden, p_nereye) THEN
      RETURN 120;
    END IF;
    km := mesafe_km(p_nereden, p_nereye);
    RETURN CASE WHEN km <= 1500 THEN 120 WHEN km <= 3500 THEN 180 ELSE 240 END;
  END;

  FUNCTION koltuk_ayir(p_ucus NUMBER, p_rezervasyon NUMBER) RETURN NUMBER IS
    -- SKIP LOCKED: başka işlemin tuttuğu koltuğu beklemez, sıradakine geçer
    CURSOR bos IS
      SELECT koltuk_no FROM ucus_koltuk
      WHERE ucus_id = p_ucus AND rezervasyon_id IS NULL
      FOR UPDATE SKIP LOCKED;
    v_koltuk ucus_koltuk.koltuk_no%TYPE;
    v_bos NUMBER;
  BEGIN
    -- SKIP LOCKED, veri bloğunda yeni işleme yer kalmayınca kilitsiz satırı da atlıyor. Bu yüzden boş koltuk
    -- görünürken "dolu" denmez; en çok 2 saniye, 20 milisaniye arayla yeniden denenir.
    FOR deneme IN 1 .. 100 LOOP
      OPEN bos;
      FETCH bos INTO v_koltuk;
      IF bos%FOUND THEN
        UPDATE ucus_koltuk SET rezervasyon_id = p_rezervasyon WHERE CURRENT OF bos;
        CLOSE bos;
        RETURN v_koltuk;
      END IF;
      CLOSE bos;
      SELECT COUNT(*) INTO v_bos FROM ucus_koltuk WHERE ucus_id = p_ucus AND rezervasyon_id IS NULL;
      EXIT WHEN v_bos = 0;
      DBMS_SESSION.SLEEP(0.02);
    END LOOP;
    RETURN NULL;
  END;

  -- Bir yolcunun haklarını yazar. p_kacan: uçağı zamanında kalkan ama yetişemeyen aktarmalı yolcu.
  -- p_yeni_varis NULL ise yer bulunamamıştır.
  PROCEDURE hak_yaz(p_a aksama%ROWTYPE, p_rez NUMBER, p_bozulan NUMBER, p_kacan BOOLEAN,
                    p_yeni_ucus BOOLEAN, p_yeni_kalkis DATE, p_yeni_varis DATE) IS
    r rezervasyon%ROWTYPE;
    u ucus%ROWTYPE;
    f ucus%ROWTYPE;
    h hak%ROWTYPE;
    k kural_surumu%ROWTYPE := kural(p_a.kural_no);
    v_havayolu BOOLEAN := p_a.neden IN ('teknik', 'operasyonel');
    v_gun NUMBER;
    v_bekleme NUMBER;
    v_ikram_siniri NUMBER;
    v_gece NUMBER;
  BEGIN
    SELECT * INTO r FROM rezervasyon WHERE rezervasyon_id = p_rez;
    SELECT * INTO u FROM ucus WHERE ucus_id = p_bozulan;
    h.aksama_id := p_a.aksama_id;
    h.rezervasyon_id := p_rez;
    h.gec_varis_dk := GREATEST(0, dk(p_yeni_varis - r.planlanan_varis));
    h.tazminat_avro := 0;
    h.konaklama := FALSE;
    h.iade := FALSE;
    h.incelenmeli := p_kacan;  -- yönetmelikte kaçan aktarmanın ayrı maddesi yok
    v_bekleme := dk(p_yeni_kalkis - u.kalkis);

    IF p_a.tur = 'iptal' THEN
      v_gun := u.kalkis - p_a.bildirim_zamani;
      h.iade := TRUE;
      h.hizmet_madde := '6/1, 9/1, 10/1';
      IF NOT v_havayolu THEN
        h.tazminat_madde := '6/4';
      ELSIF v_gun >= 14 THEN
        h.tazminat_madde := '6/2-1';
      ELSIF v_gun >= 7 AND p_yeni_kalkis >= u.kalkis - 2/24 AND h.gec_varis_dk <= 240 THEN
        h.tazminat_madde := '6/2-2';
      ELSIF v_gun < 7 AND p_yeni_kalkis >= u.kalkis - 1/24 AND h.gec_varis_dk <= 120 THEN
        h.tazminat_madde := '6/2-3';
      ELSE
        h.tazminat_avro := tazminat_tutari(r.nereden, r.nereye, p_a.kural_no);
        h.tazminat_madde := '6/2, 8/1';
      END IF;
      v_ikram_siniri := 120;
    ELSE
      h.hizmet_madde := '7/1, 10/1';
      -- Tazminat doğmuyorsa da nedeni 7/3'teki koşullar; 10 Aralık 2024'ten önce bu fıkra yoktu
      h.tazminat_madde := CASE WHEN k.gecikme_siniri_dk IS NOT NULL THEN '7/3' END;
      IF k.gecikme_siniri_dk IS NULL THEN
        NULL;
      ELSIF v_havayolu AND p_yeni_varis IS NULL THEN
        h.tazminat_avro := NULL;  -- ne kadar geç varacağı belli değil
        h.iade := TRUE;  -- ama üç günde yer yok: sınırı aşacağı kesin (7/3, 9/1)
        h.incelenmeli := TRUE;
      ELSIF v_havayolu AND h.gec_varis_dk >= k.gecikme_siniri_dk THEN
        h.tazminat_avro := tazminat_tutari(r.nereden, r.nereye, p_a.kural_no);
        h.tazminat_madde := '7/3, 8/1';
        h.iade := TRUE;
      END IF;
      -- Aktarmasını kaçıran da önce geciken uçuşu bekler; onun hakları ayrıca doğar
      SELECT * INTO f FROM ucus WHERE ucus_id = p_a.ucus_id;
      h.iade := h.iade OR p_a.gecikme_dk >= 300;
      v_ikram_siniri := CASE WHEN p_kacan THEN 120 ELSE sinir_dk(f.nereden, f.nereye) END;
      IF p_kacan AND p_a.gecikme_dk >= sinir_dk(f.nereden, f.nereye) THEN
        v_bekleme := GREATEST(NVL(v_bekleme, 0), p_a.gecikme_dk);
      END IF;
    END IF;

    -- Madde 8/3: başka uçuşla sınır içinde varıyorsa havayolu yarıya indirebilir
    IF h.tazminat_avro > 0 AND p_yeni_ucus AND h.gec_varis_dk <= sinir_dk(r.nereden, r.nereye) THEN
      h.indirimli_avro := h.tazminat_avro / 2;
    END IF;
    IF p_yeni_ucus AND p_yeni_varis IS NULL THEN
      h.ikram := 'içecek, yemek, ara yemek';  -- üç gün içinde yer yok, yolcu en az bir gece bekleyecek
    ELSIF v_bekleme >= v_ikram_siniri THEN
      h.ikram := CASE WHEN v_bekleme < 180 THEN 'içecek'
                      WHEN v_bekleme < 300 THEN 'içecek, yemek'
                      ELSE 'içecek, yemek, ara yemek' END;
    END IF;
    -- Gün değişimi Türkiye saatine (UTC+3) göre
    h.konaklama := NVL(TRUNC(p_yeni_kalkis + 3/24) > TRUNC(u.kalkis + 3/24), p_yeni_ucus);  -- yer yoksa da gece kalır
    IF p_a.tur = 'gecikme' THEN
      h.konaklama := h.konaklama OR TRUNC(f.tahmini_kalkis + 3/24) > TRUNC(f.kalkis + 3/24);
    END IF;
    IF p_yeni_ucus AND NOT h.konaklama THEN
      -- Geceyi aktarma yerinde de geçirebilir: iki uçuşun arasında Türkiye saatiyle 03.00 (UTC gece yarısı) var mı?
      SELECT COUNT(*) INTO v_gece
      FROM yerlestirme_ucus y1 JOIN ucus f1 ON f1.ucus_id = y1.ucus_id
      JOIN yerlestirme_ucus y2 ON y2.aksama_id = y1.aksama_id AND y2.rezervasyon_id = y1.rezervasyon_id
       AND y2.sira = y1.sira + 1
      JOIN ucus f2 ON f2.ucus_id = y2.ucus_id
      WHERE y1.aksama_id = p_a.aksama_id AND y1.rezervasyon_id = p_rez
        AND TRUNC(f2.tahmini_kalkis - 1/86400) > TRUNC(f1.tahmini_varis - 1/86400);
      h.konaklama := v_gece > 0;
    END IF;

    DELETE FROM hak WHERE aksama_id = h.aksama_id AND rezervasyon_id = h.rezervasyon_id;
    INSERT INTO hak VALUES h;
  END;

  -- Planın o anki özeti ve dayandığı maddelerle birlikte denetim izine yazar
  PROCEDURE iz_yaz(p_aksama NUMBER, p_olay VARCHAR2, p_kullanici NUMBER, p_kim VARCHAR2) IS
    v_yeri_bulunan NUMBER; v_yersiz NUMBER; v_avro NUMBER; v_madde VARCHAR2(200);
  BEGIN
    SELECT COUNT(CASE WHEN durum <> 'koltuk_yok' THEN 1 END), COUNT(CASE WHEN durum = 'koltuk_yok' THEN 1 END)
    INTO v_yeri_bulunan, v_yersiz FROM yerlestirme WHERE aksama_id = p_aksama;
    SELECT NVL(SUM(tazminat_avro), 0) INTO v_avro FROM hak WHERE aksama_id = p_aksama;
    SELECT LISTAGG(m, '; ') WITHIN GROUP (ORDER BY m) INTO v_madde FROM (
      SELECT tazminat_madde m FROM hak WHERE aksama_id = p_aksama AND tazminat_madde IS NOT NULL
      UNION SELECT hizmet_madde FROM hak WHERE aksama_id = p_aksama);
    INSERT INTO denetim_izi (aksama_id, olay, kullanici_id, kim, ayrinti)
    VALUES (p_aksama, p_olay, p_kullanici, p_kim, v_yeri_bulunan || ' yolcuya yeni uçuş, ' || v_yersiz || ' yolcuya yer yok, '
            || v_avro || ' avro tazminat' || CASE WHEN v_madde IS NOT NULL THEN '. Maddeler: ' || v_madde END);
  END;

  -- Uçuşlardaki boş yer. Taslak plan verilirse, planın öteki yolculara ayırdığı yerler düşülür.
  PROCEDURE bos_hesapla(p_kalkis DATE, p_aksama NUMBER DEFAULT NULL, p_haric NUMBER DEFAULT NULL) IS
  BEGIN
    DELETE FROM plan_bos;
    INSERT INTO plan_bos
      SELECT k.ucus_id, COUNT(*) - COUNT(k.rezervasyon_id) - NVL(MAX(p.n), 0)
      FROM ucus_koltuk k JOIN ucus f ON f.ucus_id = k.ucus_id
      LEFT JOIN (SELECT yu.ucus_id, COUNT(*) n FROM yerlestirme_ucus yu
                 WHERE yu.aksama_id = p_aksama AND yu.rezervasyon_id <> p_haric
                   AND NOT EXISTS (SELECT 1 FROM rezervasyon_ucus ru
                                   WHERE ru.rezervasyon_id = yu.rezervasyon_id AND ru.ucus_id = yu.ucus_id)
                 GROUP BY yu.ucus_id) p ON p.ucus_id = k.ucus_id
      WHERE f.durum = 'planli' AND f.kalkis BETWEEN p_kalkis - 1 AND p_kalkis + UFUK_GUN + 3
      GROUP BY k.ucus_id;
  END;

  -- Tek ya da iki uçuşluk yollar, en erken varan önce
  FUNCTION yollar(p_rez NUMBER, p_sira NUMBER, p_bas CHAR, p_son CHAR, p_hazir DATE, p_adet NUMBER)
    RETURN SYS_REFCURSOR IS
    c SYS_REFCURSOR;
  BEGIN
    OPEN c FOR
      WITH uygun AS (
        SELECT f.ucus_id, f.nereden, f.nereye, f.tahmini_kalkis, f.tahmini_varis
        FROM ucus f JOIN plan_bos b ON b.ucus_id = f.ucus_id
        WHERE f.durum = 'planli'
          AND f.tahmini_kalkis BETWEEN p_hazir AND p_hazir + UFUK_GUN
          AND (b.bos > 0 OR EXISTS (  -- yolcunun zaten koltuğu olan sonraki uçuşu
            SELECT 1 FROM rezervasyon_ucus ru
            WHERE ru.rezervasyon_id = p_rez AND ru.ucus_id = f.ucus_id AND ru.sira > p_sira))
      ), yol AS (
        SELECT ucus_id u1, CAST(NULL AS NUMBER) u2, tahmini_kalkis kalkis, tahmini_varis varis
        FROM uygun WHERE nereden = p_bas AND nereye = p_son
        UNION ALL
        SELECT a.ucus_id, b.ucus_id, a.tahmini_kalkis, b.tahmini_varis
        FROM uygun a JOIN uygun b
          ON b.nereden = a.nereye AND b.tahmini_kalkis >= a.tahmini_varis + AKTARMA_DK / 1440
        WHERE a.nereden = p_bas AND b.nereye = p_son
      )
      SELECT u1, u2, kalkis, varis FROM yol
      ORDER BY varis, NVL2(u2, 1, 0), u1, u2 FETCH FIRST p_adet ROWS ONLY;
    RETURN c;
  END;

  PROCEDURE yolu_yaz(p_aksama NUMBER, p_rez NUMBER, p_sira NUMBER, p_u1 NUMBER, p_u2 NUMBER) IS
  BEGIN
    IF p_u1 IS NOT NULL THEN
      INSERT INTO yerlestirme_ucus VALUES (p_aksama, p_rez, p_sira, p_u1);
    END IF;
    IF p_u2 IS NOT NULL THEN
      INSERT INTO yerlestirme_ucus VALUES (p_aksama, p_rez, p_sira + 1, p_u2);
    END IF;
  END;

  PROCEDURE yolcu_yerlestir(p_a aksama%ROWTYPE, p_rez NUMBER, p_sira NUMBER, p_bozulan NUMBER,
                            p_bas CHAR, p_son CHAR, p_hazir DATE) IS
    v_u1 NUMBER; v_u2 NUMBER; v_kalkis DATE; v_varis DATE;
    c SYS_REFCURSOR := yollar(p_rez, p_sira, p_bas, p_son, p_hazir, 1);
  BEGIN
    FETCH c INTO v_u1, v_u2, v_kalkis, v_varis;  -- yol yoksa hepsi NULL kalır
    CLOSE c;
    INSERT INTO yerlestirme VALUES (p_a.aksama_id, p_rez, p_sira, p_bozulan, p_hazir, v_kalkis, v_varis,
                                    CASE WHEN v_u1 IS NULL THEN 'koltuk_yok' ELSE 'oneri' END);
    yolu_yaz(p_a.aksama_id, p_rez, p_sira, v_u1, v_u2);
    UPDATE plan_bos SET bos = bos - 1
    WHERE ucus_id IN (v_u1, v_u2) AND NOT EXISTS (
      SELECT 1 FROM rezervasyon_ucus ru WHERE ru.rezervasyon_id = p_rez AND ru.ucus_id = plan_bos.ucus_id);
    hak_yaz(p_a, p_rez, p_bozulan, p_a.tur = 'gecikme', TRUE, v_kalkis, v_varis);
  END;

  FUNCTION planla(p_ucus NUMBER, p_tur VARCHAR2, p_gecikme_dk NUMBER, p_neden VARCHAR2, p_bildirim DATE,
                  p_kullanici NUMBER DEFAULT NULL) RETURN NUMBER IS
    v_kim kullanici.ad%TYPE;
    v_kural NUMBER;
    a aksama%ROWTYPE;
    u ucus%ROWTYPE;
    v_bildirim DATE := p_bildirim;
    v_kalan NUMBER;
  BEGIN
    IF p_kullanici IS NOT NULL THEN
      v_kim := yetkili(p_kullanici, 'operator');
    END IF;
    BEGIN
      SELECT * INTO u FROM ucus WHERE ucus_id = p_ucus FOR UPDATE;
    EXCEPTION
      WHEN NO_DATA_FOUND THEN RAISE_APPLICATION_ERROR(-20001, 'Uçuş bulunamadı.');
    END;
    IF u.durum = 'iptal' THEN
      -- Yerleşmemiş yolcusu kaldıysa plan yeniden yapılabilir; yolcuya ilk haber verilen zaman değişmez
      SELECT COUNT(*) INTO v_kalan FROM rezervasyon_ucus WHERE ucus_id = p_ucus;
      IF p_tur <> 'iptal' OR v_kalan = 0 THEN
        RAISE_APPLICATION_ERROR(-20002, 'Bu uçuş zaten iptal edilmiş.');
      END IF;
      SELECT NVL(MIN(bildirim_zamani), p_bildirim) INTO v_bildirim FROM aksama
      WHERE ucus_id = p_ucus AND tur = 'iptal';
    END IF;

    -- Aksama bir gerçektir, hemen kaydedilir. Onay bekleyen şey yolcuların yeni yeridir.
    IF p_tur = 'iptal' THEN
      UPDATE ucus SET durum = 'iptal' WHERE ucus_id = p_ucus;
    ELSE
      UPDATE ucus SET gecikme_dk = p_gecikme_dk WHERE ucus_id = p_ucus;
    END IF;
    SELECT * INTO u FROM ucus WHERE ucus_id = p_ucus;
    FOR e IN (SELECT aksama_id FROM aksama WHERE ucus_id = p_ucus AND durum = 'taslak') LOOP
      iz_yaz(e.aksama_id, 'eskidi', p_kullanici, v_kim);
    END LOOP;
    UPDATE aksama SET durum = 'eskidi' WHERE ucus_id = p_ucus AND durum = 'taslak';
    v_kural := gunun_kurali(u.kalkis);
    INSERT INTO aksama (ucus_id, tur, gecikme_dk, neden, bildirim_zamani, kural_no, hazirlayan_id)
    VALUES (p_ucus, p_tur, CASE WHEN p_tur = 'gecikme' THEN p_gecikme_dk END, p_neden, v_bildirim,
            v_kural, p_kullanici)
    RETURNING aksama_id INTO a.aksama_id;
    SELECT * INTO a FROM aksama WHERE aksama_id = a.aksama_id;

    bos_hesapla(u.kalkis);

    IF p_tur = 'iptal' THEN
      FOR y IN (
        SELECT ru.rezervasyon_id, ru.sira, r.nereye,
               GREATEST(u.kalkis, NVL(o.tahmini_varis + AKTARMA_DK / 1440, u.kalkis)) hazir
        FROM rezervasyon_ucus ru
        JOIN rezervasyon r ON r.rezervasyon_id = ru.rezervasyon_id
        JOIN yolcu yo ON yo.yolcu_id = r.yolcu_id
        LEFT JOIN rezervasyon_ucus ro ON ro.rezervasyon_id = ru.rezervasyon_id AND ro.sira = ru.sira - 1
        LEFT JOIN ucus o ON o.ucus_id = ro.ucus_id
        WHERE ru.ucus_id = p_ucus
        ORDER BY CASE yo.ozel_ihtiyac WHEN 'yok' THEN 1 ELSE 0 END, r.planlanan_varis, r.rezervasyon_id
      ) LOOP
        yolcu_yerlestir(a, y.rezervasyon_id, y.sira, p_ucus, u.nereden, y.nereye, y.hazir);
      END LOOP;
    ELSE
      -- Aktarmasını kaçıracaklar
      FOR y IN (
        SELECT rn.rezervasyon_id, rn.sira, rn.ucus_id, r.nereye
        FROM rezervasyon_ucus ru
        JOIN rezervasyon_ucus rn ON rn.rezervasyon_id = ru.rezervasyon_id AND rn.sira = ru.sira + 1
        JOIN ucus n ON n.ucus_id = rn.ucus_id
        JOIN rezervasyon r ON r.rezervasyon_id = ru.rezervasyon_id
        JOIN yolcu yo ON yo.yolcu_id = r.yolcu_id
        WHERE ru.ucus_id = p_ucus AND n.durum = 'planli'
          AND n.tahmini_kalkis < u.tahmini_varis + AKTARMA_DK / 1440
        ORDER BY CASE yo.ozel_ihtiyac WHEN 'yok' THEN 1 ELSE 0 END, r.planlanan_varis, r.rezervasyon_id
      ) LOOP
        yolcu_yerlestir(a, y.rezervasyon_id, y.sira, y.ucus_id, u.nereye, y.nereye,
                        u.tahmini_varis + AKTARMA_DK / 1440);
      END LOOP;
      -- Yeri değişmeyen ama uzun bekleyen ya da geç varan yolcular
      IF u.gecikme_dk >= 120 THEN
        FOR y IN (
          SELECT ru.rezervasyon_id, son.tahmini_varis varis
          FROM rezervasyon_ucus ru
          JOIN rezervasyon_ucus rs ON rs.rezervasyon_id = ru.rezervasyon_id
           AND rs.sira = (SELECT MAX(sira) FROM rezervasyon_ucus WHERE rezervasyon_id = ru.rezervasyon_id)
          JOIN ucus son ON son.ucus_id = rs.ucus_id
          WHERE ru.ucus_id = p_ucus AND NOT EXISTS (
            SELECT 1 FROM yerlestirme x
            WHERE x.aksama_id = a.aksama_id AND x.rezervasyon_id = ru.rezervasyon_id)
        ) LOOP
          hak_yaz(a, y.rezervasyon_id, p_ucus, FALSE, FALSE, u.tahmini_kalkis, y.varis);
        END LOOP;
      END IF;
    END IF;
    iz_yaz(a.aksama_id, 'plan', p_kullanici, v_kim);
    RETURN a.aksama_id;
  END;

  FUNCTION taslagi_kilitle(p_aksama NUMBER) RETURN aksama%ROWTYPE IS
    a aksama%ROWTYPE;
    v_ucus NUMBER;
  BEGIN
    -- Önce uçuş, sonra plan: planla() ile aynı sıra, birbirlerini kilitlemezler
    SELECT ucus_id INTO v_ucus FROM aksama WHERE aksama_id = p_aksama;
    SELECT ucus_id INTO v_ucus FROM ucus WHERE ucus_id = v_ucus FOR UPDATE;
    SELECT * INTO a FROM aksama WHERE aksama_id = p_aksama FOR UPDATE;
    IF a.durum <> 'taslak' THEN
      RAISE_APPLICATION_ERROR(-20010, 'Bu plan artık onay beklemiyor (durumu: ' || a.durum || ').');
    END IF;
    RETURN a;
  EXCEPTION
    WHEN NO_DATA_FOUND THEN RAISE_APPLICATION_ERROR(-20001, 'Plan bulunamadı.');
  END;

  -- Taslak kilitliyken çağrılır
  PROCEDURE surum_ayni(p_aksama NUMBER, p_surum NUMBER) IS
    v_son NUMBER;
  BEGIN
    SELECT NVL(MAX(iz_id), 0) INTO v_son FROM denetim_izi WHERE aksama_id = p_aksama;
    IF v_son <> p_surum THEN
      RAISE_APPLICATION_ERROR(-20014, 'Plan sen bakarken değişti. Yeni hâlini inceleyip yeniden karar ver.');
    END IF;
  END;

  FUNCTION yolcunun_yollari(p_aksama NUMBER, p_rez NUMBER, p_adet NUMBER) RETURN SYS_REFCURSOR IS
    y yerlestirme%ROWTYPE; u ucus%ROWTYPE; r rezervasyon%ROWTYPE;
  BEGIN
    SELECT * INTO y FROM yerlestirme WHERE aksama_id = p_aksama AND rezervasyon_id = p_rez;
    SELECT * INTO u FROM ucus WHERE ucus_id = y.bozulan_ucus_id;
    SELECT * INTO r FROM rezervasyon WHERE rezervasyon_id = p_rez;
    bos_hesapla(u.kalkis, p_aksama, p_rez);
    RETURN yollar(p_rez, y.bozulan_sira, u.nereden, r.nereye, y.hazir, p_adet);
  EXCEPTION
    WHEN NO_DATA_FOUND THEN RAISE_APPLICATION_ERROR(-20001, 'Yolcu bu planda yer değiştirmiyor.');
  END;

  FUNCTION secenekler(p_aksama NUMBER, p_rez NUMBER, p_adet NUMBER) RETURN SYS_REFCURSOR IS
  BEGIN
    RETURN yolcunun_yollari(p_aksama, p_rez, p_adet);
  END;

  PROCEDURE yolcu_degistir(p_aksama NUMBER, p_rez NUMBER, p_u1 NUMBER, p_u2 NUMBER, p_kullanici NUMBER) IS
    v_kim kullanici.ad%TYPE := yetkili(p_kullanici, 'operator');
    a aksama%ROWTYPE := taslagi_kilitle(p_aksama);
    y yerlestirme%ROWTYPE;
    c SYS_REFCURSOR := yolcunun_yollari(p_aksama, p_rez, 100000);
    v_u1 NUMBER; v_u2 NUMBER; v_kalkis DATE; v_varis DATE;
    v_eski VARCHAR2(40); v_yeni VARCHAR2(40);

    FUNCTION yol_adi RETURN VARCHAR2 IS
      v VARCHAR2(40);
    BEGIN
      SELECT LISTAGG(f.ucus_no, ' + ') WITHIN GROUP (ORDER BY yu.sira) INTO v
      FROM yerlestirme_ucus yu JOIN ucus f ON f.ucus_id = yu.ucus_id
      WHERE yu.aksama_id = p_aksama AND yu.rezervasyon_id = p_rez;
      RETURN v;
    END;
  BEGIN
    LOOP
      FETCH c INTO v_u1, v_u2, v_kalkis, v_varis;
      EXIT WHEN c%NOTFOUND OR (v_u1 = p_u1 AND NVL(v_u2, 0) = NVL(p_u2, 0));
    END LOOP;
    IF c%NOTFOUND THEN
      CLOSE c;
      RAISE_APPLICATION_ERROR(-20013, 'Seçilen uçuşta yer yok ya da aktarma süresi yetmiyor.');
    END IF;
    CLOSE c;
    v_eski := yol_adi;
    DELETE FROM yerlestirme_ucus WHERE aksama_id = p_aksama AND rezervasyon_id = p_rez;
    SELECT * INTO y FROM yerlestirme WHERE aksama_id = p_aksama AND rezervasyon_id = p_rez;
    yolu_yaz(p_aksama, p_rez, y.bozulan_sira, p_u1, p_u2);
    UPDATE yerlestirme SET durum = 'oneri', yeni_kalkis = v_kalkis, yeni_varis = v_varis
    WHERE aksama_id = p_aksama AND rezervasyon_id = p_rez;
    hak_yaz(a, p_rez, y.bozulan_ucus_id, a.tur = 'gecikme', TRUE, v_kalkis, v_varis);
    v_yeni := yol_adi;
    INSERT INTO denetim_izi (aksama_id, olay, kullanici_id, kim, rezervasyon_id, eski_yol, yeni_yol)
    VALUES (p_aksama, 'degisiklik', p_kullanici, v_kim, p_rez, v_eski, v_yeni);
  END;

  PROCEDURE karari_yaz(p_aksama NUMBER, p_durum VARCHAR2, p_kim VARCHAR2) IS
  BEGIN
    UPDATE aksama SET durum = p_durum, karar_veren = p_kim, karar_zamani = SYS_EXTRACT_UTC(SYSTIMESTAMP)
    WHERE aksama_id = p_aksama;
  END;

  PROCEDURE onayla(p_aksama NUMBER, p_kullanici NUMBER, p_surum NUMBER DEFAULT NULL) IS
    v_kim kullanici.ad%TYPE := yetkili(p_kullanici, 'amir');
    a aksama%ROWTYPE;
    v_kilitli SYS.ODCINUMBERLIST;
    v_onceki DATE;
    v_var NUMBER;
  BEGIN
    -- Kullanılacak uçuşlar onay bitene kadar iptal edilemesin. Aksayan uçuş da dahil hepsi tek seferde ve
    -- numara sırasıyla kilitlenir; yoksa aynı anda onaylanan iki plan birbirini bekler (ORA-00060).
    SELECT ucus_id BULK COLLECT INTO v_kilitli FROM ucus
    WHERE ucus_id IN (SELECT ucus_id FROM yerlestirme_ucus WHERE aksama_id = p_aksama
                      UNION ALL SELECT ucus_id FROM aksama WHERE aksama_id = p_aksama)
    ORDER BY ucus_id FOR UPDATE;
    a := taslagi_kilitle(p_aksama);
    surum_ayni(p_aksama, p_surum);
    -- Rolü sonradan değişen kişi de kendi işini onaylayamasın
    SELECT COUNT(*) INTO v_var FROM denetim_izi
    WHERE aksama_id = p_aksama AND olay IN ('plan', 'degisiklik') AND kullanici_id = p_kullanici;
    IF v_var > 0 THEN
      RAISE_APPLICATION_ERROR(-20031, 'Hazırladığın ya da değiştirdiğin planı sen onaylayamazsın.');
    END IF;
    -- Kilit beklenirken bir yolcunun uçuşu değiştirildiyse onun yeni uçuşu kilitli değildir
    SELECT COUNT(*) INTO v_var FROM yerlestirme_ucus
    WHERE aksama_id = p_aksama AND ucus_id NOT IN (SELECT column_value FROM TABLE(v_kilitli));
    IF v_var > 0 THEN
      RAISE_APPLICATION_ERROR(-20012, 'Plan bu arada değişti, yeniden onayla.');
    END IF;
    FOR y IN (SELECT * FROM yerlestirme WHERE aksama_id = p_aksama AND durum = 'oneri' ORDER BY rezervasyon_id)
    LOOP
      -- Yolcu bu arada başka bir planla yer değiştirmiş ya da önceki uçuşu daha da gecikmiş olabilir
      SELECT COUNT(*) INTO v_var FROM rezervasyon_ucus
      WHERE rezervasyon_id = y.rezervasyon_id AND sira = y.bozulan_sira AND ucus_id = y.bozulan_ucus_id;
      IF v_var = 0 THEN
        RAISE_APPLICATION_ERROR(-20012, 'Uçuşlar değişti, plan yeniden yapılmalı.');
      END IF;
      SELECT GREATEST(y.hazir, NVL(MAX(f.tahmini_varis) + AKTARMA_DK / 1440, y.hazir)) INTO v_onceki
      FROM rezervasyon_ucus ru JOIN ucus f ON f.ucus_id = ru.ucus_id
      WHERE ru.rezervasyon_id = y.rezervasyon_id AND ru.sira = y.bozulan_sira - 1;

      -- Yeni yolda olmayan eski koltukları bırak
      UPDATE ucus_koltuk SET rezervasyon_id = NULL
      WHERE rezervasyon_id = y.rezervasyon_id
        AND ucus_id IN (SELECT ucus_id FROM rezervasyon_ucus
                        WHERE rezervasyon_id = y.rezervasyon_id AND sira >= y.bozulan_sira)
        AND ucus_id NOT IN (SELECT ucus_id FROM yerlestirme_ucus
                            WHERE aksama_id = p_aksama AND rezervasyon_id = y.rezervasyon_id);
      DELETE FROM rezervasyon_ucus WHERE rezervasyon_id = y.rezervasyon_id AND sira >= y.bozulan_sira;

      FOR n IN (SELECT yu.sira, f.ucus_id, f.durum, f.tahmini_kalkis, f.tahmini_varis
                FROM yerlestirme_ucus yu JOIN ucus f ON f.ucus_id = yu.ucus_id
                WHERE yu.aksama_id = p_aksama AND yu.rezervasyon_id = y.rezervasyon_id ORDER BY yu.sira)
      LOOP
        IF n.durum = 'iptal' OR n.tahmini_kalkis < v_onceki THEN
          RAISE_APPLICATION_ERROR(-20012, 'Uçuşlar değişti, plan yeniden yapılmalı.');
        END IF;
        SELECT COUNT(*) INTO v_var FROM ucus_koltuk
        WHERE ucus_id = n.ucus_id AND rezervasyon_id = y.rezervasyon_id;
        IF v_var = 0 AND koltuk_ayir(n.ucus_id, y.rezervasyon_id) IS NULL THEN
          RAISE_APPLICATION_ERROR(-20013, 'Önerilen koltuklardan biri doldu, plan yeniden yapılmalı.');
        END IF;
        INSERT INTO rezervasyon_ucus VALUES (y.rezervasyon_id, n.sira, n.ucus_id);
        v_onceki := n.tahmini_varis + AKTARMA_DK / 1440;
      END LOOP;
      UPDATE yerlestirme SET durum = 'uygulandi'
      WHERE aksama_id = p_aksama AND rezervasyon_id = y.rezervasyon_id;
    END LOOP;
    karari_yaz(p_aksama, 'onaylandi', v_kim);
    iz_yaz(p_aksama, 'onay', p_kullanici, v_kim);
  END;

  PROCEDURE reddet(p_aksama NUMBER, p_kullanici NUMBER, p_surum NUMBER DEFAULT NULL) IS
    v_kim kullanici.ad%TYPE := yetkili(p_kullanici, 'amir');
    a aksama%ROWTYPE := taslagi_kilitle(p_aksama);
  BEGIN
    surum_ayni(p_aksama, p_surum);
    karari_yaz(a.aksama_id, 'reddedildi', v_kim);
    iz_yaz(a.aksama_id, 'red', p_kullanici, v_kim);
  END;
END;
/
