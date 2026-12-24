"""Elle hesaplanmış küçük senaryolar. Madde numaraları SHY-YOLCU yönetmeliğinden."""

from datetime import datetime, timedelta

import oracledb
import pytest

from app.plan import plan_oku


@pytest.mark.parametrize(
    ("nereye", "tutar"), [("ADB", 100), ("ATH", 250), ("LHR", 400), ("JFK", 600), ("CDG", 400), ("FCO", 250)]
)
def test_tazminat_tutari(k, nereye, tutar):  # madde 8/1
    with k.b.cursor() as c:
        assert c.callfunc("aksama_pkg.tazminat_tutari", int, ["IST", nereye]) == tutar


@pytest.mark.parametrize(("gecikme", "neden", "tutar", "iade"), [
    (179, "teknik", 0, False),
    (180, "teknik", 400, True),      # 7/3
    (180, "hava", 0, False),         # olağanüstü hâl
    (299, "hava", 0, False),
    (300, "hava", 0, True),          # 5 saatten sonra iade
])  # fmt: skip
def test_gecikme_haklari(k, gecikme, neden, tutar, iade):
    u = k.ucus("IST", "LHR", "2030-01-01 05:00", 240)
    y = k.yolcu(u)
    h = k.hak(k.planla(u, gecikme, neden), y)
    assert (h["tazminat_avro"], h["iade"]) == (tutar, iade)


@pytest.mark.parametrize(("gecikme", "ikram"), [
    (120, "içecek"), (180, "içecek, yemek"), (300, "içecek, yemek, ara yemek"),
])  # fmt: skip
def test_ikram(k, gecikme, ikram):  # iç hatta 2 saatten sonra
    u = k.ucus("IST", "ADB", "2030-01-01 05:00")
    y = k.yolcu(u)
    assert k.hak(k.planla(u, gecikme), y)["ikram"] == ikram


@pytest.mark.parametrize(("bildirim", "yeni", "tutar"), [
    ("2029-12-18 10:00", "2030-01-02 10:00", 0),    # tam 14 gün önce haber verildi
    ("2029-12-18 10:01", "2030-01-02 10:00", 100),  # 14 günden az, ertesi gün varıyor
    ("2029-12-25 10:00", "2030-01-01 14:00", 0),    # 7-14 gün, 4 saat geç varıyor
    ("2029-12-25 10:00", "2030-01-01 14:01", 100),
    ("2030-01-01 09:00", "2030-01-01 12:00", 0),    # 7 günden az, 2 saat geç varıyor
    ("2030-01-01 09:00", "2030-01-01 12:01", 100),
])  # fmt: skip
def test_iptal_tazminati(k, bildirim, yeni, tutar):  # madde 6/2
    u = k.ucus("IST", "ADB", "2030-01-01 10:00")
    k.ucus("IST", "ADB", yeni)
    y = k.yolcu(u)
    h = k.hak(k.planla(u, bildirim=bildirim), y)
    assert (h["tazminat_avro"], h["iade"]) == (tutar, True)


def test_ozel_ihtiyac_once_ve_koltuk_bitince(k):
    u = k.ucus("IST", "ADB", "2030-01-01 10:00")
    yeni = k.ucus("IST", "ADB", "2030-01-01 15:00", koltuk=1)
    once, sonra = k.yolcu(u), k.yolcu(u, ihtiyac="yalniz_cocuk")
    a = k.planla(u)
    durum = {
        s["rezervasyon_id"]: s["durum"] for s in k.oku("SELECT * FROM yerlestirme WHERE aksama_id = :a", a=a)
    }
    assert durum == {once: "koltuk_yok", sonra: "oneri"}
    assert k.yol(sonra) == [u], "onaydan önce hiçbir koltuk değişmemeli"
    k.onayla(a)
    assert (k.yol(sonra), k.yol(once)) == ([yeni], [u])
    k.tutarli()


def aktarma(k):
    """Aktarmaya 70 dakika var, 60'ı gerekli: 10 dakikaya kadar gecikme sorun değil, 11 dakika kaçırtır."""
    gelen = k.ucus("ADB", "IST", "2030-01-01 08:00", 60)
    londra = k.ucus("IST", "LHR", "2030-01-01 10:10", 240)
    ertesi = k.ucus("IST", "LHR", "2030-01-02 10:10", 240)
    return gelen, londra, ertesi, k.yolcu(gelen, londra)


