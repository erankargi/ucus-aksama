-- Veri ambarı: raporlar günlük tablolara değil bunlara bakar. Günler Türkiye saatine göre.
CREATE TABLE ambar_tarih (
  tarih_id     NUMBER(8) PRIMARY KEY,  -- 20270105
  gun          DATE NOT NULL UNIQUE,
  yil          NUMBER(4) NOT NULL,
  ay           NUMBER(2) NOT NULL,
  hafta_gunu   NUMBER(1) NOT NULL,     -- 1 pazartesi
  gun_adi      VARCHAR2(20 CHAR) NOT NULL
)
/
CREATE TABLE ambar_hat (
  hat_id       NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  nereden      CHAR(3) NOT NULL,
  nereye       CHAR(3) NOT NULL,
  ad           VARCHAR2(130 CHAR) NOT NULL,
  ic_hat       BOOLEAN NOT NULL,
  mesafe_km    NUMBER(5) NOT NULL,
  UNIQUE (nereden, nereye)
)
/
CREATE TABLE ambar_ucus (
  tarih_id     NUMBER(8) NOT NULL REFERENCES ambar_tarih,
  hat_id       NUMBER NOT NULL REFERENCES ambar_hat,
  sefer        NUMBER NOT NULL,
  iptal        NUMBER NOT NULL,
  geciken      NUMBER NOT NULL,
  PRIMARY KEY (tarih_id, hat_id)
)
/
-- Her aksama bir satır. Aynı uçuş birden çok kez aksayabilir; yolcu yalnızca onaylanan son planda sayılır,
-- yoksa tazminatı iki kez toplanır.
CREATE TABLE ambar_aksama (
  aksama_id            NUMBER PRIMARY KEY,
  tarih_id             NUMBER(8) NOT NULL REFERENCES ambar_tarih,
  hat_id               NUMBER NOT NULL REFERENCES ambar_hat,
  tur                  VARCHAR2(10) NOT NULL,
  neden                VARCHAR2(20) NOT NULL,
  durum                VARCHAR2(12) NOT NULL,
  gecikme_dk           NUMBER(5),
  karar_dk             NUMBER,
  etkilenen            NUMBER NOT NULL,
  yeni_ucus_gereken    NUMBER NOT NULL,
  yerlesen             NUMBER NOT NULL,
  bekleme_dk           NUMBER NOT NULL,  -- yerleşenlerin toplamı: eski kalkıştan yeni kalkışa
  gec_varis_dk         NUMBER NOT NULL,  -- yerleşenlerin toplamı: ilk plandaki varışa göre
  tazminat_alan        NUMBER NOT NULL,
  tazminat_avro        NUMBER NOT NULL,
  tazminat_en_az_avro  NUMBER NOT NULL,  -- madde 8/3 indirimi kullanılırsa
  tutari_belirsiz      NUMBER NOT NULL,  -- yeni uçuşu bulunamayan yolcu
  otel                 NUMBER NOT NULL
)
/
CREATE TABLE ambar_aktarim (
  aktarim_id   NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  basladi      DATE DEFAULT SYS_EXTRACT_UTC(SYSTIMESTAMP) NOT NULL,
  bitti        DATE,
  aksama       NUMBER,
  hata         VARCHAR2(400 CHAR)
)
/
