"""Giriş, oturum ve roller. Her uç için kimin girebildiği tek tabloda."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app.giris import dogru_mu, ozetle

YENI = {"ucus_id": 1, "tur": "iptal", "neden": "hava"}
UCLAR = [  # (yöntem, yol, gövde, girebilen roller)
    ("GET", "/api/ucuslar?gun=2027-01-05", None, "operator amir izleyici"),
    ("GET", "/api/gunler", None, "operator amir izleyici"),
    ("GET", "/api/havalimanlari", None, "operator amir izleyici"),
    ("GET", "/api/ben", None, "operator amir izleyici"),
    ("GET", "/api/aksamalar", None, "operator amir izleyici"),
    ("GET", "/api/aksamalar/999999", None, "operator amir izleyici"),
    ("GET", "/api/aksamalar/999999/yolcular/1/secenekler", None, "operator amir izleyici"),
    ("GET", "/api/mevzuat/7/3", None, "operator amir izleyici"),
    ("POST", "/api/aksamalar", YENI | {"ucus_id": 999999}, "operator"),
    ("POST", "/api/aksamalar/999999/yolcular/1", {"u1": 1}, "operator"),
    ("POST", "/api/aksamalar/999999/asistan", None, "operator"),
    ("POST", "/api/aksamalar/999999/onay", {"surum": 0}, "amir"),
    ("POST", "/api/aksamalar/999999/red", {"surum": 0}, "amir"),
    ("POST", "/api/aksamalar/999999/bildirimler", None, "operator amir"),
]


@pytest.mark.parametrize(("yontem", "yol", "govde", "roller"), UCLAR)
def test_kim_nereye_girebilir(api, yontem, yol, govde, roller):
    kisiler = {"operator": api, "amir": api.amir, "izleyici": api.izleyici}
    assert api.yabanci.request(yontem, yol, json=govde).status_code == 401
    for rol, kisi in kisiler.items():
        kod = kisi.request(yontem, yol, json=govde).status_code
        assert (kod in (200, 404)) if rol in roller.split() else kod == 403, (rol, kod)


def test_tabloda_olmayan_uc_yok(api):
    """Yeni uç eklenip yetkisi unutulursa bu test durur."""
    acik = {("GET", "/api/saglik"), ("POST", "/api/giris"), ("POST", "/api/cikis")}
    var = {(m.upper(), y) for y, uc in api.app.openapi()["paths"].items() for m in uc}

    def kalip(y):
        y = y.split("?")[0].replace("999999", "{aksama_id}").replace("yolcular/1", "yolcular/{yolcu}")
        return y.replace("mevzuat/7/3", "mevzuat/{madde}")

    assert var - acik == {(m, kalip(y)) for m, y, *_ in UCLAR}
    assert api.yabanci.post("/api/cikis").status_code == 401


def test_sifre_ozeti():
    a, b = ozetle("gizli"), ozetle("gizli")
    assert a != b and "gizli" not in a, "aynı şifrenin özeti her hesapta farklı"
    assert dogru_mu("gizli", a) and not dogru_mu("Gizli", a) and not dogru_mu("", a)


@pytest.fixture
def biri(k, api):
    """Teste özel hesap; öteki testlerin oturumunu bozmaz."""
    with k.b.cursor() as c:
        c.execute("DELETE FROM giris_denemesi")
        c.execute(
            "DELETE FROM oturum WHERE kullanici_id IN (SELECT kullanici_id FROM kullanici WHERE kullanici_adi = 'biri')"
        )
        c.execute("DELETE FROM kullanici WHERE kullanici_adi = 'biri'")
        c.execute(
            "INSERT INTO kullanici (kullanici_adi, ad, rol, sifre_ozeti) VALUES ('biri', 'Biri', 'izleyici', :1)",
            [ozetle("dogru-sifre")],
        )
    k.b.commit()
    yield TestClient(api.app)
    with k.b.cursor() as c:
        c.execute("DELETE FROM giris_denemesi")
    k.b.commit()


def gir(istemci, sifre="dogru-sifre", ad="biri"):
    return istemci.post("/api/giris", json={"kullanici_adi": ad, "sifre": sifre})


def test_giris_ve_cikis(k, biri):
    y = gir(biri, ad=" Biri ")
    assert (y.status_code, y.json()["rol"]) == (200, "izleyici")
    assert "sifre" not in y.text
    cerez = y.headers["set-cookie"].lower()
    assert "httponly" in cerez and "samesite=strict" in cerez
    anahtar = biri.cookies["oturum"]
    assert anahtar not in str(k.oku("SELECT * FROM oturum")), "veritabanında yalnızca özeti durur"
    assert biri.get("/api/ben").json()["ad"] == "Biri"
    assert biri.post("/api/cikis").status_code == 204
    calan = TestClient(biri.app, cookies={"oturum": anahtar})
    assert calan.get("/api/ben").status_code == 401, "çıkıştan sonra kopyalanan anahtar da işe yaramaz"
    assert TestClient(biri.app, cookies={"oturum": "uydurma"}).get("/api/ben").status_code == 401


@pytest.mark.parametrize("deyim", [
    "UPDATE oturum SET bitis = SYS_EXTRACT_UTC(SYSTIMESTAMP) - 1/86400 WHERE kullanici_id = :1",
    "UPDATE kullanici SET aktif = FALSE WHERE kullanici_id = :1",
])  # fmt: skip
def test_suresi_dolan_ya_da_kapatilan_hesap_disarida_kalir(k, biri, deyim):
    no = gir(biri).json()["kullanici_id"]
    assert biri.get("/api/ben").status_code == 200
    with k.b.cursor() as c:
        c.execute(deyim, [no])
    k.b.commit()
    assert biri.get("/api/ben").status_code == 401


def test_sifre_denemek_kilitler(k, biri):
    """Aynı anda 12 yanlış deneme: en çok 5'i şifreye bakar. Olmayan ad da aynı cevabı alır."""
    for ad in ("biri", "olmayan"):
        with ThreadPoolExecutor(12) as h:
            yanitlar = list(h.map(lambda _, ad=ad: gir(TestClient(biri.app), "yanlis", ad), range(12)))
        assert sorted(y.status_code for y in yanitlar) == [401] * 5 + [429] * 7
        assert {y.json()["detail"] for y in yanitlar if y.status_code == 401} == {
            "Kullanıcı adı ya da şifre yanlış."
        }
    assert gir(biri).status_code == 429, "kilitliyken doğru şifre de girmez"
    with k.b.cursor() as c:
        c.execute("UPDATE giris_denemesi SET kilit_bitis = SYS_EXTRACT_UTC(SYSTIMESTAMP) - 1/86400")
    k.b.commit()
    assert gir(biri).status_code == 200
    assert k.oku("SELECT yanlis FROM giris_denemesi WHERE kullanici_adi = 'biri'") == [{"yanlis": 0}]


def test_bos_ad_ve_ayni_anda_dogru_giris(biri):
    assert gir(biri, ad="   ").status_code == 401
    assert gir(biri, "yanlis").status_code == 401
    with ThreadPoolExecutor(6) as h:
        assert {y.status_code for y in h.map(lambda _: gir(TestClient(biri.app)), range(6))} == {200}
