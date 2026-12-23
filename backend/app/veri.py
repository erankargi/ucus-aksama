"""Hayalî bir havayolunun uçuşlarını ve yolcularını üretir.  python -m app.veri [başlangıç günü]

Aynı gün için hep aynı veri çıkar. Havalimanları gerçek (koordinatlar yaklaşık), gerisi uydurma.
"""

import random
import sys
from datetime import date, datetime, timedelta

import oracledb

from app.veritabani import ayarlar

MERKEZ = "IST"
GUN = 5
AKTARMA = timedelta(minutes=60)

# kod: (şehir, ülke, enlem, boylam, İstanbul'dan uçuş dakikası, günlük sefer, taban bilet ücreti)
HAVALIMANLARI: dict[str, tuple[str, str, float, float, int, int, int]] = {
    "IST": ("İstanbul", "TR", 41.2753, 28.7519, 0, 0, 0),
    "ADB": ("İzmir", "TR", 38.2924, 27.1570, 70, 5, 60),
    "ESB": ("Ankara", "TR", 40.1281, 32.9951, 70, 5, 55),
    "AYT": ("Antalya", "TR", 36.8987, 30.8005, 80, 4, 65),
    "TZX": ("Trabzon", "TR", 40.9951, 39.7897, 105, 3, 70),
    "GZT": ("Gaziantep", "TR", 36.9472, 37.4787, 105, 3, 70),
    "ATH": ("Atina", "GR", 37.9364, 23.9445, 95, 3, 140),
    "FRA": ("Frankfurt", "DE", 50.0333, 8.5706, 195, 3, 210),
    "LHR": ("Londra", "GB", 51.4706, -0.4619, 250, 3, 240),
    "CDG": ("Paris", "FR", 49.0128, 2.5500, 225, 3, 220),
    "FCO": ("Roma", "IT", 41.8003, 12.2389, 165, 2, 180),
    "DXB": ("Dubai", "AE", 25.2528, 55.3644, 270, 2, 280),
    "JFK": ("New York", "US", 40.6398, -73.7789, 660, 2, 620),
}
UCAKLAR = {1: ("Dar gövde", 180), 2: ("Geniş gövde", 300)}
AD = "Ada Alp Aras Asya Barış Bora Ceren Can Deniz Defne Ece Efe Ela Emre Eylül Kaan Mert Naz Selin".split()
SOYAD = (
    "Akın Aydın Bulut Çınar Demir Doğan Güneş Kaya Koç Korkmaz Öztürk Polat Şahin Tekin Yalçın Yıldız".split()
)


