"""Bildirim kuyruğu: onayla birlikte yazılır, kaybolmaz, iki kez gitmez, takılan yeniden denenir."""

import itertools
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from langgraph.types import Command

from app import ajanlar, bildirim
from app.veritabani import havuz_ac

GUN = iter(range(1, 28))


@pytest.fixture
def plan(k, api):
    """Beş yolculu iptal, onay bekliyor."""
    g = f"2034-01-{next(GUN):02}"
    u = k.ucus("IST", "ADB", f"{g} 10:00")
    k.ucus("IST", "ADB", f"{g} 15:00")
    for _ in range(5):
        k.yolcu(u)
    k.b.commit()
    a = api.post("/api/aksamalar", json={"ucus_id": u, "tur": "iptal", "neden": "teknik"}).json()["aksama_id"]
    api.bekle(a)
    return a


def bitene_dek(api, a):
    for _ in range(200):
        p = api.get(f"/api/aksamalar/{a}").json()
        if not p["bildirim"]["bekliyor"] and not p["bildirim"]["yeniden_denenecek"]:
            return p
        time.sleep(0.05)
    raise AssertionError(p["bildirim"])


def test_onaylanan_planin_mesajlari_gider(api, plan):
    p = api.get(f"/api/aksamalar/{plan}").json()
    assert p["bildirim"] is None and not api.servis.gidenler, "onaydan önce mesaj yok"
    assert "Yeni uçuşunuz" in p["yolcular"][0]["mesaj"] and p["yolcular"][0]["hazir_metin"], "Gemini kapalı"
    assert api.karar(plan).status_code == 200
    p = bitene_dek(api, plan)
    assert (p["bildirim"]["toplam"], p["bildirim"]["gonderildi"], p["bildirim"]["hazir_metin"]) == (5, 5, 5)
    assert sorted(m for _, m in api.servis.gidenler) == sorted(y["mesaj"] for y in p["yolcular"])


@pytest.mark.parametrize("sonra", ["onay", "red"])
def test_yarim_kalan_onay_plani_kilitlemez(k, api, plan, monkeypatch, sonra):
    def bozuk(*_):
        raise ConnectionError("bağlantı koptu")

    monkeypatch.setattr(bildirim, "kuyruga_yaz", bozuk)
    cevap = api.karar(plan)
    assert (cevap.status_code, "hiçbir şey değişmedi" in cevap.json()["detail"]) == (500, True)
    monkeypatch.undo()
    p = api.get(f"/api/aksamalar/{plan}").json()
    assert (p["durum"], p["bildirim"]) == ("taslak", None), "mesaj yazılamadıysa onay da geri alınır"
    k.tutarli()
    assert api.karar(plan, sonra).status_code == 200, "amir yeniden karar verebilir"
    p = api.get(f"/api/aksamalar/{plan}").json()
    assert (p["bildirim"] is None) == (sonra == "red"), "reddedilen planda mesaj yok"


def test_onay_sirasinda_kapanan_program_acilinca_kendiliginden_onaylamaz(api, plan):
    """Karar alınmış, uygulanmadan program kapanmış. Açılışta plan yeniden amire sorulur."""
    akis = api.app.state.akis
    karar = {"tur": "onay", "kim": 2, "surum": api.get(f"/api/aksamalar/{plan}").json()["surum"]}
    for _ in akis.graf.stream(Command(resume=karar), akis._ayar(plan), interrupt_before=["uygula"]):
        pass
    assert akis.graf.get_state(akis._ayar(plan)).next == ("uygula",)
    akis.yarim_kalanlari_surdur([plan])
    assert api.bekle(plan)["durum"] == "taslak"
    assert not api.servis.gidenler
    assert api.karar(plan, "red").status_code == 200


def test_eski_planin_mesaji_yenisinden_sonra_gitmez(k, api):
    """Yolcu iki kez yer değiştirdi; ilk mesajı gidememişti. Son aldığı mesaj güncel uçuşu söylemeli."""
    u = k.ucus("IST", "ADB", "2034-03-01 10:00")
    ara, son = k.ucus("IST", "ADB", "2034-03-01 13:00"), k.ucus("IST", "ADB", "2034-03-01 18:00")
    y = k.yolcu(u)
    k.b.commit()

    def iptal_et(ucus):
        a = api.post("/api/aksamalar", json={"ucus_id": ucus, "tur": "iptal", "neden": "hava"}).json()
        api.bekle(a["aksama_id"])
        assert api.karar(a["aksama_id"]).status_code == 200
        return a["aksama_id"], bitene_dek(api, a["aksama_id"])

    api.servis.hata = lambda no, deneme: ("Adres geçersiz", True)
    ilk, p = iptal_et(u)
    assert p["bildirim"]["basarisiz"] == 1
    api.servis.hata = None
    _, p = iptal_et(ara)
    assert k.yol(y) == [son] and p["bildirim"]["gonderildi"] == 1
    p = api.amir.post(f"/api/aksamalar/{ilk}/bildirimler").json()
    assert (p["bildirim"]["gecersiz"], p["bildirim"]["basarisiz"]) == (1, 0)
    time.sleep(0.3)
    ((_, metin),) = api.servis.gidenler
    assert f"T{son}" in metin


