"""MCP araçları gerçek bir MCP istemcisiyle çağrılır."""

import asyncio

import pytest
from mcp import Client

from app.mcp_sunucu import mcp

SAYILAR = {t: f"SELECT COUNT(*) n, NVL(SUM(ORA_HASH({s})), 0) h FROM {t}" for t, s in {
    "ucus": "ucus_id || durum || gecikme_dk", "aksama": "aksama_id || durum", "hak": "aksama_id || tazminat_avro",
    "yerlestirme": "aksama_id || durum", "rezervasyon_ucus": "rezervasyon_id || ucus_id",
    "ucus_koltuk": "ucus_id || koltuk_no || rezervasyon_id", "ambar_aksama": "aksama_id || durum",
}.items()}  # fmt: skip


def cagir(ad, **girdi):
    async def is_():
        async with Client(mcp) as c:
            return await c.call_tool(ad, girdi)

    s = asyncio.run(is_())
    if s.is_error:
        raise AssertionError(s.content[0].text)
    d = s.structured_content
    return d["result"] if set(d) == {"result"} else d


@pytest.fixture
def senaryo(k):
    """İzmir'den gelen uçak 11 dakika gecikirse biri çocuk iki yolcu Londra'yı kaçırıyor. Ekranla aynı veri."""
    gelen = k.ucus("ADB", "IST", "2033-03-01 08:00", 60)
    londra = k.ucus("IST", "LHR", "2033-03-01 10:10", 240)
    k.ucus("IST", "LHR", "2033-03-01 15:10", 240)
    k.yolcu(gelen, londra), k.yolcu(gelen, londra, ihtiyac="yalniz_cocuk"), k.yolcu(gelen)
    k.b.commit()
    no = k.oku("SELECT ucus_no FROM ucus WHERE ucus_id = :u", u=gelen)[0]["ucus_no"]
    yield k, gelen, no
    with k.b.cursor() as c:  # öteki testler bu uçuşları görmesin
        for sorgu in (
            "DELETE FROM hak WHERE aksama_id IN (SELECT aksama_id FROM aksama WHERE ucus_id = :1)",
            "DELETE FROM yerlestirme_ucus WHERE aksama_id IN (SELECT aksama_id FROM aksama WHERE ucus_id = :1)",
            "DELETE FROM yerlestirme WHERE aksama_id IN (SELECT aksama_id FROM aksama WHERE ucus_id = :1)",
            "DELETE FROM aksama WHERE ucus_id = :1",
        ):
            c.execute(sorgu, [gelen])
        for t in ("ucus_koltuk", "rezervasyon_ucus", "ucus"):
            c.execute(f"DELETE FROM {t} WHERE ucus_id IN (:1, :2, :3)", [gelen, gelen + 1, gelen + 2])
    k.b.commit()


def test_deneme_hesabi_hicbir_sey_kaydetmez(senaryo):
    k, _, no = senaryo
    once = {t: k.oku(s) for t, s in SAYILAR.items()}
    d = cagir("gecikirse_ne_olur", ucus_no=no.lower(), gun="2033-03-01", gecikme_dk=11)
    assert (d["aktarmasini_kaciran"], d["yeni_ucus_bulunan"], d["ozel_ihtiyacli"]) == (2, 2, 1)
    assert (d["tazminat_avro"], d["kaydedildi"]) == (800, False)
    assert [(y["varis_yeri"], y["kalkis"], y["yolcu"]) for y in d["yeni_ucuslar"]] == [
        ("LHR", "01.03.2033 18:10", 2)
    ]
    assert cagir("gecikirse_ne_olur", ucus_no=no, gun="2033-03-01", gecikme_dk=10)["aktarmasini_kaciran"] == 0
    assert {t: k.oku(s) for t, s in SAYILAR.items()} == once


def test_gunun_durumu_ve_plan_ozeti(senaryo):
    k, gelen, no = senaryo
    a = k.planla(gelen, 11)
    k.b.commit()
    d = cagir("gunun_durumu", gun="2033-03-01")
    assert (d["ucus"], d["aktarmasini_kaciracak"]) == (
        {"toplam": 3, "iptal": 0, "geciken": 1},
        {"toplam": 2, "ucuslar": [f"{no} ADB-IST: 2 yolcu"]},
    )
    assert a in [p["plan"] for p in cagir("planlar", durum="taslak")]
    ozet = cagir("plan_ozeti", plan=a)
    assert (ozet["durum"], ozet["aktarmasini_kaciran"]) == ("taslak", 2)
    assert "Test Yolcu" not in str(ozet), "yolcu adı dışarı çıkmamalı"
    k.onayla(a)
    k.b.commit()
    assert cagir("gunun_durumu", gun="2033-03-01")["aktarmasini_kaciracak"]["toplam"] == 0


def test_hatalar_anlasilir(sema):
    for ad, girdi, beklenen in (
        ("plan_ozeti", {"plan": -1}, "Plan bulunamadı"),
        ("gunun_durumu", {"gun": "2040-01-01"}, "Bu günde uçuş yok"),
        ("gecikirse_ne_olur", {"ucus_no": "XX1", "gun": "2027-01-05", "gecikme_dk": 30}, "uçuşu yok"),
        ("yonetmelikte_ara", {"soru": "Uçağım gecikti"}, "henüz hazır değil"),
    ):
        with pytest.raises(AssertionError, match=beklenen):
            cagir(ad, **girdi)


def test_degistiren_arac_yok(sema):
    async def araclar():
        async with Client(mcp) as c:
            return (await c.list_tools()).tools

    liste = asyncio.run(araclar())
    assert {t.name for t in liste} == {"gunun_durumu", "gecikirse_ne_olur", "planlar", "plan_ozeti",
                                       "ambar_raporlari", "yonetmelikte_ara"}  # fmt: skip
    assert all(t.annotations.read_only_hint and t.description for t in liste)
    assert "raporlar" in cagir("ambar_raporlari")
