"""Ambar ve raporlar, asıl tablolardan Python'da ayrıca hesaplanan sonuçla karşılaştırılır."""

from collections import Counter, defaultdict
from datetime import timedelta

import oracledb
import pytest

from app.kur import gece_isini_kur
from app.rapor import ornek_uret, raporlar, tablo

TR = timedelta(hours=3)


def aktar(b):
    with b.cursor() as c:
        return int(c.callfunc("ambar_pkg.aktar", oracledb.NUMBER))


def ambar(k):
    return {s["aksama_id"]: s for s in k.oku("SELECT * FROM ambar_aksama")}


def beklenen(k):
    """Yolcu, uçuşun onaylanan son planında sayılır. {aksama: ölçüler}"""
    aksama = {a["aksama_id"]: a for a in k.oku("SELECT * FROM aksama")}
    kalkis = {u["ucus_id"]: u["kalkis"] for u in k.oku("SELECT ucus_id, kalkis FROM ucus")}

    def son_plan(satirlar):
        onayli = defaultdict(int)
        for s in satirlar:
            a = aksama[s["aksama_id"]]
            if a["durum"] == "onaylandi":
                anahtar = a["ucus_id"], s["rezervasyon_id"]
                onayli[anahtar] = max(onayli[anahtar], s["aksama_id"])
        return [s for s in satirlar
                if s["aksama_id"] >= onayli[aksama[s["aksama_id"]]["ucus_id"], s["rezervasyon_id"]]]  # fmt: skip

    haklar = k.oku("SELECT * FROM hak")
    gec = {(h["aksama_id"], h["rezervasyon_id"]): h["gec_varis_dk"] for h in haklar}
    sonuc = {a: Counter() for a in aksama}
    for h in son_plan(haklar):
        c, avro = sonuc[h["aksama_id"]], h["tazminat_avro"]
        c["etkilenen"] += 1
        c["tazminat_alan"] += bool(avro)
        c["tazminat_avro"] += avro or 0
        c["tazminat_en_az_avro"] += h["indirimli_avro"] or avro or 0
        c["tutari_belirsiz"] += avro is None
        c["otel"] += h["konaklama"]
    for y in son_plan(k.oku("SELECT * FROM yerlestirme")):
        c = sonuc[y["aksama_id"]]
        c["yeni_ucus_gereken"] += 1
        if y["durum"] == "uygulandi":
            c["yerlesen"] += 1
            c["bekleme_dk"] += round((y["yeni_kalkis"] - kalkis[y["bozulan_ucus_id"]]) / timedelta(minutes=1))
            c["gec_varis_dk"] += gec[y["aksama_id"], y["rezervasyon_id"]]
    return sonuc


OLCULER = (
    "etkilenen yeni_ucus_gereken yerlesen bekleme_dk gec_varis_dk tazminat_alan tazminat_avro"
    " tazminat_en_az_avro tutari_belirsiz otel"
).split()


def karsilastir(k):
    a, dogru = ambar(k), beklenen(k)
    assert a.keys() == dogru.keys()
    for no, c in dogru.items():
        assert {o: a[no][o] for o in OLCULER} == {o: c[o] for o in OLCULER}, no


@pytest.fixture
def dolu(k):
    ornek = k.oku("SELECT COUNT(*) n FROM aksama")[0]["n"]
    if not ornek:
        ornek_uret(k.b, 40)
    return k


def test_ambar_ve_raporlar_asil_tablolarla_ayni(dolu):
    k = dolu
    aktar(k.b)
    karsilastir(k)
    hatlar, maliyet, aktarma, bekleme = raporlar(k.b).values()
    dogru = [
        (a, beklenen(k)[a["aksama_id"]]) for a in k.oku("SELECT * FROM aksama") if a["durum"] == "onaylandi"
    ]

    toplam = maliyet[-1]
    assert (toplam["Tür"], toplam["Plan"]) == ("Toplam", len(dogru))
    for ad, olcu in (("Tazminat", "tazminat_avro"), ("Etkilenen", "etkilenen"), ("Otele giden", "otel")):
        assert toplam[ad] == sum(c[olcu] for _, c in dogru) > 0

    gecikme = [c for a, c in dogru if a["tur"] == "gecikme"]
    assert sum(s["Kaçıran"] for s in aktarma) == sum(c["yeni_ucus_gereken"] for c in gecikme) > 0
    assert aktarma[-1]["Yerleşen, birikimli"] == sum(c["yerlesen"] for c in gecikme)

    ulke = {h["kod"]: h["ulke"] for h in k.oku("SELECT kod, ulke FROM havalimani")}
    ucus = {u["ucus_id"]: u for u in k.oku("SELECT * FROM ucus")}
    grup = defaultdict(Counter)
    for a, c in dogru:
        u = ucus[a["ucus_id"]]
        ic = ulke[u["nereden"]] == ulke[u["nereye"]] == "TR"
        grup["İç hat uçuşu" if ic else "Dış hat uçuşu", a["tur"]] += c
    assert {(s["Aksayan uçuş"], s["Tür"]): (s["Yerleşen"], s["Kalkışı kaç saat geç"]) for s in bekleme} == {
        g: (c["yerlesen"], pytest.approx(c["bekleme_dk"] / c["yerlesen"] / 60, abs=0.051))
        for g, c in grup.items() if c["yerlesen"]
    }  # fmt: skip

    sefer, aksayan = Counter(), Counter()
    for u in ucus.values():
        sefer[u["nereden"], u["nereye"]] += 1
        aksayan[u["nereden"], u["nereye"]] += u["durum"] == "iptal" or u["gecikme_dk"] > 0
    assert hatlar[0]["Aksayan %"] == round(max(100 * aksayan[h] / sefer[h] for h in sefer), 1)


