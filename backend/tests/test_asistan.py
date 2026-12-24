"""Ajanlar ve akış, sahte modelle. Sahte model bilerek yanlış cevap da verir."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from app import ajanlar, gemini
from app.mevzuat import METIN, ara, ayir, bol, maddeleriyle, var_mi, vektorle
from app.plan import daha_uygun, gece_var, tazminat_nedeni
from tests.conftest import kelime_vektoru


def cagri(ad, **degerler):
    return [{"type": "function_call", "id": "c1", "name": ad, "arguments": degerler, "signature": "imza"}]


def sonuclar(girdi):
    return [json.loads(a["result"][0]["text"]) for a in girdi if a["type"] == "function_result"]


def grup_nolari(girdi):
    return [s.split("grup ")[1].split(":")[0] for s in girdi[0]["content"][0]["text"].splitlines()
            if s.startswith("- grup ")]  # fmt: skip


def mesajlar(girdi, metin="Aktarma uçuşunuz değişti: {bos} tazminat."):
    satirlar = [s for s in girdi[0]["content"][0]["text"].splitlines() if s.startswith("- grup ")]
    cevap = [{"grup": s.split("grup ")[1].split(":")[0], "metin": metin.replace("{bos}", s.split("Boşluklar: ")[1])}
             for s in satirlar if "Boşluklar" in s]  # fmt: skip
    return [{"type": "model_output", "content": [{"type": "text", "text": json.dumps({"mesajlar": cevap})}]}]


def iyi(ajan, girdi, tur):
    if ajan == "mesaj":
        return mesajlar(girdi)
    if ajan == "haklar":
        if tur == 1:
            return cagri(
                "mevzuat_ara", soru="teknik ve operasyonel nedenlerle tehir, son varış yerine 3 saat"
            )
        return cagri("cevap_ver", gruplar=[
            {"grup": g, "maddeler": ["7/3"], "gerekce": "Üç saatten geç varıyor.", "uygun": True}
            for g in grup_nolari(girdi)
        ])  # fmt: skip
    yolcular = [int(s.split("yolcu ")[1].split(":")[0]) for s in girdi[0]["content"][0]["text"].splitlines()
                if s.startswith("- yolcu ")]  # fmt: skip
    if tur == 1:
        return cagri("secenekleri_getir", yolcular=yolcular)
    return cagri(
        "cevap_ver",
        yolcular=[{"yolcu": y, "secenek": 2, "gerekce": "Daha geç varıyor, koltuk rahat."} for y in yolcular],
    )


GUN = iter(range(1, 28))


@pytest.fixture
def senaryo(k):
    """Gelen uçak 11 dakika gecikince biri tek başına çocuk iki yolcu Londra uçağını kaçırıyor."""
    g = f"2032-01-{next(GUN):02}"
    gelen = k.ucus("ADB", "IST", f"{g} 08:00", 60)
    londra = k.ucus("IST", "LHR", f"{g} 10:10", 240)
    aksam = k.ucus("IST", "LHR", f"{g} 15:10", 240, koltuk=2)
    gece = k.ucus("IST", "LHR", f"{g} 18:10", 240)
    buyuk, cocuk = k.yolcu(gelen, londra), k.yolcu(gelen, londra, ihtiyac="yalniz_cocuk")
    k.b.commit()
    return {"gelen": gelen, "aksam": aksam, "gece": gece, "buyuk": buyuk, "cocuk": cocuk}


def geciktir(api, ucus):
    y = api.post(
        "/api/aksamalar", json={"ucus_id": ucus, "tur": "gecikme", "gecikme_dk": 11, "neden": "teknik"}
    )
    assert y.status_code == 201
    return api.bekle(y.json()["aksama_id"])


def yolcu(p, no):
    return next(y for y in p["yolcular"] if y["rezervasyon_id"] == no)


def test_uc_ajan_ve_onay(k, api, senaryo):
    api.model.cevap = iyi
    p = geciktir(api, senaryo["gelen"])
    assert p["asistan"]["notlar"] == []
    (g,) = p["hak_gruplari"]
    assert (g["yolcu_sayisi"], g["tazminat_avro"], g["asistan"]["maddeler"]) == (2, 400, ["7/3"])
    assert g["asistan"]["uyusuyor"]
    assert g["gec_varis_dk"][0] >= 180
    m = yolcu(p, senaryo["buyuk"])["mesaj"]
    assert "Test Yolcu" in m and "01.2032 18:10" in m and "{" not in m, "15.10 UTC, Türkiye'de 18.10"
    assert "uçuşunuza yine bineceksiniz, yeni kalkışı" in m and "11:11" in m, "geciken ilk uçuşa yine binecek"
    assert yolcu(p, senaryo["buyuk"])["kalan_ucuslar"]
    assert "400" not in m, "kaçan aktarmada tutar söz verilmez"
    oneri = yolcu(p, senaryo["cocuk"])["asistan"]
    assert oneri["secilen"]["u1"] == senaryo["gece"]
    assert "18:10" in oneri["secilen"]["kalkis"]
    assert yolcu(p, senaryo["buyuk"])["asistan"] is None
    assert k.yol(senaryo["cocuk"])[1] not in (senaryo["aksam"], senaryo["gece"]), "ajan koltuk değiştiremez"

    # Çalışan öneriyi uygular; aynı gruplar için modele yeniden gidilmez
    once = len(api.model.istekler)
    adres = f"/api/aksamalar/{p['aksama_id']}"
    y = api.post(f"{adres}/yolcular/{senaryo['cocuk']}", json={"u1": senaryo["gece"]})
    assert y.status_code == 200
    p = api.bekle(p["aksama_id"])
    assert yolcu(p, senaryo["cocuk"])["yeni_varis"].endswith("22:10:00Z")
    assert yolcu(p, senaryo["cocuk"])["asistan"]["gerekce"], "ajanın önerdiği uçuşta gerekçesi kalır"
    assert len(api.model.istekler) == once
    assert api.karar(p["aksama_id"]).json()["durum"] == "onaylandi"
    assert k.yol(senaryo["cocuk"]) == [senaryo["gelen"], senaryo["gece"]]
    assert k.yol(senaryo["buyuk"]) == [senaryo["gelen"], senaryo["aksam"]]
    k.tutarli()
    assert api.karar(p["aksama_id"]).status_code == 409


def test_dolu_ucusa_gecirilemez(k, api, senaryo):
    p = geciktir(api, senaryo["gelen"])
    adres = f"/api/aksamalar/{p['aksama_id']}/yolcular/{senaryo['cocuk']}"
    secenek = api.get(f"{adres}/secenekler").json()
    assert [s["u1"] for s in secenek] == [senaryo["aksam"], senaryo["gece"]]
    assert [s["aktarma_dk"] for s in secenek] == [359, 539], "geciken ilk uçuştan 09.11'de iniyor"
    baska = k.ucus("IST", "ADB", "2032-01-30 10:00")
    k.b.commit()
    for u in (baska, senaryo["gelen"], 999999):
        assert api.post(adres, json={"u1": u}).status_code == 409
    assert (
        api.post(adres.replace(str(senaryo["cocuk"]), "1"), json={"u1": senaryo["gece"]}).status_code == 404
    )
    # Hatalı denemeden sonra plan hâlâ onaylanabiliyor
    assert api.karar(p["aksama_id"]).status_code == 200


def test_ilk_ucustan_sonraki_gece_bekleme_sayilir(k, api):
    """Yeni uçuş tek parça olsa da yolcu önce geciken uçuşla gelir: yolculuk aktarmalı, gece de aktarmada geçer."""
    gelen = k.ucus("ADB", "IST", "2032-02-10 08:00", 60)
    k.ucus("IST", "LHR", "2032-02-11 05:10", 240)
    cocuk = k.yolcu(gelen, k.ucus("IST", "LHR", "2032-02-10 10:10", 240), ihtiyac="yalniz_cocuk")
    dogrudan = k.ucus("ADB", "LHR", "2032-02-10 08:00", 240)
    tek = k.yolcu(dogrudan)
    k.ucus("ADB", "LHR", "2032-02-10 15:00", 240)
    k.b.commit()
    api.model.cevap = iyi
    p = geciktir(api, gelen)
    adres = f"/api/aksamalar/{p['aksama_id']}/yolcular/{cocuk}/secenekler"
    s = api.get(adres).json()[0]
    assert (s["u2"], s["aktarma_dk"], s["gece_aktarma"]) == (None, 1199, True), "09.11'den ertesi gün 05.10'a"
    a = api.post("/api/aksamalar", json={"ucus_id": dogrudan, "tur": "iptal", "neden": "teknik"}).json()[
        "aksama_id"
    ]
    api.bekle(a)
    s = api.get(f"/api/aksamalar/{a}/yolcular/{tek}/secenekler").json()[0]
    assert (s["aktarma_dk"], s["gece_aktarma"]) == (None, False)


def test_planin_ayirdigi_son_koltuk_baskasina_verilmez(k, api):
    u = k.ucus("IST", "ADB", "2032-02-01 10:00")
    tek = k.ucus("IST", "ADB", "2032-02-01 12:00", koltuk=1)
    k.ucus("IST", "ADB", "2032-02-01 15:00")
    ilk, ikinci = k.yolcu(u), k.yolcu(u)
    k.b.commit()
    a = api.post("/api/aksamalar", json={"ucus_id": u, "tur": "iptal", "neden": "teknik"}).json()["aksama_id"]
    p = api.bekle(a)
    sahibi = ilk if yolcu(p, ilk)["yeni_varis"].endswith("13:00:00Z") else ikinci
    oteki = ikinci if sahibi == ilk else ilk
    assert api.post(f"/api/aksamalar/{a}/yolcular/{oteki}", json={"u1": tek}).status_code == 409
    assert api.post(f"/api/aksamalar/{a}/yolcular/{sahibi}", json={"u1": tek}).status_code == 200


@pytest.mark.parametrize(("bozuk", "alan"), [
    ({"maddeler": ["99/1"]}, "Aramada görmediğin"),
    ({"gerekce": "Yolcuya 600 avro ödenir."}, "tutar"),
    ({"maddeler": []}, "boş"),
])  # fmt: skip
def test_uydurma_cevap_bir_kez_duzelttirilir_sonra_atilir(api, senaryo, bozuk, alan):
    def kotu(ajan, girdi, tur):
        c = iyi(ajan, girdi, tur)
        if ajan == "haklar" and c[0]["name"] == "cevap_ver":
            for g in c[0]["arguments"]["gruplar"]:
                g.update(bozuk)
        return c

    api.model.cevap = kotu
    p = geciktir(api, senaryo["gelen"])
    assert p["hak_gruplari"][0]["asistan"] is None
    assert yolcu(p, senaryo["buyuk"])["mesaj"], "bir ajanın hatası ötekini etkilemez"
    assert p["hak_gruplari"][0]["elendi"], "ekran cevabın elendiğini söyler"
    (e,) = p["asistan"]["elenen"]
    assert (e["ajan"], e["adet"], p["asistan"]["duzeltilen"]) == ("haklar", 1, 0) and alan in e["neden"]
    ilk_istekler = [g[0]["content"][0]["text"] for _, a, g in api.model.istekler if a == "haklar"]
    assert sum("kabul edilmedi" in i and alan in i for i in ilk_istekler) == 2, "tek düzeltme turu, iki adım"


def test_yanlis_madde_calisana_gosterilir(api, senaryo):
    def yanlis(ajan, girdi, tur):
        c = iyi(ajan, girdi, tur)
        if ajan == "haklar" and tur == 2:
            baska = next(s["madde"] for s in sonuclar(girdi)[0] if s["madde"] not in ("7/1", "7/3"))
            c[0]["arguments"]["gruplar"][0]["maddeler"] = [baska]
        return c

    api.model.cevap = yanlis
    assert geciktir(api, senaryo["gelen"])["hak_gruplari"][0]["asistan"]["uyusuyor"] is False


def test_bozulan_ajan_plani_durdurmaz(api, senaryo):
    def patla(ajan, girdi, tur):
        if ajan == "yerlestirme":
            raise KeyError("beklenmeyen")
        return iyi(ajan, girdi, tur)

    api.model.cevap = patla
    p = geciktir(api, senaryo["gelen"])
    assert p["asistan"]["notlar"] == ["Asistanda beklenmeyen bir hata oldu."]
    assert p["hak_gruplari"][0]["asistan"]
    # Yeniden sorunca yalnızca eksik ajan çalışır
    api.model.cevap = iyi
    api.model.istekler.clear()
    assert api.post(f"/api/aksamalar/{p['aksama_id']}/asistan").status_code == 200
    p = api.bekle(p["aksama_id"])
    assert (p["asistan"]["notlar"], {a for _, a, _ in api.model.istekler}) == ([], {"yerlestirme"})


def test_program_kapaninca_akis_kaldigi_yerden_surer(k, api, senaryo):
    """Ajanlar çalışırken kapanan programı taklit eder: plan kayıtlı, akış hiç başlamamış."""
    a = k.planla(senaryo["gelen"], 11)
    k.b.commit()
    assert api.karar(a).status_code == 409
    api.app.state.akis.yarim_kalanlari_surdur([a])
    api.bekle(a)
    assert api.karar(a).status_code == 200


@pytest.mark.parametrize(("grup", "metin", "sorun"), [
    ("yer_yok|yok", "{uçuş_no} iptal.", None),
    ("yer_yok|yok", "Uçuşunuz iptal.", "Eksik"),
    ("yer_yok|yok", "{uçuş_no} iptal. {tazminat}", "olmayan boşluk"),
    ("yer_yok|yok", "{uçuş_no} iptal, 2 saat bekleyin.", "rakam"),
    ("yer_yok|yok", "{uçuş_no} iptal, tazminat alırsınız.", "Tazminat hakkı"),
    ("yer_yok|yok", "{uçuş_no} iptal, otelde kalırsınız.", "Konaklama"),
    ("yer_yok|yok|konaklama", "{uçuş_no} iptal, otelde kalırsınız.", None),
    ("yer_yok|yok", "{uçuş_no} ucusunuz iptal.", "ucusunuz"),
    ("yer_yok|var|iade", "{uçuş_no} iptal. {tazminat} alırsınız.", "tazminat olduğunu"),
    ("yer_yok|var|iade", "{uçuş_no} iptal. İade alabilir veya {tazminat} tazminat isteyebilirsiniz.", "ikisini de"),
    ("yer_yok|var|iade", "{uçuş_no} iptal. {tazminat} tazminat hakkınız var. İade de alabilirsiniz.", None),
    ("yer_yok|yok", "{uçuş_no} bundan dolayı iptal, sınırlı yer var. IŞIK.", None),
    ("yer_yok|yok", "{uçuş_no} bundan dolayi iptal.", "dolayi"),
    ("yer_yok|yok", "{uçuş_no} iptal. İade alabilirsiniz.", "İade hakkı"),
    ("yer_yok|inceleniyor", "{uçuş_no} iptal. Tazminat için başvurabilirsiniz.", "başvuruya"),
    ("yer_yok|inceleniyor", "{uçuş_no} iptal. Tazminat için başvurmanıza gerek yok.", None),
    ("yer_yok|var", "{uçuş_no} iptal. {tazminat} tazminat hesabınıza yatacaktır.", "hesaba"),
    ("yeni_aktarma|yok", "Yeni aktarmanız {yeni_uçuş}: {yeni_kalkış}, {yeni_varış}.", None),
    ("yeni_aktarma|yok", "Yeni aktarmanız {yeni_uçuş}: {yeni_kalkış}.", "Eksik"),
    ("yer_yok|yok", "Sayın yolcumuz, {uçuş_no} iptal.", "Selamlama"),
    ("aktarma_yok|yok", "{uçuş_no} gecikiyor, sizi yeni uçuşa aktardık.", "aktarma uçuşu"),
    ("aktarma_yok|yok", "{uçuş_no} gecikiyor, aktarmanız için sizi arayacağız.", None),
])  # fmt: skip
def test_mesaj_denetimi(grup, metin, sorun):
    h = ajanlar.mesaj_denetle(metin, grup)
    assert h is None if sorun is None else sorun in h


def test_yonetmelik_bolunmesi_ve_koddaki_maddeler(k):
    parcalar = {p.madde: p for p in bol(METIN.read_text(encoding="utf-8"))}
    assert len(parcalar) == 70
    assert "3 saat ve" in parcalar["7/3"].metin and "100 Avro" in parcalar["8/1"].metin
    assert "Meteoroloji" not in parcalar["4/1-ğ"].metin and "meteorolojik" in parcalar["4/1-ğ"].metin
    assert not any("COVID" in p.metin for p in parcalar.values())
    # Paketin yazdığı her madde numarası yönetmelikte gerçekten var
    kaynak = k.oku("SELECT text FROM user_source WHERE name = 'AKSAMA_PKG' AND text LIKE '%madde := %'")
    metin = " ".join(s["text"] for s in kaynak)
    nolar = {n for parca in metin.split("'")[1::2] for n in parca.replace(" ", "").split(",")}
    assert nolar and all(n.split("-")[0] in parcalar for n in nolar)


def test_vektor_aramasi_oracleda(k):
    class M:
        def gom(self, metinler):
            return [kelime_vektoru(m) for m in metinler]

    vektorle(k.b, M())
    ilk = ara(k.b, M(), "teknik ve operasyonel nedenlerle tehir edilmesi, son varış yerine 3 saat", 3)
    assert "7/3" in [s["madde"] for s in ilk]


def test_bent_yalnizca_gercekten_varsa_kabul_edilir():
    p = {p.madde: p.metin for p in bol(METIN.read_text(encoding="utf-8"))}
    gorulen = {m: p[m] for m in ("8/1", "7/3", "4/1-ğ")}
    assert all(var_mi(m, gorulen) for m in ("8/1", "8/1-b", "4/1-ğ"))
    assert not any(var_mi(m, gorulen) for m in ("8/1-ç", "7/3-a", "9/1", "9/1-a", "8/1-", "8/1-.*"))


class Yanit:
    def __init__(self, kod, veri):
        self.status_code, self.text, self.veri = kod, json.dumps(veri), veri

    def json(self):
        return self.veri


DAKIKA = Yanit(429, {"error": "limit: 15 requests per minute. Please retry in 33s"})
GOMME = Yanit(429, {"error": "x" * 400 + " EmbedContentRequestsPerMinutePerProject. Please retry in 33.5s"})
GUNLUK = Yanit(429, {"error": "limit: 500 requests per day. Please retry in 3000s"})
OLDU = Yanit(200, {"steps": [], "usage": {"total_input_tokens": 5, "total_output_tokens": 2}})


@pytest.mark.parametrize(("yanitlar", "istek", "beklenen"), [
    ([DAKIKA, OLDU], 2, [34]), ([GOMME, OLDU], 2, [34]), ([GUNLUK], 1, []), ([Yanit(503, {}), OLDU], 2, [2.0]), ([Yanit(400, {})], 1, []),
])  # fmt: skip
def test_gemini_sinirda_bekler(monkeypatch, yanitlar, istek, beklenen):
    kayit, uyku, sira = [], [], iter(yanitlar)
    monkeypatch.setenv("GEMINI_API_KEY", "deneme")
    monkeypatch.setattr(gemini.httpx, "post", lambda *a, **k: next(sira))
    monkeypatch.setattr(gemini.time, "sleep", lambda s: s and uyku.append(s))
    monkeypatch.setattr(gemini, "SIRA", gemini.Sira(14))
    model = gemini.Gemini(kayit.append)
    if yanitlar[-1] is OLDU:
        assert model.adimlar([]) == []
        assert kayit[-1].girdi == 5
    else:
        with pytest.raises(
            gemini.AsistanHatasi, match="bugünkü" if yanitlar[-1] is GUNLUK else "cevap vermiyor"
        ):
            model.adimlar([])
    assert (len(kayit), uyku) == (istek, beklenen)


def test_istekler_dakikalik_siniri_asmaz(monkeypatch):
    saat, uyku = [100.0], []
    monkeypatch.setattr(gemini.time, "monotonic", lambda: saat[0])
    monkeypatch.setattr(gemini.time, "sleep", uyku.append)
    sira = gemini.Sira(2)
    for _ in range(5):
        sira.bekle()
    assert uyku == [0, 0, 60, 60, 120]


def test_arama_maddenin_butun_fikralarini_getirir(k):
    class M:
        def gom(self, metinler):
            return [kelime_vektoru(m) for m in metinler]

    vektorle(k.b, M())
    bulunan = [{"madde": "7/1"}, {"madde": "4/1-ğ"}, {"madde": "6/4"}]
    gelen = [s["madde"] for s in maddeleriyle(k.b, bulunan)]
    assert gelen == ["7/1", "7/2", "7/3", "4/1-ğ", "6/1", "6/2", "6/3", "6/4", "6/5", "6/6"]


def test_atlanan_grup_yeniden_sorulur(api, senaryo):
    def eksik(ajan, girdi, tur):
        c = iyi(ajan, girdi, tur)
        if ajan == "haklar" and c[0]["name"] == "cevap_ver":
            duzeltme = "cevap vermedin" in girdi[0]["content"][0]["text"]
            for g in c[0]["arguments"]["gruplar"]:
                g["grup"] = f"grup {g['grup']}" if duzeltme else "A"
        return c

    api.model.cevap = eksik
    p = geciktir(api, senaryo["gelen"])
    assert p["hak_gruplari"][0]["asistan"]["uyusuyor"]
    assert (p["asistan"]["duzeltilen"], p["asistan"]["elenen"]) == (1, [])
    assert [x["durum"] for x in p["asistan"]["ajanlar"]] == ["tamam"] * 3
    assert all(x["sure_ms"] is not None for x in p["asistan"]["ajanlar"])


def test_ertesi_gun_varana_ayni_gun_denemez():
    y = {"planlanan_varis": datetime(2032, 1, 1, 20, 0, tzinfo=UTC)}
    assert ajanlar.varis_gunu(y, datetime(2032, 1, 1, 20, 59, tzinfo=UTC)) == "planlanan gün"
    assert ajanlar.varis_gunu(y, datetime(2032, 1, 1, 21, 0, tzinfo=UTC)) == "planlanandan 1 gün geç"
    c = {
        "bakti": True,
        "gecerli": True,
        "daha_uygun": None,
        "gece_aktarma": False,
        "gec_gun": True,
        "gerekce": "Aktarmasız ve aynı gün varıyor.",
    }
    assert "planlanan günden sonra" in ajanlar.yer_denetle(c)
    assert ajanlar.yer_denetle(c | {"gec_gun": False}) is None
    assert ajanlar.yer_denetle(c | {"gerekce": "Aynı gün varan başka uçuş yok."}) is None


def test_geceyi_aktarmada_geciren_yolcu_belirtilir():
    def an(gun, saat, dk=0):
        return datetime(2032, 1, gun, saat, dk, tzinfo=UTC)

    # Türkiye saatiyle 03.00, UTC ile 00.00
    assert gece_var(an(1, 17), an(2, 5)) and gece_var(an(1, 23, 59), an(2, 1))
    assert not gece_var(an(1, 8), an(1, 20)) and not gece_var(an(2, 1), an(2, 9))
    c = {
        "bakti": True,
        "gecerli": True,
        "daha_uygun": None,
        "gece_aktarma": True,
        "gec_gun": True,
        "gerekce": "Aktarma 90 dakikadan uzun, uygundur.",
    }
    assert "geceyi" in ajanlar.yer_denetle(c)
    assert ajanlar.yer_denetle(c | {"gerekce": "Başka seçenek yok, geceyi İstanbul'da geçirecek."}) is None


@pytest.mark.parametrize(
    ("secenek", "sorun"),
    [(0, "2. seçeneği"), (1, "2. seçeneği"), (3, "2. seçeneği"), (2, None), (9, "olmayan")],
)
def test_gecesiz_secenek_atlanamaz(secenek, sorun):
    def an(gun, saat):
        return datetime(2032, 1, gun, saat, tzinfo=UTC)

    def yol(no, kalkis, varis, gece):
        return {"u1": no, "u2": 9, "ucuslar": f"A{no} + B", "kalkis": kalkis, "varis": varis,
                "aktarma_dk": 100, "gece_aktarma": gece}  # fmt: skip

    yollar = [
        yol(1, an(1, 14), an(2, 7), True),
        yol(2, an(2, 11), an(2, 16), False),
        yol(3, an(1, 15), an(2, 8), True),
    ]
    y = {"rezervasyon_id": 5, "ozel_ihtiyac": "yalniz_cocuk", "nereden": "ESB", "nereye": "TZX",
         "planlanan_varis": an(1, 18), "yeni_ucuslar": "A1 + B", "yeni_kalkis": an(1, 14), "yeni_varis": an(2, 7)}  # fmt: skip

    class M:
        tur = 0

        def adimlar(self, girdi, araclar=None, sema=None):
            self.tur += 1
            if self.tur == 1:
                return cagri("secenekleri_getir", yolcular=[5])
            assert [s["gece_aktarmada"] for s in sonuclar(girdi)[0]["5"]] == [True, False, True]
            return cagri(
                "cevap_ver",
                yolcular=[
                    {"yolcu": 5, "secenek": secenek, "gerekce": "Ertesi gün varıyor, gece beklemiyor."}
                ],
            )

    c = ajanlar.yerlestirme_ajani(M(), [y], lambda no: yollar, {})["5"]
    h = ajanlar.yer_denetle(c)
    assert h is None if sorun is None else sorun in h
    assert "alan adı" in ajanlar.yer_denetle(
        {**c, "gecerli": True, "gerekce": "gece_aktarmada=false seçildi."}
    )


def test_bozuk_alan_adi_cevabi_kaybettirmez(api, senaryo):
    def bozuk(ajan, girdi, tur):
        c = iyi(ajan, girdi, tur)
        if ajan == "haklar" and c[0]["name"] == "cevap_ver":
            gruplar = c[0]["arguments"]["gruplar"]
            for g in gruplar:
                g["gerekçe"] = g.pop("gerekce")
            c[0]["arguments"] = {"grups": gruplar}
        return c

    api.model.cevap = bozuk
    assert geciktir(api, senaryo["gelen"])["hak_gruplari"][0]["asistan"]["gerekce"]


def test_eksik_alan_ayni_konusmada_duzelttirilir(api, senaryo):
    def eksik(ajan, girdi, tur):
        c = iyi(ajan, girdi, tur)
        if ajan == "haklar" and tur == 2:
            del c[0]["arguments"]["gruplar"][0]["uygun"]
        return c

    api.model.cevap = eksik
    assert geciktir(api, senaryo["gelen"])["hak_gruplari"][0]["asistan"]["uyusuyor"]
    assert "Alan adları" in str([g for _, a, g in api.model.istekler if a == "haklar"][-1])


def test_gerekcede_secenek_numarasi_olmaz():
    c = {"bakti": True, "gecerli": True, "daha_uygun": None, "gece_aktarma": False, "gec_gun": False}
    for g in ("4 numaralı seçenek uygun.", "2. seçenek daha iyi."):
        assert "numarası" in ajanlar.yer_denetle({**c, "gerekce": g})
    assert ajanlar.yer_denetle({**c, "gerekce": "Aktarma 95 dakika, başka seçenek daha geç varıyor."}) is None


@pytest.mark.parametrize(("gerekce", "sorun"), [
    ("Varış süresi 3 saatin altında kaldığı için tazminat doğmaz.", True),
    ("Gecikme üç saati bulmadığı için tazminat yok.", True),
    ("Yolcular en az 3 saat gecikmeyle ulaştırılmadığı için tazminat doğmaz.", True),
    ("Yolcu 3 saati aşan gecikmeyle varıyor.", False),
    ("Son varış yerine 3 saatten fazla geç varıldığı için tazminat doğmuştur.", False),
    ("3 saat 20 dakika geç varıyor.", False),
])  # fmt: skip
def test_uc_saatten_gec_varana_az_denemez(gerekce, sorun):
    c = {"maddeler": ["7/3"], "uydurma": [], "gerekce": gerekce, "uygun": not sorun}
    y = {"tazminat_madde": "7/3, 8/1", "tazminat_avro": 100, "indirimli_avro": None, "gec_varis_dk": 200}
    assert ("3 saat 20 dakika" in (ajanlar.hak_denetle(c, y) or "")) is sorun
    assert ajanlar.hak_denetle(c, y | {"tazminat_madde": "7/3", "tazminat_avro": 0}) is None


@pytest.mark.parametrize(("kod", "yazilan", "uyar"), [
    ("6/2-2", ["6/2-2", "9/1-a"], True),
    ("6/2-2", ["6/2-1", "9/1-a"], False),  # 10 gün önce verilen habere "iki hafta önce" dedi
    ("6/2-2", ["6/2"], True),
    ("6/2, 8/1", ["6/2-3", "8/1-b"], True),
    ("7/3, 8/1", ["7/3", "8/1"], True),
    ("7/3, 8/1", ["8/1"], False),
    ("7/3", ["7/3"], True),
    (None, ["7/3"], True),  # eski planların kaydı
    ("7/3", ["7/1-3"], False),  # hizmet kuralı tazminatın neden doğmadığını açıklamaz
])  # fmt: skip
def test_kodla_uyusma_bende_bakar(kod, yazilan, uyar):
    c = {"uygun": True, "maddeler": yazilan}
    assert ajanlar.kodla_uyusuyor(c, {"tazminat_madde": kod}) is uyar
    assert not ajanlar.kodla_uyusuyor(c | {"uygun": False}, {"tazminat_madde": kod})


def test_aktarmali_ucusa_aktarmasiz_denemez():
    c = {"bakti": True, "gecerli": True, "daha_uygun": None, "gece_aktarma": False, "gec_gun": False}
    c |= {"aktarmali": True, "gerekce": "Geceyi yolda geçirmemesi için aktarmasız bir uçuş seçildi."}
    assert "aktarmalı" in ajanlar.yer_denetle(c)
    assert ajanlar.yer_denetle(c | {"aktarmali": False}) is None
    assert ajanlar.yer_denetle(c | {"gerekce": "Aktarmasız uçuş bulunmadığı için öneri kaldı."}) is None


def test_uzun_gecikme_gerekcede_yazmali():
    c = {"bakti": True, "gecerli": True, "daha_uygun": None, "gece_aktarma": False, "gec_gun": False}
    c |= {"gec_dk": 1035, "gerekce": "Önerilen uçuş çocuk için uygundur ve aktarmasızdır."}
    assert "17 saat 15 dakika geç" in ajanlar.yer_denetle(c)
    assert ajanlar.yer_denetle(c | {"gec_dk": 299}) is None
    assert ajanlar.yer_denetle(c | {"gerekce": "Yolcu 17 saat geç varıyor, daha erkeni yok."}) is None


def test_seceneklere_bakmadan_verilen_karar_gecmez(api, senaryo):
    def bakmadan(ajan, girdi, tur):
        if ajan != "yerlestirme":
            return iyi(ajan, girdi, tur)
        return cagri(
            "cevap_ver",
            yolcular=[{"yolcu": senaryo["cocuk"], "secenek": 0, "gerekce": "Geç varıyor, öneri uygun."}],
        )

    api.model.cevap = bakmadan
    y = yolcu(geciktir(api, senaryo["gelen"]), senaryo["cocuk"])
    assert (y["asistan"], y["calisan_secti"]) == (None, False)


def test_calisan_baska_ucus_secince_eski_gerekce_gizlenir(k, api, senaryo):
    ertesi = k.ucus("IST", "LHR", k.oku("SELECT kalkis + 1 g FROM ucus WHERE ucus_id = :u",
                                        u=senaryo["gece"])[0]["g"].strftime("%Y-%m-%d %H:%M"), 240)  # fmt: skip
    k.b.commit()
    api.model.cevap = iyi
    p = geciktir(api, senaryo["gelen"])
    adres = f"/api/aksamalar/{p['aksama_id']}/yolcular/{senaryo['cocuk']}"
    ilk = api.get(f"{adres}/secenekler").json()[0]["u1"]
    for ucus, gorunen in ((ertesi, False), (ilk, True)):
        assert api.post(adres, json={"u1": ucus}).status_code == 200
        y = yolcu(api.bekle(p["aksama_id"]), senaryo["cocuk"])
        assert (y["asistan"] is not None, y["calisan_secti"]) == (gorunen, not gorunen)


def test_sureler_saatle_yazilir():
    assert [ajanlar.sure(d) for d in (0, 45, 60, 320)] == [
        "0 dakika",
        "45 dakika",
        "1 saat",
        "5 saat 20 dakika",
    ]


def test_ozel_yolcularin_hepsine_kod_bakar(k, api):
    """Dokuz çocuk, ajanın sınırı sekiz. İlk öneri geceyi aktarmada geçirtiyor, aynı gün varan aktarmasız uçuş var."""
    u = k.ucus("ESB", "TZX", "2033-01-01 10:00", koltuk=9)
    k.ucus("ESB", "IST", "2033-01-01 14:00", 60, koltuk=9)
    k.ucus("IST", "TZX", "2033-01-02 05:00", 120, koltuk=9)
    dogrudan = k.ucus("ESB", "TZX", "2033-01-02 14:00", 120, koltuk=9)
    cocuklar = [k.yolcu(u, ihtiyac="yalniz_cocuk") for _ in range(9)]
    k.b.commit()
    a = api.post("/api/aksamalar", json={"ucus_id": u, "tur": "iptal", "neden": "teknik"}).json()["aksama_id"]
    p = api.bekle(a)
    assert {x["durum"] for x in p["asistan"]["ajanlar"]} == {"olmadi"}, "Gemini kapalı"
    assert [y["kod"]["secilen"]["u1"] for y in p["yolcular"]] == [dogrudan] * 9
    assert "geceyi aktarma yerinde geçirmez" in p["yolcular"][0]["kod"]["metin"]

    api.model.cevap = iyi
    assert api.post(f"/api/aksamalar/{a}/asistan").status_code == 200
    p = api.bekle(a)
    assert sum(y["asistan"] is not None for y in p["yolcular"]) == ajanlar.EN_FAZLA_OZEL
    assert all(y["kod"] for y in p["yolcular"])
    istek = next(g for _, ad, g in api.model.istekler if ad == "yerlestirme")[0]["content"][0]["text"]
    assert istek.count("Kod daha uygun uçuş buldu:") == ajanlar.EN_FAZLA_OZEL

    adres = f"/api/aksamalar/{a}/yolcular/{cocuklar[0]}"
    assert api.post(adres, json={"u1": dogrudan}).status_code == 200
    p = api.bekle(a)
    assert yolcu(p, cocuklar[0])["kod"] == {
        "secilen": None,
        "metin": "Aktarmasız uçuyor.",
    }
    assert [(i["olay"], i["kim"], i["yolcu"], i["rezervasyon_id"]) for i in p["izler"]] == [
        ("plan", "Deneme Operatörü", None, None), ("degisiklik", "Deneme Operatörü", "Test Yolcu", cocuklar[0]),
    ]  # fmt: skip


def test_hareket_kisitliya_rahat_aktarma_aranir():
    def yol(varis, aktarma, gece=False):
        return {"varis": datetime(2032, 1, 1, varis, tzinfo=UTC), "aktarma_dk": aktarma, "gece_aktarma": gece}

    y = {"ozel_ihtiyac": "hareket_kisitli", "planlanan_varis": datetime(2032, 1, 1, 8, tzinfo=UTC)}
    yollar = [yol(10, 60), yol(12, 90), yol(14, None)]
    assert daha_uygun(y, yollar, yollar[0]) == (2, "Bu uçuşla aktarma için 90 dakikası olur.")
    assert daha_uygun(y, yollar, yollar[1]) is None
    assert daha_uygun(y | {"ozel_ihtiyac": "yalniz_cocuk"}, yollar, yollar[0]) is None
    assert daha_uygun(y, [yollar[0], yol(23, 120)], yollar[0]) is None, "Türkiye'de ertesi gün varıyor"
    # Geceden kurtaran ama aktarması kısa uçuş, geceyi geçirtenden iyidir
    assert daha_uygun(y, [yol(10, 300, True), yol(12, 60)], yol(10, 300, True)) == (
        2, "Bu uçuşla geceyi aktarma yerinde geçirmez.")  # fmt: skip


def test_bitisik_yazilan_bentler_ayrilir():
    assert [ayir(m) for m in ("7/1-c-3", "7/1-c", "8/1", "4/1-ğ")] == [
        ["7/1-c", "7/1-3"],
        ["7/1-c"],
        ["8/1"],
        ["4/1-ğ"],
    ]
    p = {p.madde: p.metin for p in bol(METIN.read_text(encoding="utf-8"))}
    assert all(var_mi(m, {"7/1": p["7/1"]}) for m in ayir("7/1-c-3"))
    assert not all(var_mi(m, {"7/1": p["7/1"]}) for m in ayir("7/1-c-9")), "uydurma bent yine geçmez"


@pytest.mark.parametrize(("aksama", "yolcu_", "beklenen"), [
    (("iptal", "hava", 0), ("6/4", 0, 300), "Kötü hava olağanüstü hâl"),
    (("iptal", "teknik", 20), ("6/2-1", 0, 300), "En az 14 gün önce"),
    (("iptal", "teknik", 0), ("6/2, 8/1", 100, 300), "2 saatten fazla geç varıyor: iç hatta 100 avro"),
    (("iptal", "teknik", 8), ("6/2, 8/1", 100, 300), "4 saatten fazla geç varıyor"),
    (("iptal", "teknik", 0), ("6/2, 8/1", 100, None), "yeni uçuş bulunamadı"),
    (("gecikme", "teknik", 0), ("7/3, 8/1", 100, 200), "en az 3 saat geç varıyor: iç hatta 100 avro"),
    (("gecikme", "teknik", 0), (None, 0, 100), "3 saatten az"),
    (("gecikme", "teknik", 0), (None, None, None), "sen incele"),
    (("gecikme", "hava", 0), (None, 0, 300), "yalnızca teknik ve operasyonel"),
])  # fmt: skip
def test_tazminat_nedeni(aksama, yolcu_, beklenen):
    an = datetime(2032, 1, 30, tzinfo=UTC)
    a = {
        "gecikme_siniri_dk": 180,
        "tur": aksama[0],
        "neden": aksama[1],
        "kalkis": an,
        "bildirim_zamani": an - timedelta(days=aksama[2]),
    }
    y = {
        "tazminat_madde": yolcu_[0],
        "tazminat_avro": yolcu_[1],
        "yeni_varis": yolcu_[2] and an,
        "ic_hat": True,
    }
    assert beklenen in tazminat_nedeni(a, y)