def test_aktarmasini_kaciran_yeni_ucusa_gecer(k):
    gelen, londra, ertesi, y = aktarma(k)
    a = k.planla(gelen, 11)
    assert k.yol(y) == [gelen, londra]
    k.onayla(a)
    assert k.yol(y) == [gelen, ertesi]
    h = k.hak(a, y)
    assert (h["tazminat_avro"], h["konaklama"], h["incelenmeli"]) == (400, True, True)
    k.tutarli()


@pytest.mark.parametrize(("ikinci", "otel"), [("2030-06-01 23:30", False), ("2030-06-02 05:00", True)])
def test_geceyi_aktarmada_geciren_otel_alir(k, ikinci, otel):  # madde 10/1-b
    """Yeni ilk uçuş aynı gün kalkıyor, yolcu geceyi aktarma yerinde geçiriyor."""
    u = k.ucus("ESB", "TZX", "2030-06-01 10:00")
    y = k.yolcu(u)
    ilk = k.ucus("ESB", "IST", "2030-06-01 15:00", 60)
    son = k.ucus("IST", "TZX", ikinci)
    h = k.hak(k.planla(u), y)
    yol = k.oku("SELECT ucus_id FROM yerlestirme_ucus WHERE rezervasyon_id = :y ORDER BY sira", y=y)
    assert ([s["ucus_id"] for s in yol], h["konaklama"]) == ([ilk, son], otel)


@pytest.mark.parametrize(("gecikme", "iade", "ikram"), [
    (110, False, None),                       # iç hatta sınır 2 saat
    (240, False, "içecek, yemek"),
    (299, False, "içecek, yemek"),
    (300, True, "içecek, yemek, ara yemek"),  # 7/1: 5 saatten sonra iade
])  # fmt: skip
def test_aktarmasini_kaciran_ilk_ucusu_da_bekler(k, gecikme, iade, ikram):
    """Yeni aktarma kaçandan yalnızca 1 saat sonra; yolcu asıl geciken ilk uçuşu bekliyor."""
    gelen = k.ucus("ADB", "IST", "2030-01-01 08:00", 60)
    hazir = datetime(2030, 1, 1, 10) + timedelta(minutes=gecikme)
    kacan, _ = (k.ucus("IST", "ESB", str(hazir + timedelta(minutes=m))) for m in (-30, 30))
    y = k.yolcu(gelen, kacan)
    h = k.hak(k.planla(gelen, gecikme, "hava"), y)
    assert (h["iade"], h["ikram"], h["gec_varis_dk"]) == (iade, ikram, 60)


def test_aktarmasina_yetisen_yerinden_oynatilmaz(k):
    gelen, londra, _, y = aktarma(k)
    a = k.planla(gelen, 10)
    assert not k.oku("SELECT * FROM yerlestirme WHERE aksama_id = :a", a=a)
    k.onayla(a)
    assert k.yol(y) == [gelen, londra]


def hata(k, kod, is_):
    with pytest.raises(oracledb.DatabaseError) as h:
        is_()
    assert h.value.args[0].code == kod


def test_eskiyen_plan_onaylanamaz(k):
    u = k.ucus("IST", "ADB", "2030-01-01 10:00")
    yeni = k.ucus("IST", "ADB", "2030-01-01 15:00")
    k.yolcu(u)
    a = k.planla(u)
    k.planla(yeni, 60)
    k.onayla(a)  # yeni uçuş gecikse de hâlâ yetişiliyor
    hata(k, 20010, lambda: k.onayla(a))
    hata(k, 20002, lambda: k.planla(u))  # yerleşmemiş yolcu kalmadı


def test_iptal_edilen_ucusun_plani_yeniden_yapilabilir(k):
    u = k.ucus("IST", "ADB", "2030-01-01 10:00")
    ilk_yeni = k.ucus("IST", "ADB", "2030-01-01 12:00")
    sonraki = k.ucus("IST", "ADB", "2030-01-02 12:00")
    y = k.yolcu(u)
    k.planla(u, bildirim="2029-12-01 10:00")
    k.planla(ilk_yeni)
    a = k.planla(u, bildirim="2030-01-01 09:00")
    assert k.hak(a, y)["tazminat_avro"] == 0, "yolcuya bir ay önce haber verilmişti"
    k.onayla(a)
    assert k.yol(y) == [sonraki]


