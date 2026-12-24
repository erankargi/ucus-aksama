"""Tabloları ve PL/SQL paketini kurar.  python -m app.kur [--sifirla]"""

import os
import re
import sys
from pathlib import Path

import oracledb

from app.giris import deneme_hesaplari
from app.mevzuat import yukle
from app.veritabani import ayarlar

SQL = Path(__file__).resolve().parents[2] / "sql"


def deyimler(dosya: Path) -> list[str]:
    parcalar = re.split(r"^/\s*$", dosya.read_text(encoding="utf-8"), flags=re.MULTILINE)
    return [p.strip() for p in parcalar if re.sub(r"--.*", "", p).strip()]


def deneme_kullanicisi(ad: str) -> None:
    """Test ve ölçüm asıl veriye dokunmasın diye ayrı Oracle kullanıcısı açar ve ortamı ona çevirir."""
    if not re.fullmatch(r"ucus_\w+", ad):
        raise ValueError(ad)
    sifre = os.environ["TEST_USER_PASSWORD"]  # .env'de rastgele üretilir, yalnızca harf ve rakam
    with oracledb.connect(**{**ayarlar(), "user": "system", "password": os.environ["ORACLE_PASSWORD"]}) as b:
        with b.cursor() as c:
            c.execute(f'CREATE USER IF NOT EXISTS {ad} IDENTIFIED BY "{sifre}"')
            c.execute(f"GRANT CONNECT, RESOURCE, CREATE JOB, UNLIMITED TABLESPACE TO {ad}")
    os.environ["APP_USER"], os.environ["APP_USER_PASSWORD"] = ad, sifre


def sifirla(b: oracledb.Connection) -> None:
    with b.cursor() as c:
        c.execute("SELECT table_name FROM user_tables")
        for (ad,) in c.fetchall():
            c.execute(f'DROP TABLE "{ad}" CASCADE CONSTRAINTS PURGE')
        c.execute(
            "SELECT object_type, object_name FROM user_objects WHERE object_type IN ('FUNCTION', 'PACKAGE')"
        )
        for tur, ad in c.fetchall():
            c.execute(f'DROP {tur} "{ad}"')


def kur(b: oracledb.Connection) -> None:
    with b.cursor() as c:
        c.execute("CREATE TABLE IF NOT EXISTS sema_surumu (dosya VARCHAR2(80) PRIMARY KEY)")
        c.execute("SELECT dosya FROM sema_surumu")
        bitenler = {ad for (ad,) in c.fetchall()}
        for dosya in sorted(SQL.glob("[0-9]*.sql")):
            if dosya.name in bitenler:
                continue
            for d in deyimler(dosya):
                c.execute(d)
            c.execute("INSERT INTO sema_surumu VALUES (:1)", [dosya.name])
            b.commit()
        for paket in ("paket.sql", "ambar.sql"):  # paketler her seferinde yenilenir
            for d in deyimler(SQL / paket):
                c.execute(d)
        c.execute("SELECT name, line, text FROM user_errors ORDER BY name, sequence")
        if hatalar := c.fetchall():
            raise RuntimeError("PL/SQL derlenmedi:\n" + "\n".join(f"{a}:{s} {m}" for a, s, m in hatalar))
    yukle(b)
    deneme_hesaplari(b)
    b.commit()


def gece_isini_kur(b: oracledb.Connection) -> None:
    """Her gece 02.00'de (Türkiye) ambara aktarır. Oracle o saatte kapalıysa açılınca çalıştırır."""
    with b.cursor() as c:
        c.execute("SELECT COUNT(*) FROM user_scheduler_jobs WHERE job_name = 'AMBAR_GECE'")
        if (c.fetchone() or (0,))[0]:
            return  # yeniden kurulursa kaçan gecenin çalışması unutulur
        c.execute(
            "BEGIN DBMS_SCHEDULER.CREATE_JOB(job_name => 'AMBAR_GECE', job_type => 'STORED_PROCEDURE',"
            " job_action => 'AMBAR_PKG.GECE', start_date => SYSTIMESTAMP AT TIME ZONE 'Europe/Istanbul',"
            " repeat_interval => 'FREQ=DAILY;BYHOUR=2;BYMINUTE=0;BYSECOND=0', enabled => TRUE); END;"
        )


if __name__ == "__main__":
    with oracledb.connect(**ayarlar()) as baglanti:
        if "--sifirla" in sys.argv:
            sifirla(baglanti)
        kur(baglanti)
        gece_isini_kur(baglanti)
        print("Tablolar ve paket hazır.")
