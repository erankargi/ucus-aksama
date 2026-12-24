"""Bildirim kuyruğu. Mesajlar onayla aynı işlemde yazılır, arka planda birer birer gönderilir.

Gönderim simülasyondur: gerçek yolcu ve adres yoktur, `dene` bazı mesajları bilerek geri çevirir.
"""

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

import oracledb

from app import ajanlar
from app.veritabani import islem, satirlar

BEKLEMELER = (5, 20, 60)  # geçici hatadan sonra yeni denemeye kadar saniye; sonra gönderilemedi sayılır
kayitci = logging.getLogger(__name__)


class GonderimHatasi(Exception):
    def __init__(self, mesaj: str, kalici: bool = False) -> None:
        super().__init__(mesaj)
        self.kalici = kalici  # yeniden denemek işe yaramaz


# Gerçek serviste numara "bunu daha önce aldım mı" anahtarı olurdu: gönderip kaydedemeden kapanırsak
# aynı mesaj ikinci kez gider, servis numaradan tanıyıp yolcuya iletmez.
Gonderici = Callable[[int, int, str], None]


def dene(no: int, deneme: int, metin: str) -> None:
    """Sahte servis: mesajların yaklaşık onda biri ilk seferde takılır, yüzde biri hiç gitmez."""
    time.sleep(0.01)
    if no % 97 == 0:
        raise GonderimHatasi("Yolcunun adresi geçersiz", kalici=True)
    if (no * 7 + deneme * 3) % 10 == 0:
        raise GonderimHatasi("Servis cevap vermedi")


def yazilacak(aksama: dict[str, Any], y: dict[str, Any], cevap: dict[str, Any] | None) -> tuple[str, bool]:
    """Yolcuya gidecek metin ve hazır metin mi: asistan yazamadıysa ya da kapalıysa kodun metni gider."""
    grup = ajanlar.mesaj_grubu(y)
    hazir = not cevap or ajanlar.mesaj_denetle(cevap["metin"], grup) is not None
    metin = ajanlar.hazir_mesaj(grup) if hazir or not cevap else cevap["metin"]
    return ajanlar.mesaj_doldur(metin, aksama, y), hazir


def kuyruga_yaz(b: oracledb.Connection, plan: dict[str, Any], cevaplar: dict[str, dict[str, Any]]) -> None:
    satir = [
        (plan["aksama_id"], y["rezervasyon_id"], *yazilacak(plan, y, cevaplar.get(ajanlar.mesaj_grubu(y))))
        for y in plan["yolcular"]
    ]
    if satir:
        with b.cursor() as c:
            # Yolcunun son aldığı mesaj güncel olmalı: önceki plandan kalan ve gitmemiş mesajlar artık gitmez
            c.executemany(
                "UPDATE bildirim SET durum = 'gecersiz' WHERE rezervasyon_id = :1"
                " AND durum IN ('bekliyor', 'basarisiz')",
                [(s[1],) for s in satir],
            )
            c.executemany(
                "INSERT INTO bildirim (aksama_id, rezervasyon_id, metin, hazir_metin) VALUES (:1, :2, :3, :4)",
                satir,
            )


def ozet(b: oracledb.Connection, aksama_id: int) -> dict[str, Any] | None:
    """Kaç mesaj hangi durumda, hangileri neden gitmedi? Plan onaylanmadıysa None."""
    sayi = satirlar(
        b,
        "SELECT COUNT(*) toplam, COUNT(CASE WHEN durum = 'gonderildi' THEN 1 END) gonderildi,"
        " COUNT(CASE WHEN durum = 'bekliyor' AND deneme = 0 THEN 1 END) bekliyor,"
        " COUNT(CASE WHEN durum = 'bekliyor' AND deneme > 0 THEN 1 END) yeniden_denenecek,"
        " COUNT(CASE WHEN durum = 'basarisiz' THEN 1 END) basarisiz,"
        " COUNT(CASE WHEN durum = 'gecersiz' THEN 1 END) gecersiz,"
        " COUNT(CASE WHEN hazir_metin THEN 1 END) hazir_metin FROM bildirim WHERE aksama_id = :id",
        id=aksama_id,
    )[0]
    return sayi if sayi["toplam"] else None