def doldur(b: oracledb.Connection, baslangic: date, tohum: int = 7) -> dict[str, int]:
    r = random.Random(tohum)
    ucuslar: list[tuple[int, str, int, str, str, datetime, datetime]] = []
    for g in range(GUN):
        no = 100
        for kod, (_, _, _, _, sure, sefer, _) in HAVALIMANLARI.items():
            for s in range(sefer):
                no += 2
                ucak = 2 if sure > 400 else 1
                # Gidişler 05:00-20:00 UTC arasına yayılır, dönüş iki saat sonra kalkar
                kalkis = datetime(baslangic.year, baslangic.month, baslangic.day, 5) + timedelta(
                    days=g, minutes=s * (900 // sefer) + r.randrange(0, 60, 5)
                )
                varis = kalkis + timedelta(minutes=sure)
                donus = varis + timedelta(minutes=120)
                ucuslar.append((len(ucuslar) + 1, f"HV{no}", ucak, MERKEZ, kod, kalkis, varis))
                donus_varis = donus + timedelta(minutes=sure)
                ucuslar.append((len(ucuslar) + 1, f"HV{no + 1}", ucak, kod, MERKEZ, donus, donus_varis))

    bos = {u[0]: list(range(1, UCAKLAR[u[2]][1] + 1)) for u in ucuslar}
    hedef = {u[0]: round(len(bos[u[0]]) * r.uniform(0.72, 0.97)) for u in ucuslar}  # doluluk
    giden: dict[str, list[tuple[int, str, int, str, str, datetime, datetime]]] = {}
    for u in ucuslar:
        if u[3] == MERKEZ:
            giden.setdefault(u[4], []).append(u)

    yolcular: list[tuple[int, str, str]] = []
    rezervasyonlar: list[tuple[int, int, str, str, datetime, float]] = []
    bacaklar: list[tuple[int, int, int]] = []
    koltuklar: list[tuple[int, int, int]] = []

    def dolu(ucus_id: int) -> int:
        return UCAKLAR[ucuslar[ucus_id - 1][2]][1] - len(bos[ucus_id])

    def ekle(yol: list[tuple[int, str, int, str, str, datetime, datetime]]) -> None:
        kimlik = len(yolcular) + 1
        ihtiyac = r.choices(["yok", "hareket_kisitli", "yalniz_cocuk"], [97, 2, 1])[0]
        ucret = sum(HAVALIMANLARI[u[4] if u[3] == MERKEZ else u[3]][6] for u in yol) * r.uniform(0.7, 1.6)
        yolcular.append((kimlik, f"{r.choice(AD)} {r.choice(SOYAD)}", ihtiyac))
        rezervasyonlar.append((kimlik, kimlik, yol[0][3], yol[-1][4], yol[-1][6], round(ucret, 2)))
        for sira, u in enumerate(yol, 1):
            bacaklar.append((kimlik, sira, u[0]))
            koltuklar.append((kimlik, u[0], bos[u[0]].pop(r.randrange(len(bos[u[0]])))))

    # Önce aktarmalılar: gelen uçakların yaklaşık %40'ı 1-5 saat içinde başka uçağa biner
    for gelen in [u for u in ucuslar if u[4] == MERKEZ]:
        for _ in range(round(hedef[gelen[0]] * 0.4)):
            uygun = [
                u for kod, liste in giden.items() if kod != gelen[3] for u in liste
                if AKTARMA <= u[5] - gelen[6] <= timedelta(hours=5) and dolu(u[0]) < hedef[u[0]]
            ]  # fmt: skip
            if uygun:
                ekle([gelen, r.choice(uygun)])
    for u in ucuslar:
        while dolu(u[0]) < hedef[u[0]]:
            ekle([u])

    with b.cursor() as c:
        c.executemany(
            "INSERT INTO havalimani VALUES (:1, :2, :3, :4, :5)",
            [(kod, *h[:4]) for kod, h in HAVALIMANLARI.items()],
        )
        c.executemany("INSERT INTO ucak VALUES (:1, :2, :3)", [(k, *u) for k, u in UCAKLAR.items()])
        c.executemany(
            "INSERT INTO ucus (ucus_id, ucus_no, ucak_id, nereden, nereye, kalkis, varis)"
            " VALUES (:1, :2, :3, :4, :5, :6, :7)",
            ucuslar,
        )
        c.executemany("INSERT INTO yolcu VALUES (:1, :2, :3)", yolcular)
        c.executemany("INSERT INTO rezervasyon VALUES (:1, :2, :3, :4, :5, :6)", rezervasyonlar)
        c.executemany("INSERT INTO rezervasyon_ucus VALUES (:1, :2, :3)", bacaklar)
        c.execute(
            "INSERT INTO ucus_koltuk (ucus_id, koltuk_no)"
            " SELECT u.ucus_id, s.no FROM ucus u JOIN ucak k ON k.ucak_id = u.ucak_id"
            " JOIN (SELECT LEVEL no FROM dual CONNECT BY LEVEL <= 300) s ON s.no <= k.koltuk"
        )
        c.executemany(
            "UPDATE ucus_koltuk SET rezervasyon_id = :1 WHERE ucus_id = :2 AND koltuk_no = :3", koltuklar
        )
    b.commit()
    aktarmali = len(bacaklar) - len(yolcular)
    return {"ucus": len(ucuslar), "yolcu": len(yolcular), "aktarmali": aktarmali}


if __name__ == "__main__":
    gun = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else date.today() + timedelta(days=1)
    with oracledb.connect(**ayarlar()) as baglanti:
        with baglanti.cursor() as imlec:
            imlec.execute("SELECT COUNT(*) FROM ucus")
            if (imlec.fetchone() or (0,))[0]:
                sys.exit("Veri zaten var. Baştan başlamak için önce: python -m app.kur --sifirla")
        print(doldur(baglanti, gun))
