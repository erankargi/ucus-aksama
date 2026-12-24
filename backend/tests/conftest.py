"""Testler gerçek Oracle'da ama ayrı bir kullanıcıda çalışır; asıl veriye dokunmaz."""

import os
import re
import time
import zlib
from datetime import date, datetime

import oracledb
import pytest
from fastapi.testclient import TestClient

from app.bildirim import GonderimHatasi
from app.gemini import AsistanHatasi

TEST = os.environ.get("TEST_KULLANICI", "ucus_test")  # aynı anda çalışan parçalar ayrı kullanıcı alır


@pytest.fixture(scope="session", autouse=True)
def sema():
    from app.kur import deneme_kullanicisi, kur, sifirla
    from app.veri import doldur
    from app.veritabani import ayarlar

    deneme_kullanicisi(TEST)
    with oracledb.connect(**ayarlar()) as b:
        sifirla(b)
        kur(b)
        doldur(b, date(2027, 1, 5))


@pytest.fixture
def b(sema):
    """Her test kendi işleminde çalışır, sonunda geri alınır."""
    from app.veritabani import ayarlar

    with oracledb.connect(**ayarlar()) as baglanti:
        yield baglanti
        baglanti.rollback()


class Kur:
    """Elle küçük senaryo kurar: k.ucus("IST", "LHR", "2030-01-01 10:00", dakika=240, koltuk=3)"""

    def __init__(self, b):
        self.b = b

    def _ekle(self, sorgu, **d):
        with self.b.cursor() as c:
            no = c.var(oracledb.NUMBER)
            c.execute(sorgu, {**d, "no": no})
            return int(no.getvalue()[0])

    def ucus(self, nereden, nereye, kalkis, dakika=60, koltuk=5):
        from datetime import timedelta

        k = datetime.fromisoformat(kalkis)
        no = self._ekle(
            "INSERT INTO ucus (ucus_id, ucus_no, ucak_id, nereden, nereye, kalkis, varis) VALUES"
            " ((SELECT MAX(ucus_id) + 1 FROM ucus), 'T' || (SELECT MAX(ucus_id) + 1 FROM ucus),"
            " 1, :a, :b, :k, :v)"
            " RETURNING ucus_id INTO :no",
            a=nereden, b=nereye, k=k, v=k + timedelta(minutes=dakika),
        )  # fmt: skip
        with self.b.cursor() as c:
            c.executemany(
                "INSERT INTO ucus_koltuk VALUES (:1, :2, NULL)", [(no, i) for i in range(1, koltuk + 1)]
            )
        return no

    def yolcu(self, *ucuslar, ihtiyac="yok"):
        yolcu = self._ekle(
            "INSERT INTO yolcu VALUES ((SELECT MAX(yolcu_id) + 1 FROM yolcu), 'Test Yolcu', :i)"
            " RETURNING yolcu_id INTO :no",
            i=ihtiyac,
        )
        with self.b.cursor() as c:
            c.execute(
                "INSERT INTO rezervasyon SELECT :y, :y, a.nereden, z.nereye, z.varis, 100 FROM ucus a, ucus z"
                " WHERE a.ucus_id = :ilk AND z.ucus_id = :son",
                y=yolcu, ilk=ucuslar[0], son=ucuslar[-1],
            )  # fmt: skip
            for sira, u in enumerate(ucuslar, 1):
                c.execute("INSERT INTO rezervasyon_ucus VALUES (:1, :2, :3)", [yolcu, sira, u])
                assert c.callfunc("aksama_pkg.koltuk_ayir", int, [u, yolcu])
        return yolcu

    def planla(self, ucus, gecikme=None, neden="teknik", bildirim=None):
        with self.b.cursor() as c:
            c.execute("SELECT kalkis FROM ucus WHERE ucus_id = :1", [ucus])
            zaman = datetime.fromisoformat(bildirim) if bildirim else c.fetchone()[0]
            tur = "gecikme" if gecikme else "iptal"
            return int(c.callfunc("aksama_pkg.planla", oracledb.NUMBER, [ucus, tur, gecikme, neden, zaman]))

    def kisi(self, rol):
        return self.oku("SELECT kullanici_id FROM kullanici WHERE kullanici_adi = :r", r=rol)[0][
            "kullanici_id"
        ]

    def onayla(self, aksama):
        with self.b.cursor() as c:
            c.callproc("aksama_pkg.onayla", [aksama, self.kisi("amir")])

    def oku(self, sorgu, **d):
        from app.veritabani import satirlar

        return satirlar(self.b, sorgu, **d)

    def hak(self, aksama, yolcu):
        return self.oku("SELECT * FROM hak WHERE aksama_id = :a AND rezervasyon_id = :y", a=aksama, y=yolcu)[
            0
        ]

    def yol(self, yolcu):
        s = self.oku("SELECT ucus_id FROM rezervasyon_ucus WHERE rezervasyon_id = :y ORDER BY sira", y=yolcu)
        return [x["ucus_id"] for x in s]

    def tutarli(self):
        """Her yolcunun her uçuşunda tam bir koltuğu var, fazlası yok."""
        assert not self.oku(
            "(SELECT ucus_id, rezervasyon_id FROM rezervasyon_ucus MINUS"
            " SELECT ucus_id, rezervasyon_id FROM ucus_koltuk WHERE rezervasyon_id IS NOT NULL) UNION ALL"
            " (SELECT ucus_id, rezervasyon_id FROM ucus_koltuk WHERE rezervasyon_id IS NOT NULL MINUS"
            " SELECT ucus_id, rezervasyon_id FROM rezervasyon_ucus)"
        )