def test_takilan_mesaj_yeniden_denenir(api, plan, monkeypatch):
    monkeypatch.setattr(bildirim, "BEKLEMELER", (0, 0, 0))
    ilk = []

    def hata(no, deneme):
        ilk.append(no)
        sira = sorted(set(ilk)).index(no)
        if sira == 0:
            return ("Adres geçersiz", True)  # kalıcı: bir kez denenir
        if sira == 1:
            return ("Servis yok",)  # hep takılıyor: dört kez denenir
        if sira == 2 and deneme < 3:
            return ("Servis yok",)  # üçüncüde gidiyor
        return None

    api.servis.hata = hata
    api.karar(plan)
    p = bitene_dek(api, plan)
    assert (p["bildirim"]["gonderildi"], p["bildirim"]["basarisiz"]) == (3, 2)
    deneme = sorted(
        (y["bildirim"]["durum"], y["bildirim"]["deneme"], y["bildirim"]["hata"]) for y in p["yolcular"]
    )
    assert deneme == [("basarisiz", 1, "Adres geçersiz"), ("basarisiz", 4, "Servis yok"),
                      ("gonderildi", 1, None), ("gonderildi", 1, None), ("gonderildi", 3, None)]  # fmt: skip

    api.servis.hata = None
    assert api.amir.post(f"/api/aksamalar/{plan}/bildirimler").status_code == 200
    assert bitene_dek(api, plan)["bildirim"]["gonderildi"] == 5
    assert len({no for no, _ in api.servis.gidenler}) == len(api.servis.gidenler) == 5, (
        "kimseye iki kez gitmez"
    )


def test_iki_isci_ayni_mesaji_almaz(k, api, plan):
    """Uygulamanın kendi işçisi duruyor, dört işçi 200 mesajı paylaşıyor."""
    asil = api.app.state.bildirimci
    asil.kapat()
    yolcular = [
        r["rezervasyon_id"] for r in k.oku("SELECT rezervasyon_id FROM rezervasyon FETCH FIRST 200 ROWS ONLY")
    ]
    with k.b.cursor() as c:
        c.executemany("INSERT INTO bildirim (aksama_id, rezervasyon_id, metin, hazir_metin) VALUES (:1, :2, 'm', FALSE)",
                      [(plan, y) for y in yolcular])  # fmt: skip
    k.b.commit()
    alinan, kilit = [], threading.Lock()

    def gonder(no, deneme, metin):
        with kilit:
            alinan.append(no)

    havuz = havuz_ac()
    try:
        with ThreadPoolExecutor(4) as h:
            isciler = [bildirim.Bildirimci(havuz, gonder) for _ in range(4)]

            def bosalt(i):
                bos = 0
                while bos < 3:  # öteki işçinin tuttuğu satır görünmez, bir daha bakılır
                    bos = 0 if i.bir_mesaj() else bos + 1

            list(h.map(bosalt, isciler))
    finally:
        havuz.close(force=True)
        yeni = bildirim.Bildirimci(api.app.state.havuz, api.servis)
        api.app.state.bildirimci, api.app.state.akis.onaylandi = yeni, yeni.uyandir
        yeni.basla()
    assert len(alinan) == len(set(alinan)) == 200


def test_isci_hatadan_sonra_calismayi_surdurur(api, plan, monkeypatch):
    asil, sayac = bildirim.Bildirimci.bir_mesaj, itertools.count()

    def bazen(self):
        if next(sayac) < 2:
            raise ConnectionError("bağlantı koptu")
        return asil(self)

    monkeypatch.setattr(bildirim.Bildirimci, "bir_mesaj", bazen)
    api.karar(plan)
    for _ in range(3):
        api.app.state.bildirimci.uyandir()
        time.sleep(0.1)
    assert bitene_dek(api, plan)["bildirim"]["gonderildi"] == 5


def test_hazir_mesajlar_denetimden_gecer():
    """Asistan yazamazsa giden metin, ajanın mesajıyla aynı kurallara uyar."""
    for yer, tazminat in itertools.product(ajanlar.HAZIR_YER, ajanlar.HAZIR_TAZMINAT):
        for n in range(4):
            for ek in itertools.combinations(("iade", "konaklama", "ikram"), n):
                grup = "|".join([yer, tazminat, *ek])
                assert ajanlar.mesaj_denetle(ajanlar.hazir_mesaj(grup), grup) is None, grup
