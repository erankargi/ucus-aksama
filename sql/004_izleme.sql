-- Denetimden geçemeyen ajan cevapları
CREATE TABLE asistan_ret (
  ret_id     NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  aksama_id  NUMBER NOT NULL,
  ajan       VARCHAR2(20) NOT NULL,
  neden      VARCHAR2(400 CHAR) NOT NULL,
  zaman      DATE DEFAULT SYS_EXTRACT_UTC(SYSTIMESTAMP) NOT NULL
)
/
