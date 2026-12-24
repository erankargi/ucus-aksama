-- Kim, ne zaman, neye karar verdi? IMMUTABLE: Oracle bu tabloda satır değiştirmeye ve silmeye izin vermez.
-- "NO DROP UNTIL 0 DAYS": testler şemayı baştan kurabilsin diye tablonun tamamı kaldırılabilir.
-- "v2": giriş sistemi gelirse kullanıcı numarası için sütun eklenebilir; ilk sürüm buna izin vermiyor.
CREATE IMMUTABLE TABLE denetim_izi (
  iz_id           NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  aksama_id       NUMBER NOT NULL,
  olay            VARCHAR2(12) NOT NULL CHECK (olay IN ('plan', 'degisiklik', 'onay', 'red', 'eskidi')),
  kim             VARCHAR2(80 CHAR),
  rezervasyon_id  NUMBER,
  eski_yol        VARCHAR2(40),
  yeni_yol        VARCHAR2(40),
  ayrinti         VARCHAR2(400 CHAR),
  zaman           DATE DEFAULT SYS_EXTRACT_UTC(SYSTIMESTAMP) NOT NULL,
  CHECK (olay IN ('plan', 'eskidi') OR kim IS NOT NULL)
) NO DROP UNTIL 0 DAYS IDLE NO DELETE LOCKED VERSION "v2"
/
CREATE INDEX denetim_izi_plan ON denetim_izi (aksama_id)
/
