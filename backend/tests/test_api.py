import threading
import time
from concurrent.futures import ThreadPoolExecutor

import oracledb
import pytest

from app.veritabani import ayarlar


def test_bastan_sona(k, api):
    u = k.ucus("IST", "ADB", "2031-01-01 10:00")
    yeni = k.ucus("IST", "ADB", "2031-01-01 15:00")
    y = k.yolcu(u)
    k.b.commit()
    gun = api.get("/api/ucuslar", params={"gun": "2031-01-01"}).json()
    assert [(x["ucus_id"], x["dolu"], x["kalkis"]) for x in gun][0] == (u, 1, "2031-01-01T10:00:00Z")

    c = api.post("/api/aksamalar", json={"ucus_id": u, "tur": "iptal", "neden": "teknik",
                                     "bildirim_zamani": "2031-01-01T12:00:00+03:00"})  # fmt: skip
    assert c.status_code == 201
    p = c.json()
    assert (p["durum"], p["bildirim_zamani"]) == ("taslak", "2031-01-01T09:00:00Z")
    assert p["ozet"] == {"yer_onerilen": 1, "koltuk_bulunamayan": 0,
                         "tazminat_avro": 100, "incelenmesi_gereken": 0}  # fmt: skip
    assert k.yol(y) == [u]
    assert api.bekle(p["aksama_id"])["asistan"]["notlar"] == ["Asistan bağlı değil: Gemini anahtarı yok."]

    onay = api.karar(p["aksama_id"])
    assert (onay.status_code, onay.json()["karar_veren"]) == (200, "Deneme Amiri")
    assert k.yol(y) == [yeni]
    ikinci = api.karar(p["aksama_id"])
    assert (ikinci.status_code, ikinci.json()["detail"]) == (
        409, "Bu plan artık onay beklemiyor.")  # fmt: skip
    assert api.get("/api/aksamalar").json()[0]["aksama_id"] == p["aksama_id"]


def test_red_ve_hatalar(k, api):
    u = k.ucus("IST", "ADB", "2031-02-01 10:00")
    y = k.yolcu(u)
    k.b.commit()
    a = api.post(
        "/api/aksamalar", json={"ucus_id": u, "tur": "gecikme", "gecikme_dk": 200, "neden": "hava"}
    ).json()
    api.bekle(a["aksama_id"])
    assert api.karar(a["aksama_id"], "red").json()["durum"] == "reddedildi"
    assert k.yol(y) == [u]
    assert api.get("/api/aksamalar/999999").status_code == 404
    assert api.karar(999999).status_code == 404
    assert (
        api.post("/api/aksamalar", json={"ucus_id": 999999, "tur": "iptal", "neden": "hava"}).status_code
        == 404
    )
    for yanlis in (
        {"tur": "gecikme"},
        {"tur": "iptal", "gecikme_dk": 5},
        {"tur": "gecikme", "gecikme_dk": 0},
    ):
        assert api.post("/api/aksamalar", json={"ucus_id": u, "neden": "hava", **yanlis}).status_code == 422


def test_iki_plan_ayni_son_koltuklara_kalirsa(k, api):
    """İki plan aynı son koltuklara kalmış: biri tamamen uygulanır, öteki hiç uygulanmaz."""
    yeni = k.ucus("IST", "ADB", "2031-03-01 15:00", koltuk=3)
    planlar = []
    for saat in ("10:00", "11:00"):
        u = k.ucus("IST", "ADB", f"2031-03-01 {saat}")
        planlar.append((u, [k.yolcu(u) for _ in range(3)]))
    k.b.commit()
    nolar = [
        api.post("/api/aksamalar", json={"ucus_id": u, "tur": "iptal", "neden": "hava"}).json()["aksama_id"]
        for u, _ in planlar
    ]
    for a in nolar:
        api.bekle(a)
    with ThreadPoolExecutor(2) as h:
        kodlar = list(h.map(
            lambda a: api.karar(a).status_code, nolar
        ))  # fmt: skip
    assert sorted(kodlar) == [200, 409]
    for kod, (u, yolcular) in zip(kodlar, planlar, strict=True):
        assert all(k.yol(y) == ([yeni] if kod == 200 else [u]) for y in yolcular)
    k.tutarli()


