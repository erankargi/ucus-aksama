import threading
import time
from concurrent.futures import ThreadPoolExecutor

import oracledb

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

    adres = f"/api/aksamalar/{p['aksama_id']}"
    assert api.post(adres + "/onay", json={"karar_veren": " "}).status_code == 422
    onay = api.post(adres + "/onay", json={"karar_veren": "Vardiya amiri"})
    assert (onay.status_code, onay.json()["karar_veren"]) == (200, "Vardiya amiri")
    assert k.yol(y) == [yeni]
    ikinci = api.post(adres + "/onay", json={"karar_veren": "Vardiya amiri"})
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
    assert (
        api.post(f"/api/aksamalar/{a['aksama_id']}/red", json={"karar_veren": "Amir"}).json()["durum"]
        == "reddedildi"
    )
    assert k.yol(y) == [u]
    assert api.get("/api/aksamalar/999999").status_code == 404
    assert api.post("/api/aksamalar/999999/onay", json={"karar_veren": "Amir"}).status_code == 404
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
            lambda a: api.post(f"/api/aksamalar/{a}/onay", json={"karar_veren": "Amir"}).status_code, nolar
        ))  # fmt: skip
    assert sorted(kodlar) == [200, 409]
    for kod, (u, yolcular) in zip(kodlar, planlar, strict=True):
        assert all(k.yol(y) == ([yeni] if kod == 200 else [u]) for y in yolcular)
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


def test_yaris(k):
    """20 bağlantı aynı anda 100 koltuk için 200 istek gönderir."""
    u = k.ucus("IST", "ADB", "2031-04-01 10:00", koltuk=100)
    baska = k.ucus("IST", "ESB", "2031-04-01 10:00", koltuk=200)
    yolcular = [k.yolcu(baska) for _ in range(200)]
    k.b.commit()
    basla = threading.Barrier(20)

    def iste(n):
        with oracledb.connect(**ayarlar()) as b, b.cursor() as c:
            basla.wait()
            alinan = []
            for y in yolcular[n::20]:
                alinan.append(c.callfunc("aksama_pkg.koltuk_ayir", int, [u, y]))
                b.commit()
            return alinan

    with ThreadPoolExecutor(20) as h:
        alinan = [x for liste in h.map(iste, range(20)) for x in liste if x]
    assert len(alinan) == len(set(alinan)) == 100
    with k.b.cursor() as c:  # bu test yolculara plansız koltuk verdi
        c.execute("UPDATE ucus_koltuk SET rezervasyon_id = NULL WHERE ucus_id = :1", [u])
    k.b.commit()
