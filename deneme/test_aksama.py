import random
import unittest
from collections import Counter
from datetime import datetime, timedelta

from aksama import AKTARMA_DK, Ucus, Yolcu, etkilenenler, gecikme_tazminati, yerlestir
from ornek import senaryo

S = lambda h: timedelta(hours=h)


class Ornek(unittest.TestCase):
    def setUp(self):
        self.ucuslar, self.yolcular = senaryo()

    def test_gecikme_yoksa_kimse_oynatilmaz(self):
        self.assertEqual(yerlestir(self.ucuslar, self.yolcular), [])

    def test_yetisen_oynatilmaz_kaciran_atlanmaz(self):
        self.ucuslar["HV101"].gecikme = timedelta(minutes=50)
        adlar = Counter(o.yolcu.ad.rsplit(" ", 1)[0] for o in yerlestir(self.ucuslar, self.yolcular))
        self.assertEqual(adlar, {"Londra": 12, "New York": 3})

    def test_tam_sinirda_yetisir(self):
        self.ucuslar["HV101"].gecikme = timedelta(minutes=20)  # HV201 için tam 60 dakika kalır
        self.assertEqual(etkilenenler(self.ucuslar, self.yolcular), [])
        self.ucuslar["HV101"].gecikme = timedelta(minutes=21)
        self.assertEqual(len(etkilenenler(self.ucuslar, self.yolcular)), 12)

    def test_oncelikli_erken_ucusa(self):
        self.ucuslar["HV101"].gecikme = timedelta(minutes=50)
        yeni = {o.yolcu.ad: o.yeni.no for o in yerlestir(self.ucuslar, self.yolcular) if o.yeni}
        self.assertEqual((yeni["Londra 07"], yeni["Londra 11"]), ("HV203", "HV203"))

    def test_iptalde_ucaktaki_herkes(self):
        self.ucuslar["HV301"].iptal = True
        self.assertEqual(len(etkilenenler(self.ucuslar, self.yolcular)), 8)


class Tazminat(unittest.TestCase):
    """Beklenen değerler yönetmelikten elle çıkarıldı (madde 7/3 ve 8/1)."""

    def test_tutarlar(self):
        for nereden, nereye, beklenen in [("ADB", "IST", 100), ("IST", "ATH", 250), ("IST", "LHR", 400), ("IST", "JFK", 600)]:
            self.assertEqual(gecikme_tazminati(nereden, nereye, S(3), "teknik"), beklenen)

    def test_odenmeyen(self):
        self.assertEqual(gecikme_tazminati("IST", "LHR", timedelta(hours=2, minutes=59), "teknik"), 0)
        self.assertEqual(gecikme_tazminati("IST", "LHR", S(6), "hava"), 0)


class Rastgele(unittest.TestCase):
    def test_500_senaryo(self):
        r = random.Random(42)
        kacan = 0
        for _ in range(500):
            t0 = datetime(2027, 1, 5, 8)
            u = {}
            for i in range(4):
                k = t0 + timedelta(minutes=r.randint(0, 300))
                u[f"G{i}"] = Ucus(f"G{i}", "ADB", "IST", k, k + S(1), 180, gecikme=timedelta(minutes=r.choice([0, 0, 30, 90, 200])))
            for i in range(10):
                k = t0 + timedelta(minutes=r.randint(60, 1500))
                u[f"C{i}"] = Ucus(f"C{i}", "IST", r.choice(["LHR", "FRA"]), k, k + S(4), 180, r.randint(172, 180), iptal=r.random() < 0.1)
            yolcular = [Yolcu(f"Y{i}", [f"G{r.randrange(4)}", f"C{r.randrange(10)}"], r.random() < 0.1) for i in range(40)]
            plan = yerlestir(u, yolcular)
            # Koddan bağımsız ikinci hesap: kim gerçekten kaçırıyor?
            beklenen = {y.ad for y in yolcular if u[y.ucuslar[1]].iptal or
                        (u[y.ucuslar[1]].kalkis - u[y.ucuslar[0]].varis - u[y.ucuslar[0]].gecikme).total_seconds() < AKTARMA_DK * 60}
            self.assertEqual({o.yolcu.ad for o in plan}, beklenen)
            self.assertEqual(len(plan), len(beklenen))
            kacan += len(plan)
            for no, n in Counter(o.yeni.no for o in plan if o.yeni).items():
                self.assertLessEqual(u[no].dolu + n, u[no].koltuk)
            for o in plan:
                if o.yeni:
                    gelen = u[o.yolcu.ucuslar[0]]
                    self.assertFalse(o.yeni.iptal)
                    self.assertEqual(o.yeni.nereye, o.eski.nereye)
                    self.assertGreaterEqual((o.yeni.kalkis - gelen.varis - gelen.gecikme).total_seconds(), AKTARMA_DK * 60)
        self.assertGreater(kacan, 1000)


if __name__ == "__main__":
    unittest.main()