def test_yinelenen_aktarim_bir_sey_degistirmez(dolu):
    aktar(dolu.b)
    once = ambar(dolu), dolu.oku("SELECT * FROM ambar_ucus ORDER BY tarih_id, hat_id")
    assert aktar(dolu.b) == 0
    assert (ambar(dolu), dolu.oku("SELECT * FROM ambar_ucus ORDER BY tarih_id, hat_id")) == once


def test_iki_kez_geciken_ucusun_tazminati_bir_kez_sayilir(k):
    u = k.ucus("IST", "ADB", "2030-01-01 05:00")
    k.yolcu(u)
    ilk = k.planla(u, 180)
    k.onayla(ilk)
    aktar(k.b)
    assert ambar(k)[ilk]["tazminat_avro"] == 100
    ikinci = k.planla(u, 240)
    aktar(k.b)
    a = ambar(k)
    assert (a[ilk]["tazminat_avro"], a[ikinci]["durum"]) == (100, "taslak"), "taslak plan sayılmaz"
    k.onayla(ikinci)
    assert aktar(k.b) == 2
    a = ambar(k)
    assert (a[ilk]["tazminat_avro"], a[ikinci]["tazminat_avro"], a[ikinci]["durum"]) == (0, 100, "onaylandi")
    karsilastir(k)


def test_gece_yarisi_kalkan_ucus_turkiye_gununde_sayilir(k):
    u = k.ucus("IST", "ADB", "2030-01-01 21:30")  # UTC; Türkiye'de 2 Ocak 00.30
    a = k.planla(u, 60)
    aktar(k.b)
    gun = k.oku("SELECT t.* FROM ambar_aksama x JOIN ambar_tarih t ON t.tarih_id = x.tarih_id"
                " WHERE x.aksama_id = :a", a=a)[0]  # fmt: skip
    assert (gun["tarih_id"], gun["hafta_gunu"], gun["gun_adi"]) == (20300102, 3, "Çarşamba")


def test_gece_isi_kurulur_ve_hatayi_kaydeder(k):
    gece_isini_kur(k.b)
    gece_isini_kur(k.b)  # ikinci kez kurmak sorun olmaz
    saat = "TO_CHAR(next_run_date AT TIME ZONE 'Europe/Istanbul', 'HH24:MI')"
    is_ = k.oku(f"SELECT job_name ad, enabled acik, {saat} saat FROM user_scheduler_jobs")
    assert is_ == [{"ad": "AMBAR_GECE", "acik": "TRUE", "saat": "02:00"}]
    k.planla(k.ucus("IST", "ADB", "2030-01-01 05:00"), 60)
    with k.b.cursor() as c:
        c.execute("ALTER TABLE ambar_aksama ADD CONSTRAINT hep_hata CHECK (aksama_id < 0) ENABLE NOVALIDATE")
        with pytest.raises(oracledb.DatabaseError):
            c.callproc("ambar_pkg.gece")
        c.execute("ALTER TABLE ambar_aksama DROP CONSTRAINT hep_hata")
        c.callproc("ambar_pkg.gece")
        c.execute("BEGIN DBMS_SCHEDULER.DROP_JOB('AMBAR_GECE'); END;")
    hatali, basarili = k.oku("SELECT * FROM ambar_aktarim ORDER BY aktarim_id")
    assert hatali["bitti"] is None and "HEP_HATA" in hatali["hata"]
    assert (basarili["bitti"] is not None, basarili["hata"], basarili["aksama"] > 0) == (True, None, True)


def test_izleme_tablolari(k):
    with k.b.cursor() as c:
        c.executemany(
            "INSERT INTO model_istegi (ajan, model, sure_ms, girdi_token, cikti_token, hata) VALUES (:1, 'm', :2, :3, 5, :4)",
            [("haklar", 1000, 10, None), ("haklar", 3000, 20, None), ("haklar", 9000, None, "HTTP 503: dolu"),
             ("mesaj", 500, 7, None)],
        )  # fmt: skip
        c.executemany(
            "INSERT INTO asistan_ret (aksama_id, ajan, neden) VALUES (1, 'haklar', :1)",
            [
                ("Sistemin vermediği bir tutar yazdın: 600 avro.",),
                ("Sistemin vermediği bir tutar yazdın: 50.5 avro.",),
            ],
        )
    ajan, sinir, hatalar, retler = raporlar(k.b, "izleme").values()
    haklar = ajan[0]
    assert [haklar[a] for a in ("Ajan", "İstek", "Hata", "Hata %", "Ortanca sn", "Giden token")] == [
        "haklar", 3, 1, 33.3, 2, 30]  # fmt: skip
    assert (sinir[0]["Bugünkü istek"], sinir[0]["Sınıra takılan"]) == (4, 0)
    assert [(h["Hata"], h["Kaç kez"]) for h in hatalar] == [("HTTP 503", 1)]
    assert [(r["Ajan"], r["Neden"], r["Kaç kez"]) for r in retler] == [
        ("haklar", "Sistemin vermediği bir tutar yazdın: … avro.", 2)]  # fmt: skip


def test_tablo_yazimi():
    assert tablo([]) == "(kayıt yok)"
    assert tablo([{"Hat": "A", "Sefer": 5}, {"Hat": "Bcd", "Sefer": None}]).splitlines() == [
        "Hat  Sefer", "---  -----", "A        5", "Bcd",
    ]  # fmt: skip
