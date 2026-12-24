"""Giriş, oturum ve roller. Şifre scrypt özetiyle, oturum anahtarı SHA-256 özetiyle durur; kendileri kaydedilmez."""

import contextlib
import csv
import hashlib
import hmac
import secrets
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any, NamedTuple

import oracledb
from fastapi import Depends, HTTPException, Request

from app.veritabani import islem, satirlar

HESAPLAR = Path(__file__).resolve().parents[2] / "veri" / "deneme_hesaplari.csv"
CEREZ = "oturum"
SURE = timedelta(hours=8)
EN_FAZLA_YANLIS = 5
KILIT_DK = 5
YANLIS = "Kullanıcı adı ya da şifre yanlış."


def ozetle(sifre: str, tuz: bytes | None = None) -> str:
    tuz = tuz or secrets.token_bytes(16)
    ozet = hashlib.scrypt(sifre.encode(), salt=tuz, n=2**14, r=8, p=1)
    return f"{tuz.hex()}${ozet.hex()}"


def dogru_mu(sifre: str, kayitli: str) -> bool:
    return hmac.compare_digest(ozetle(sifre, bytes.fromhex(kayitli.split("$")[0])), kayitli)


OLMAYAN = ozetle(secrets.token_hex(16))  # olmayan kullanıcıda da aynı süre harcanır, adın varlığı anlaşılmaz


def deneme_hesaplari(b: oracledb.Connection) -> None:
    """Hiç kullanıcı yoksa deneme hesaplarını açar."""
    if satirlar(b, "SELECT 1 FROM kullanici FETCH FIRST 1 ROW ONLY"):
        return
    with HESAPLAR.open(encoding="utf-8") as d, b.cursor() as c:
        c.executemany(
            "INSERT INTO kullanici (kullanici_adi, ad, rol, sifre_ozeti) VALUES (:1, :2, :3, :4)",
            [(h["kullanici_adi"], h["ad"], h["rol"], ozetle(h["sifre"])) for h in csv.DictReader(d)],
        )


class Sonuc(NamedTuple):
    kod: int
    mesaj: str = ""
    kullanici: dict[str, Any] | None = None
    anahtar: str = ""


def _anahtar_ozeti(anahtar: str) -> str:
    return hashlib.sha256(anahtar.encode()).hexdigest()


def gir(b: oracledb.Connection, kullanici_adi: str, sifre: str) -> Sonuc:
    """Hata fırlatmaz: yanlış deneme sayısı da kaydedilmeli, hata işlemi geri alırdı."""
    ad = kullanici_adi.strip().lower()
    if not ad:  # Oracle boş metni NULL sayar
        return Sonuc(401, YANLIS)
    with b.cursor() as c:
        # Aynı ada gelen denemeler satır kilidinde sıraya girer; aynı anda çok istekle sınır aşılamaz
        with contextlib.suppress(oracledb.IntegrityError):  # satırı bu sırada başka istek açtı
            c.execute(
                "INSERT INTO giris_denemesi SELECT :ad, 0, NULL FROM dual"
                " WHERE NOT EXISTS (SELECT 1 FROM giris_denemesi WHERE kullanici_adi = :ad)",
                ad=ad,
            )
        c.execute(
            "UPDATE giris_denemesi SET yanlis = CASE WHEN kilit_bitis <= SYS_EXTRACT_UTC(SYSTIMESTAMP)"
            " THEN 0 ELSE yanlis END WHERE kullanici_adi = :ad",
            ad=ad,
        )
        deneme = satirlar(b, "SELECT yanlis FROM giris_denemesi WHERE kullanici_adi = :ad", ad=ad)[0]
        if deneme["yanlis"] >= EN_FAZLA_YANLIS:
            return Sonuc(429, f"Çok fazla yanlış deneme. {KILIT_DK} dakika sonra yeniden dene.")
        kisi = satirlar(
            b,
            "SELECT kullanici_id, ad, rol, sifre_ozeti FROM kullanici WHERE kullanici_adi = :ad AND aktif",
            ad=ad,
        )
        if not dogru_mu(sifre, kisi[0]["sifre_ozeti"] if kisi else OLMAYAN) or not kisi:
            c.execute(
                "UPDATE giris_denemesi SET yanlis = yanlis + 1,"
                " kilit_bitis = CAST(SYS_EXTRACT_UTC(SYSTIMESTAMP) AS DATE) + :dk / 1440 WHERE kullanici_adi = :ad",
                dk=KILIT_DK, ad=ad,
            )  # fmt: skip
            return Sonuc(401, YANLIS)
        # Satır silinmez: aynı anda giren ikinci istek onun kilidinde bekliyor olabilir
        c.execute("UPDATE giris_denemesi SET yanlis = 0, kilit_bitis = NULL WHERE kullanici_adi = :ad", ad=ad)
        c.execute("DELETE FROM oturum WHERE bitis <= SYS_EXTRACT_UTC(SYSTIMESTAMP)")
        anahtar = secrets.token_urlsafe(32)
        c.execute(
            "INSERT INTO oturum VALUES (:ozet, :kim, CAST(SYS_EXTRACT_UTC(SYSTIMESTAMP) AS DATE) + :gun)",
            ozet=_anahtar_ozeti(anahtar), kim=kisi[0]["kullanici_id"], gun=SURE / timedelta(days=1),
        )  # fmt: skip
    return Sonuc(200, kullanici={a: kisi[0][a] for a in ("kullanici_id", "ad", "rol")}, anahtar=anahtar)


def cik(b: oracledb.Connection, anahtar: str) -> None:
    with b.cursor() as c:
        c.execute("DELETE FROM oturum WHERE ozet = :1", [_anahtar_ozeti(anahtar)])


def oturumdaki(istek: Request) -> dict[str, Any]:
    """Oturumu açık kişi. Rolü her istekte yeniden okunur: hesabı kapatılan hemen dışarıda kalır."""
    anahtar = istek.cookies.get(CEREZ)
    if anahtar:
        with islem(istek.app.state.havuz) as b:
            bulunan = satirlar(
                b,
                "SELECT k.kullanici_id, k.ad, k.rol FROM oturum o JOIN kullanici k ON k.kullanici_id = o.kullanici_id"
                " WHERE o.ozet = :ozet AND o.bitis > SYS_EXTRACT_UTC(SYSTIMESTAMP) AND k.aktif",
                ozet=_anahtar_ozeti(anahtar),
            )
        if bulunan:
            return bulunan[0]
    raise HTTPException(401, "Önce giriş yap.")


def rol(*izinli: str) -> Callable[..., dict[str, Any]]:
    def denetle(kisi: dict[str, Any] = Depends(oturumdaki)) -> dict[str, Any]:  # noqa: B008
        if kisi["rol"] not in izinli:
            raise HTTPException(403, "Bu işlem için yetkin yok.")
        return kisi

    return denetle
