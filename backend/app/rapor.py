"""Ambar raporlarını ya da izleme tablolarını yazdırır.  python -m app.rapor [aktar | ornek | izleme]

aktar: geceyi beklemeden ambarı günceller. ornek: ayrı kullanıcıda uydurma aksamalar üretip raporlar.
"""

import random
import sys
from datetime import date, timedelta
from typing import Any

import oracledb

from app.kur import SQL, deneme_kullanicisi, kur, sifirla
from app.veri import doldur
from app.veritabani import ayarlar, satirlar

NEDENLER = {"teknik": 4, "operasyonel": 4, "hava": 3, "grev": 1, "guvenlik": 1}


def raporlar(b: oracledb.Connection, klasor: str = "raporlar") -> dict[str, list[dict[str, Any]]]:
    """Rapor başlığı ve satırları. Başlık, SQL dosyasının ilk satırındaki açıklamadır."""
    sonuc = {}
    for dosya in sorted((SQL / klasor).glob("*.sql")):
        metin = dosya.read_text(encoding="utf-8")
        with b.cursor() as c:
            c.execute(metin)
            adlar = [s[0] for s in c.description or []]
            sonuc[metin.split("\n", 1)[0].removeprefix("-- ")] = [dict(zip(adlar, s, strict=True)) for s in c]
    return sonuc


def tablo(satir: list[dict[str, Any]]) -> str:
    if not satir:
        return "(kayıt yok)"
    hucreler = [list(satir[0]), *[["" if d is None else str(d) for d in s.values()] for s in satir]]
    en = [max(len(s[i]) for s in hucreler) for i in range(len(hucreler[0]))]
    sayi = [isinstance(d, int | float) for d in satir[0].values()]
    yaz = [
        "  ".join(h.rjust(e) if n else h.ljust(e) for h, e, n in zip(s, en, sayi, strict=True)).rstrip()
        for s in hucreler
    ]
    return "\n".join([yaz[0], "  ".join("-" * e for e in en), *yaz[1:]])


def ornek_uret(b: oracledb.Connection, adet: int, tohum: int = 7) -> None:
    """Rastgele uçuşları iptal eder ya da geciktirir ve planlarını onaylar."""
    r = random.Random(tohum)  # noqa: S311  şifreleme değil, örnek veri
    with b.cursor() as c:
        c.execute("SELECT ucus_id, kalkis FROM ucus ORDER BY ucus_id")
        ucuslar = c.fetchall()
        c.execute("SELECT kullanici_id FROM kullanici WHERE rol = 'amir'")
        ((amir, *_), *_) = c.fetchall()
        for ucus, kalkis in r.sample(ucuslar, adet):
            iptal = r.random() < 0.25
            gecikme = None if iptal else r.choice([30, 45, 60, 90, 120, 180, 240, 320])
            neden = r.choices(list(NEDENLER), list(NEDENLER.values()))[0]
            no = c.callfunc(
                "aksama_pkg.planla",
                oracledb.NUMBER,
                [ucus, "iptal" if iptal else "gecikme", gecikme, neden, kalkis - timedelta(hours=3)],
            )
            c.callproc("aksama_pkg.onayla", [no, amir])
    b.commit()


def yazdir(b: oracledb.Connection, klasor: str) -> None:
    for baslik, satir in raporlar(b, klasor).items():
        print(f"\n{baslik}\n{tablo(satir)}")


def main(istek: str) -> None:
    if istek == "ornek":
        deneme_kullanicisi("ucus_ornek")
    with oracledb.connect(**ayarlar()) as b:
        if istek == "ornek":
            sifirla(b)
            kur(b)
            doldur(b, date(2027, 1, 5))
            ornek_uret(b, 60)
            print("Uydurma veriyle örnek: 380 uçuştan 60'ı aksatıldı.")
        if istek == "izleme":
            yazdir(b, "izleme")
            return
        if istek:
            with b.cursor() as c:
                c.callproc("ambar_pkg.gece")
        son = satirlar(b, "SELECT MAX(bitti) + 3/24 son FROM ambar_aktarim WHERE hata IS NULL")[0]["son"]
        print(f"Ambar son güncelleme: {son:%d.%m.%Y %H:%M}" if son else "Ambar henüz hiç dolmadı.")
        yazdir(b, "raporlar")


if __name__ == "__main__":
    main(sys.argv[1] if sys.argv[1:] and sys.argv[1] in ("aktar", "ornek", "izleme") else "")