def test_cift_tiklama_bir_kez_onaylar(k, api):
    """Aynı planın onayı aynı anda beş kez gelir: biri uygulanır, ötekiler reddedilir, tek kayıt düşer."""
    u = k.ucus("IST", "ADB", "2031-03-03 10:00")
    yeni = k.ucus("IST", "ADB", "2031-03-03 15:00")
    y = k.yolcu(u)
    k.b.commit()
    a = api.post("/api/aksamalar", json={"ucus_id": u, "tur": "iptal", "neden": "teknik"}).json()["aksama_id"]
    api.bekle(a)
    basla = threading.Barrier(5)

    surum = api.get(f"/api/aksamalar/{a}").json()["surum"]

    def onayla(_):
        basla.wait(30)
        return api.karar(a, surum=surum).status_code

    with ThreadPoolExecutor(5) as h:
        kodlar = sorted(h.map(onayla, range(5)))
    assert kodlar == [200, 409, 409, 409, 409]
    assert [i["olay"] for i in api.get(f"/api/aksamalar/{a}").json()["izler"]] == ["plan", "onay"]
    assert k.yol(y) == [yeni]
    k.tutarli()


def test_onay_ucuslari_tek_sirada_kilitler(k):
    """Onay küçük numaralı uçuşu beklerken kendi uçuşunu tutmaz; tutsaydı iki onay birbirini kilitlerdi."""
    yeni = k.ucus("IST", "ADB", "2031-03-02 15:00")
    u = k.ucus("IST", "ADB", "2031-03-02 10:00")
    y = k.yolcu(u)
    a = k.planla(u)
    k.b.commit()
    with oracledb.connect(**ayarlar()) as baska, baska.cursor() as c, ThreadPoolExecutor(1) as h:
        c.execute("SELECT 1 FROM ucus WHERE ucus_id = :1 FOR UPDATE", [yeni])
        onay = h.submit(k.onayla, a)
        try:
            time.sleep(1)
            assert not onay.done(), "onay kilidi beklemeli"
            c.execute("SELECT 1 FROM ucus WHERE ucus_id = :1 FOR UPDATE NOWAIT", [u])
        finally:
            baska.rollback()
        onay.result(timeout=10)
    assert k.yol(y) == [yeni]


@pytest.mark.parametrize("kayit_suresi", [0, 0.03])
def test_yaris(k, kayit_suresi):
    """20 bağlantı aynı anda 100 koltuk için 200 istek gönderir.

    Koltukların bloğu bilerek dolu: SKIP LOCKED burada boş koltuğu da atlıyordu ve 100'den az koltuk veriliyordu.
    """
    baska = k.ucus("IST", "ESB", "2031-04-01 10:00", koltuk=200)
    yolcular = [k.yolcu(baska) for _ in range(200)]
    k.b.commit()
    baglantilar = [oracledb.connect(**ayarlar()) for _ in range(20)]
    for gun in range(1, 11):
        u = k.ucus("IST", "ADB", f"2031-05-{gun:02} 10:00", koltuk=100)
        dolgu = k.ucus("IST", "ESB", f"2031-05-{gun:02} 10:00", koltuk=200)
        with k.b.cursor() as c:
            for y in yolcular:
                c.callfunc("aksama_pkg.koltuk_ayir", int, [dolgu, y])
        k.b.commit()
        basla = threading.Barrier(20)

        def iste(n, u=u, basla=basla):
            with baglantilar[n].cursor() as c:
                basla.wait(30)
                alinan = []
                for y in yolcular[n::20]:
                    alinan.append(c.callfunc("aksama_pkg.koltuk_ayir", int, [u, y]))
                    time.sleep(kayit_suresi)
                    baglantilar[n].commit()
                return alinan

        with ThreadPoolExecutor(20) as h:
            alinan = [x for liste in h.map(iste, range(20)) for x in liste if x]
        assert len(alinan) == len(set(alinan)) == 100
    with k.b.cursor() as c:  # bu test yolculara plansız koltuk verdi, uçuşları da öteki testlere kalmasın
        for tablo in ("ucus_koltuk", "ucus"):
            c.execute(f"DELETE FROM {tablo} WHERE ucus_id IN (SELECT ucus_id FROM ucus WHERE kalkis >= DATE '2031-05-01'"
                      " AND kalkis < DATE '2031-05-11')")  # fmt: skip
        c.execute("DELETE FROM ucus_koltuk WHERE ucus_id = :1", [baska])
        c.execute("DELETE FROM rezervasyon_ucus WHERE ucus_id = :1", [baska])
    k.b.commit()
    for x in baglantilar:
        x.close()


