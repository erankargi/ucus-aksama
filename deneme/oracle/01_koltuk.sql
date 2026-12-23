-- Deneme: aynı koltuk iki yolcuya verilebilir mi?
WHENEVER SQLERROR EXIT FAILURE
SET SERVEROUTPUT ON FEEDBACK OFF

DROP TABLE IF EXISTS deneme_sonuc PURGE;
DROP TABLE IF EXISTS ucus_koltuk PURGE;
DROP TABLE IF EXISTS ucus PURGE;

CREATE TABLE ucus (
  ucus_no  VARCHAR2(10) PRIMARY KEY,
  nereden  CHAR(3) NOT NULL,
  nereye   CHAR(3) NOT NULL,
  kalkis   TIMESTAMP NOT NULL
);

CREATE TABLE ucus_koltuk (
  ucus_no    VARCHAR2(10) NOT NULL REFERENCES ucus,
  koltuk_no  NUMBER(3)    NOT NULL,
  yolcu_id   NUMBER,
  PRIMARY KEY (ucus_no, koltuk_no)
);

-- Bir yolcu aynı uçuşta tek koltuk alır. Oracle, (ucus_no, NULL) satırlarını tekrar
-- sayar; bu yüzden boş koltuklar CASE ile dizinin dışında bırakılır.
CREATE UNIQUE INDEX bir_yolcu_bir_koltuk
  ON ucus_koltuk (CASE WHEN yolcu_id IS NOT NULL THEN ucus_no END, yolcu_id);

-- Her başarılı denemenin kaydı; ucus_koltuk ile karşılaştırılır
CREATE TABLE deneme_sonuc (yolcu_id NUMBER, koltuk_no NUMBER);

CREATE OR REPLACE FUNCTION koltuk_ayir(p_ucus VARCHAR2, p_yolcu NUMBER) RETURN NUMBER IS
  -- SKIP LOCKED: başka bir işlemin tuttuğu koltuğu beklemez, sıradakine geçer
  CURSOR bos IS
    SELECT koltuk_no FROM ucus_koltuk
    WHERE ucus_no = p_ucus AND yolcu_id IS NULL
    FOR UPDATE SKIP LOCKED;
  v_koltuk ucus_koltuk.koltuk_no%TYPE;
BEGIN
  OPEN bos;
  FETCH bos INTO v_koltuk;
  IF bos%NOTFOUND THEN
    CLOSE bos;
    RETURN NULL;  -- boş koltuk yok
  END IF;
  UPDATE ucus_koltuk SET yolcu_id = p_yolcu WHERE CURRENT OF bos;
  CLOSE bos;
  RETURN v_koltuk;
END;
/
SHOW ERRORS

-- Karşılaştırma için bilerek hatalı: kilit yok, aynı koltuğu iki işlem görebilir
CREATE OR REPLACE FUNCTION koltuk_ayir_korumasiz(p_ucus VARCHAR2, p_yolcu NUMBER) RETURN NUMBER IS
  v_koltuk ucus_koltuk.koltuk_no%TYPE;
BEGIN
  SELECT MIN(koltuk_no) INTO v_koltuk FROM ucus_koltuk WHERE ucus_no = p_ucus AND yolcu_id IS NULL;
  UPDATE ucus_koltuk SET yolcu_id = p_yolcu WHERE ucus_no = p_ucus AND koltuk_no = v_koltuk;
  RETURN v_koltuk;
END;
/
SHOW ERRORS

INSERT INTO ucus VALUES ('HV203', 'IST', 'LHR', TIMESTAMP '2027-01-05 19:30:00');
INSERT INTO ucus_koltuk SELECT 'HV203', LEVEL, NULL FROM dual CONNECT BY LEVEL <= 100;
COMMIT;
EXIT
