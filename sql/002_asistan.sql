CREATE TABLE mevzuat (
  madde   VARCHAR2(10) PRIMARY KEY,
  baslik  VARCHAR2(200 CHAR) NOT NULL,
  metin   VARCHAR2(4000) NOT NULL,
  vektor  VECTOR(768, FLOAT32)
)
/
-- Yapay zekâ modeline giden her istek
CREATE TABLE model_istegi (
  istek_id      NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  aksama_id     NUMBER,
  ajan          VARCHAR2(20) NOT NULL,
  model         VARCHAR2(60) NOT NULL,
  sure_ms       NUMBER NOT NULL,
  girdi_token   NUMBER,
  cikti_token   NUMBER,
  hata          VARCHAR2(400 CHAR),
  zaman         DATE DEFAULT SYS_EXTRACT_UTC(SYSTIMESTAMP) NOT NULL
)
/