@pytest.fixture
def k(b):
    return Kur(b)


class SahteModel:
    """Gemini'nin yerine geçer. `cevap(ajan, istek_metni, tur)` ne döneceğini belirler; None: anahtar yok."""

    def __init__(self):
        self.cevap = None
        self.istekler = []

    def __call__(self, aksama_id, ajan):
        dis = self

        class Model:
            tur = 0

            def adimlar(self, girdi, araclar=None, sema=None):
                self.tur += 1
                dis.istekler.append((aksama_id, ajan, girdi))
                if dis.cevap is None:
                    raise AsistanHatasi("Asistan bağlı değil: Gemini anahtarı yok.")
                return dis.cevap(ajan, girdi, self.tur)

            def gom(self, metinler):
                if dis.cevap is None:
                    raise AsistanHatasi("Asistan bağlı değil: Gemini anahtarı yok.")
                return [kelime_vektoru(m) for m in metinler]

        return Model()


class SahteServis:
    """Mesaj servisinin yerine geçer. `hata(no, deneme)` bir hata dönerse o deneme başarısız olur."""

    def __init__(self):
        self.gidenler, self.hata = [], None

    def __call__(self, no, deneme, metin):
        if self.hata and (h := self.hata(no, deneme)):
            raise GonderimHatasi(*h)
        self.gidenler.append((no, metin))


def kelime_vektoru(metin):
    """Ortak kelimesi çok olan metinler birbirine yakın çıkar."""
    v = [0.001] * 768
    for k in re.findall(r"\w{4,}", metin.lower()):
        v[zlib.crc32(k[:5].encode()) % 768] += 1
    return v


@pytest.fixture(scope="session")
def _api(sema):
    from app.main import app

    app.state.model_yap, app.state.gonder = SahteModel(), SahteServis()
    with TestClient(app) as istemci:
        istemci.model, istemci.servis = app.state.model_yap, app.state.gonder
        istemci.amir, istemci.izleyici, istemci.yabanci = (TestClient(app) for _ in range(3))
        for ad, kim in (("operator", istemci), ("amir", istemci.amir), ("izleyici", istemci.izleyici)):
            y = kim.post("/api/giris", json={"kullanici_adi": ad, "sifre": f"{ad}-deneme"})
            assert y.status_code == 200
        yield istemci


@pytest.fixture
def api(_api):
    _api.model.cevap = None
    _api.model.istekler.clear()
    _api.servis.hata = None
    _api.servis.gidenler.clear()

    def karar(aksama_id, ne="onay", surum=None):
        """Amir planın o anki hâline karar verir."""
        if surum is None:
            surum = _api.amir.get(f"/api/aksamalar/{aksama_id}").json().get("surum", 0)
        return _api.amir.post(f"/api/aksamalar/{aksama_id}/{ne}", json={"surum": surum})

    def bekle(aksama_id):
        for _ in range(200):
            p = _api.get(f"/api/aksamalar/{aksama_id}").json()
            if not p["asistan"]["calisiyor"]:
                return p
            time.sleep(0.05)
        raise AssertionError("akış bitmedi")

    _api.bekle, _api.karar = bekle, karar
    return _api
