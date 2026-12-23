"""Küçük deneme: bir uçuş gecikince kim aktarmasını kaçırır, kime nerede yer var?

Yapay zekâ ve veritabanı yok, yalnızca Python. Uçuşlar ve yolcular sahte.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from math import acos, cos, radians, sin

AKTARMA_DK = 60  # Varsayım: iki uçuş arasında en az bu kadar süre gerekir

# Havalimanı: (enlem, boylam, ülke). Koordinatlar yaklaşık.
HAVALIMANI = {
    "IST": (41.28, 28.75, "TR"),
    "ADB": (38.29, 27.16, "TR"),
    "AYT": (36.90, 30.80, "TR"),
    "LHR": (51.47, -0.46, "GB"),
    "FRA": (50.03, 8.57, "DE"),
    "ATH": (37.94, 23.94, "GR"),
    "JFK": (40.64, -73.78, "US"),
}


@dataclass
class Ucus:
    no: str
    nereden: str
    nereye: str
    kalkis: datetime
    varis: datetime
    koltuk: int
    dolu: int = 0
    gecikme: timedelta = timedelta()
    iptal: bool = False

    @property
    def yeni_kalkis(self):
        return self.kalkis + self.gecikme

    @property
    def yeni_varis(self):
        return self.varis + self.gecikme

    @property
    def bos(self):
        return self.koltuk - self.dolu


@dataclass
class Yolcu:
    ad: str
    ucuslar: list = field(default_factory=list)  # uçuş numaraları, sırayla
    oncelikli: bool = False  # hareket kısıtı var ya da tek başına uçan çocuk


@dataclass
class Oneri:
    yolcu: Yolcu
    eski: Ucus
    yeni: Ucus | None  # None: uygun koltuk yok, çalışan karar verir

    @property
    def gec_varis(self):
        """Yolcu son varış yerine planlanandan ne kadar geç ulaşıyor?"""
        return self.yeni.yeni_varis - self.eski.varis if self.yeni else None


def yetisir(gelen, giden):
    sure = giden.yeni_kalkis - gelen.yeni_varis
    return not giden.iptal and sure >= timedelta(minutes=AKTARMA_DK)


def etkilenenler(ucuslar, yolcular):
    """Yeni uçuş gereken yolcular: (yolcu, bozulan uçuş, bu uçuştan önceki uçuş)."""
    sonuc = []
    for y in yolcular:
        onceki = None
        for no in y.ucuslar:
            u = ucuslar[no]
            if u.iptal or (onceki and not yetisir(onceki, u)):
                sonuc.append((y, u, onceki))
                break
            onceki = u
    return sonuc


def yerlestir(ucuslar, yolcular):
    """Plan önerir, hiçbir şeyi uygulamaz. Bozulan uçuş yolcunun son uçuşu olmalı."""
    bos = {no: u.bos for no, u in ucuslar.items()}
    # Önce öncelikli yolcular, sonra planlanan varışı erken olanlar
    sira = sorted(etkilenenler(ucuslar, yolcular), key=lambda e: (not e[0].oncelikli, e[1].varis, e[0].ad))
    plan = []
    for yolcu, eski, onceki in sira:
        if yolcu.ucuslar[-1] != eski.no:
            plan.append(Oneri(yolcu, eski, None))  # ilk bacak iptal: bu denemede çözülmüyor
            continue
        adaylar = [
            u for u in ucuslar.values()
            if u.no != eski.no and not u.iptal and bos[u.no] > 0
            and (u.nereden, u.nereye) == (eski.nereden, eski.nereye)
            and u.yeni_kalkis >= eski.kalkis
            and (onceki is None or yetisir(onceki, u))
        ]
        yeni = min(adaylar, key=lambda u: u.yeni_varis, default=None)
        if yeni:
            bos[yeni.no] -= 1
        plan.append(Oneri(yolcu, eski, yeni))
    return plan


def mesafe_km(a, b):
    (e1, b1, _), (e2, b2, _) = HAVALIMANI[a], HAVALIMANI[b]
    e1, b1, e2, b2 = map(radians, (e1, b1, e2, b2))
    return 6371 * acos(min(1, sin(e1) * sin(e2) + cos(e1) * cos(e2) * cos(b1 - b2)))


def gecikme_tazminati(nereden, nereye, gec_varis, neden):
    """SHY-YOLCU madde 7/3 ve 8/1. Avro döner."""
    if neden not in ("teknik", "operasyonel") or gec_varis < timedelta(hours=3):
        return 0
    if HAVALIMANI[nereden][2] == HAVALIMANI[nereye][2]:
        return 100
    km = mesafe_km(nereden, nereye)
    return 250 if km <= 1500 else 400 if km <= 3500 else 600