def test_onerilen_ucus_iptal_olursa_plan_uygulanmaz(k):
    u = k.ucus("IST", "ADB", "2030-01-01 10:00")
    yeni = k.ucus("IST", "ADB", "2030-01-01 15:00")
    k.yolcu(u)
    a = k.planla(u)
    k.planla(yeni)
    hata(k, 20012, lambda: k.onayla(a))


def test_yeni_gecikme_eski_taslagi_gecersiz_kilar(k):
    gelen, _, _, _ = aktarma(k)
    a = k.planla(gelen, 30)
    k.planla(gelen, 45)
    hata(k, 20010, lambda: k.onayla(a))


@pytest.mark.parametrize(("gecikme", "neden", "tutar", "iade"), [
    (None, "teknik", 100, True), (None, "hava", 0, True), (60, "teknik", None, True), (60, "hava", 0, False),
])  # fmt: skip
def test_yer_bulunamayan_yolcu_da_hizmet_alir(k, gecikme, neden, tutar, iade):
    """Üç gün içinde yer yok: en az bir gece bekleyecek, yemek ve otel hakkı var (madde 10/1)."""
    if gecikme:
        bozulan = k.ucus("ADB", "IST", "2030-07-01 08:00", 60)
        y = k.yolcu(bozulan, k.ucus("IST", "TZX", "2030-07-01 10:10"))
    else:
        bozulan = k.ucus("IST", "TZX", "2030-07-01 10:00")
        y = k.yolcu(bozulan)
    a = k.planla(bozulan, gecikme, neden)
    assert k.oku("SELECT durum FROM yerlestirme WHERE aksama_id = :a", a=a) == [{"durum": "koltuk_yok"}]
    h = k.hak(a, y)
    assert (h["ikram"], h["konaklama"]) == ("içecek, yemek, ara yemek", True)
    assert (h["tazminat_avro"], h["iade"]) == (tutar, iade)


def test_denetim_izi_silinemez(k):
    u = k.ucus("IST", "ADB", "2030-08-01 10:00")
    ilk, ikinci = k.ucus("IST", "ADB", "2030-08-01 12:00"), k.ucus("IST", "ADB", "2030-08-01 15:00")
    y = k.yolcu(u)
    eski = k.planla(u)
    a = k.planla(u)
    with k.b.cursor() as c:
        c.callproc("aksama_pkg.yolcu_degistir", [a, y, ikinci, None, k.kisi("operator")])
    k.onayla(a)
    izler = k.oku("SELECT * FROM denetim_izi WHERE aksama_id IN (:e, :a) ORDER BY iz_id", e=eski, a=a)
    assert [(i["aksama_id"], i["olay"], i["kim"]) for i in izler] == [
        (eski, "plan", None), (eski, "eskidi", None), (a, "plan", None), (a, "degisiklik", "Deneme Operatörü"), (a, "onay", "Deneme Amiri"),
    ]  # fmt: skip
    assert (izler[3]["rezervasyon_id"], izler[3]["eski_yol"], izler[3]["yeni_yol"]) == (
        y,
        f"T{ilk}",
        f"T{ikinci}",
    )
    assert izler[4]["ayrinti"] == (
        "1 yolcuya yeni uçuş, 0 yolcuya yer yok, 100 avro tazminat. Maddeler: 6/1, 9/1, 10/1; 6/2, 8/1"
    )
    for deyim in (
        "UPDATE denetim_izi SET kim = 'Başkası'",
        "DELETE FROM denetim_izi",
        "UPDATE kural_surumu SET ic_hat_avro = 1",
        "DELETE FROM kural_surumu",
    ):
        with k.b.cursor() as c:
            hata(k, 5715, lambda c=c, d=deyim: c.execute(d))


