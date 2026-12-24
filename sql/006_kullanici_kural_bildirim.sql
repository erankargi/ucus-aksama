-- Giriş yapan kişiler. Yetkiyi API de paket de ayrıca denetler.
CREATE TABLE kullanici (
  kullanici_id   NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kullanici_adi  VARCHAR2(40 CHAR) NOT NULL UNIQUE,
  ad             VARCHAR2(80 CHAR) NOT NULL,
  rol            VARCHAR2(10) NOT NULL CHECK (rol IN ('operator', 'amir', 'izleyici')),
  sifre_ozeti    VARCHAR2(200) NOT NULL,  -- scrypt; şifrenin kendisi hiçbir yerde durmaz
  aktif          BOOLEAN DEFAULT TRUE NOT NULL
)
/
-- Tarayıcıdaki oturum anahtarının yalnızca özeti durur; tablo sızsa da oturum açılamaz
CREATE TABLE oturum (
  ozet          VARCHAR2(64) PRIMARY KEY,
  kullanici_id  NUMBER NOT NULL REFERENCES kullanici,
  bitis         DATE NOT NULL
)
/
CREATE TABLE giris_denemesi (
  kullanici_adi  VARCHAR2(40 CHAR) PRIMARY KEY,
  yanlis         NUMBER NOT NULL,
  kilit_bitis    DATE
)
/
-- Tazminat kuralının yürürlük tarihine göre sürümleri. Yönetmelik değişince yeni satır eklenir, eskisi değişmez.
-- gecikme_siniri_dk boşsa o dönemde gecikme için tazminat yoktur.
CREATE IMMUTABLE TABLE kural_surumu (
  kural_no           NUMBER PRIMARY KEY,
  baslangic          DATE NOT NULL UNIQUE,  -- Türkiye tarihi
  kaynak             VARCHAR2(200 CHAR) NOT NULL,
  ic_hat_avro        NUMBER NOT NULL,
  kisa_avro          NUMBER NOT NULL,  -- dış hat, 1500 km'ye kadar
  orta_avro          NUMBER NOT NULL,  -- 1500-3500 km
  uzun_avro          NUMBER NOT NULL,  -- 3500 km'den uzun
  gecikme_siniri_dk  NUMBER
) NO DROP UNTIL 0 DAYS IDLE NO DELETE LOCKED VERSION "v2"
/
INSERT INTO kural_surumu VALUES
  (1, DATE '2012-01-01', '3.12.2011 tarihli ve 28131 sayılı Resmî Gazete', 100, 250, 400, 600, NULL)
/
INSERT INTO kural_surumu VALUES
  (2, DATE '2024-12-10', '10.12.2024 tarihli ve 32748 sayılı Resmî Gazete', 100, 250, 400, 600, 180)
/
ALTER TABLE aksama ADD (kural_no NUMBER REFERENCES kural_surumu, hazirlayan_id NUMBER REFERENCES kullanici)
/
UPDATE aksama SET kural_no = 2
/
ALTER TABLE denetim_izi ADD (kullanici_id NUMBER)
/
-- Yolcuya gidecek mesajlar. Onayla aynı işlemde yazılır: onay geri alınırsa mesaj da yoktur.
CREATE TABLE bildirim (
  bildirim_id     NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  aksama_id       NUMBER NOT NULL REFERENCES aksama,
  rezervasyon_id  NUMBER NOT NULL REFERENCES rezervasyon,
  metin           VARCHAR2(4000) NOT NULL,
  hazir_metin     BOOLEAN NOT NULL,  -- asistan yazamadı, kodun metni gitti
  durum           VARCHAR2(12) DEFAULT 'bekliyor' NOT NULL
                  -- gecersiz: gitmeden önce yolcunun planı yeniden değişti
                  CHECK (durum IN ('bekliyor', 'gonderildi', 'basarisiz', 'gecersiz')),
  deneme          NUMBER DEFAULT 0 NOT NULL,
  sonraki         DATE DEFAULT SYS_EXTRACT_UTC(SYSTIMESTAMP) NOT NULL,
  hata            VARCHAR2(200 CHAR),
  gonderim        DATE,
  UNIQUE (aksama_id, rezervasyon_id)
)
/
CREATE INDEX bildirim_sira ON bildirim (durum, sonraki)
/
CREATE INDEX bildirim_yolcu ON bildirim (rezervasyon_id)
/