def durumlar(b: oracledb.Connection, aksama_id: int) -> dict[int, dict[str, Any]]:
    return {
        s.pop("rezervasyon_id"): s
        for s in satirlar(
            b,
            "SELECT rezervasyon_id, durum, deneme, hata, metin, hazir_metin FROM bildirim WHERE aksama_id = :id",
            id=aksama_id,
        )
    }


def yeniden_dene(b: oracledb.Connection, aksama_id: int) -> int:
    with b.cursor() as c:
        c.execute(
            "UPDATE bildirim SET durum = 'bekliyor', deneme = 0, sonraki = SYS_EXTRACT_UTC(SYSTIMESTAMP)"
            " WHERE aksama_id = :1 AND durum = 'basarisiz'",
            [aksama_id],
        )
        return int(c.rowcount)


class Bildirimci:
    """Kuyruğu boşaltan arka plan işçisi. Uygulama iki kopya çalışsa da aynı mesajı ikisi birden almaz."""

    def __init__(self, havuz: oracledb.ConnectionPool, gonder: Gonderici = dene) -> None:
        self.havuz, self.gonder = havuz, gonder
        self.uyan = threading.Event()
        self.dur = threading.Event()
        self.isci = threading.Thread(target=self._calis, name="bildirim", daemon=True)

    def basla(self) -> None:
        self.isci.start()

    def kapat(self) -> None:
        self.dur.set()
        self.uyan.set()
        self.isci.join(timeout=10)

    def uyandir(self) -> None:
        self.uyan.set()

    def _calis(self) -> None:
        while not self.dur.is_set():
            self.uyan.clear()
            try:
                while not self.dur.is_set() and self.bir_mesaj():
                    pass
            except Exception:  # veritabanı bir an koparsa işçi ölmesin
                kayitci.exception("Bildirim gönderilemedi")
            self.uyan.wait(2)

    def bir_mesaj(self) -> bool:
        """Sıradaki mesajı kilitler, gönderir, sonucunu yazar. Bekleyen yoksa False."""
        with islem(self.havuz) as b, b.cursor() as c:
            c.arraysize, c.prefetchrows = 1, 1  # yalnızca alınan satır kilitlensin
            c.execute(
                "SELECT bildirim_id, deneme, metin FROM bildirim"
                " WHERE durum = 'bekliyor' AND sonraki <= SYS_EXTRACT_UTC(SYSTIMESTAMP) FOR UPDATE SKIP LOCKED"
            )
            if (satir := c.fetchone()) is None:
                return False
            no, deneme, metin = satir
            deneme += 1
            try:
                self.gonder(int(no), int(deneme), metin)
            except Exception as h:
                bitti = getattr(h, "kalici", False) or deneme > len(BEKLEMELER)
                c.execute(
                    "UPDATE bildirim SET durum = :durum, deneme = :deneme, hata = :hata,"
                    " sonraki = CAST(SYS_EXTRACT_UTC(SYSTIMESTAMP) AS DATE) + :sn / 86400 WHERE bildirim_id = :no",
                    durum="basarisiz" if bitti else "bekliyor", deneme=deneme, hata=str(h)[:200],
                    sn=0 if bitti else BEKLEMELER[int(deneme) - 1], no=no,
                )  # fmt: skip
            else:
                c.execute(
                    "UPDATE bildirim SET durum = 'gonderildi', deneme = :1, hata = NULL,"
                    " gonderim = SYS_EXTRACT_UTC(SYSTIMESTAMP) WHERE bildirim_id = :2",
                    [deneme, no],
                )
            return True