@pytest.mark.parametrize(("gun", "neden", "gecikme", "tutar", "madde", "kural"), [
    ("2024-12-09", "teknik", 240, 0, None, 1),       # 7/3 daha yoktu: gecikmeye tazminat yok
    ("2024-12-10", "teknik", 240, 100, "7/3, 8/1", 2),
    ("2024-12-10", "teknik", 179, 0, "7/3", 2),
    ("2024-12-09", "teknik", None, 100, "6/2, 8/1", 1),  # iptal tazminatı eskiden de vardı
])  # fmt: skip
def test_ucus_gunundeki_kural_uygulanir(k, gun, neden, gecikme, tutar, madde, kural):
    u = k.ucus("IST", "ADB", f"{gun} 10:00")
    y = k.yolcu(u)
    a = k.planla(u, gecikme, neden)
    h = k.hak(a, y)
    assert (h["tazminat_avro"], h["tazminat_madde"]) == (tutar, madde)
    assert k.oku("SELECT kural_no FROM aksama WHERE aksama_id = :a", a=a) == [{"kural_no": kural}]


def test_kural_turkiye_gunune_gore_ve_bosluk_olmaz(k):
    """9 Aralık 21.30 UTC, Türkiye'de 10 Aralık 00.30. 2012'den önce kural yok."""
    u = k.ucus("IST", "ADB", "2024-12-09 21:30")
    y = k.yolcu(u)
    assert k.hak(k.planla(u, 180), y)["tazminat_avro"] == 100
    hata(k, 20003, lambda: k.planla(k.ucus("IST", "ADB", "2011-12-30 10:00")))


def test_yeni_kural_eski_plani_degistirmez(k):
    ilk, sonra = k.ucus("IST", "ADB", "2039-12-31 10:00"), k.ucus("IST", "ADB", "2040-06-01 10:00")
    yeni = k.ucus("IST", "ADB", "2040-01-02 10:00")
    y1, y2 = k.yolcu(ilk), k.yolcu(sonra)
    a1 = k.planla(ilk)
    with k.b.cursor() as c:
        c.execute("INSERT INTO kural_surumu VALUES (3, DATE '2040-01-01', 'deneme', 150, 300, 500, 700, 120)")
        c.callproc("aksama_pkg.yolcu_degistir", [a1, y1, yeni, None, k.kisi("operator")])
    assert k.hak(a1, y1)["tazminat_avro"] == 100, "plan hangi kuralla başladıysa onunla kalır"
    a2 = k.planla(sonra, 120)
    assert k.hak(a2, y2)["tazminat_avro"] == 150
    # Yönetmelik metni 2 numaralı kuralın. İleri tarihli kuralın eklenmesi bugünkü planları etkilemez
    assert (plan_oku(k.b, a1)["metin_uygun"], plan_oku(k.b, a2)["metin_uygun"]) == (True, False)


def test_yetkiyi_oracle_da_denetler(k):
    """API atlanıp paket doğrudan çağrılsa da rol sorulur; planı hazırlayan ya da değiştiren onaylayamaz."""
    u = k.ucus("IST", "ADB", "2030-09-01 10:00")
    yeni, y = k.ucus("IST", "ADB", "2030-09-01 15:00"), k.yolcu(u)
    operator, amir, izleyici = (k.kisi(r) for r in ("operator", "amir", "izleyici"))

    def cagir(ad, *deger):
        with k.b.cursor() as c:
            c.callproc(f"aksama_pkg.{ad}", deger)

    def planla(kim):
        with k.b.cursor() as c:
            return int(c.callfunc("aksama_pkg.planla", oracledb.NUMBER,
                                  [u, "iptal", None, "teknik", datetime(2030, 9, 1), kim]))  # fmt: skip

    hata(k, 20030, lambda: planla(amir))
    a = planla(operator)
    for kim in (operator, izleyici, None, 999999):
        hata(k, 20030, lambda kim=kim: cagir("onayla", a, kim))
        hata(k, 20030, lambda kim=kim: cagir("reddet", a, kim))
    for kim in (amir, izleyici, None):
        hata(k, 20030, lambda kim=kim: cagir("yolcu_degistir", a, y, yeni, None, kim))
    with k.b.cursor() as c:  # operatör terfi etti: kendi hazırladığını yine onaylayamaz
        c.execute("UPDATE kullanici SET rol = 'amir' WHERE kullanici_id = :1", [operator])
    hata(k, 20031, lambda: cagir("onayla", a, operator))
    with k.b.cursor() as c:
        c.execute("UPDATE kullanici SET aktif = FALSE WHERE kullanici_id = :1", [amir])
    hata(k, 20030, lambda: cagir("onayla", a, amir))
    assert k.yol(y) == [u]