def yeni_plan(k, api, gun, yolcu=1):
    u = k.ucus("IST", "ADB", f"{gun} 10:00")
    k.ucus("IST", "ADB", f"{gun} 12:00")
    ertesi = k.ucus("IST", "ADB", f"{gun} 18:00")
    yolcular = [k.yolcu(u) for _ in range(yolcu)]
    k.b.commit()
    a = api.post("/api/aksamalar", json={"ucus_id": u, "tur": "iptal", "neden": "teknik"}).json()["aksama_id"]
    api.bekle(a)
    return a, ertesi, yolcular


@pytest.mark.parametrize("ne", ["onay", "red"])
def test_amir_gormedigi_plana_karar_veremez(k, api, ne):
    a, ertesi, (y,) = yeni_plan(k, api, f"2031-06-0{1 if ne == 'onay' else 2}")
    gordugu = api.amir.get(f"/api/aksamalar/{a}").json()["surum"]
    assert api.post(f"/api/aksamalar/{a}/yolcular/{y}", json={"u1": ertesi}).status_code == 200
    api.bekle(a)
    cevap = api.karar(a, ne, surum=gordugu)
    assert (cevap.status_code, "değişti" in cevap.json()["detail"]) == (409, True)
    assert api.get(f"/api/aksamalar/{a}").json()["durum"] == "taslak"
    assert api.karar(a, ne).status_code == 200, "yeni hâline bakınca karar verebilir"


def test_ayni_anda_cok_kisi_bakarsa_kilitlenmez(k, api):
    """Havuzda 10 bağlantı var. Bir istek iki bağlantıyı birden tutsaydı 40 istek birbirini beklerdi."""
    a, *_ = yeni_plan(k, api, "2031-06-03")
    basla = threading.Barrier(40)

    def bak(_):
        basla.wait(30)
        return api.izleyici.get(f"/api/aksamalar/{a}").status_code

    with ThreadPoolExecutor(40) as h:
        assert set(h.map(bak, range(40))) == {200}


def test_ajanlar_mesgulken_karar_beklemez(k, api):
    a, *_ = yeni_plan(k, api, "2031-06-04")
    birak = threading.Event()
    isler = [api.app.state.akis.isciler.submit(birak.wait, 30) for _ in range(2)]
    try:
        assert api.karar(a).status_code == 200
    finally:
        birak.set()
    assert all(i.result() for i in isler)


def test_zaman_asimina_ugrayan_karar_sonradan_uygulanmaz(k, api, monkeypatch):
    a, *_ = yeni_plan(k, api, "2031-06-05")
    monkeypatch.setattr("app.akis.KARAR_SINIRI", 0.3)
    birak = threading.Event()
    isler = [api.app.state.akis.kararcilar.submit(birak.wait, 30) for _ in range(4)]
    cevap = api.karar(a)
    birak.set()
    assert all(i.result() for i in isler)
    assert (cevap.status_code, "uygulanmadı" in cevap.json()["detail"]) == (503, True)
    time.sleep(0.5)
    assert api.get(f"/api/aksamalar/{a}").json()["durum"] == "taslak"
    monkeypatch.undo()
    assert api.karar(a, "red").status_code == 200
