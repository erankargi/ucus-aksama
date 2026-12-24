"""Uçuş aksama sistemi API'si. Hesabı ve kaydı PL/SQL, akışı LangGraph yapar; bu katman yalnızca taşır."""

from collections import Counter
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal, Self

import oracledb
from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime, BaseModel, Field, model_validator

from app import ajanlar, bildirim, giris
from app.akis import AJANLAR, Akis
from app.plan import KararHatasi, cevir, izleri_oku, plan_oku, secenekleri_oku
from app.veritabani import havuz_ac, islem, satirlar, utc

SITE = Path(__file__).resolve().parents[2] / "frontend" / "dist"


@asynccontextmanager
async def yasam(uygulama: FastAPI) -> AsyncIterator[None]:
    havuz = havuz_ac()
    akis = Akis(havuz, getattr(uygulama.state, "model_yap", None))
    uygulama.state.havuz, uygulama.state.akis = havuz, akis
    with islem(havuz) as b:
        taslaklar = satirlar(b, "SELECT aksama_id FROM aksama WHERE durum = 'taslak'")
    akis.yarim_kalanlari_surdur([t["aksama_id"] for t in taslaklar])
    bildirimci = bildirim.Bildirimci(havuz, getattr(uygulama.state, "gonder", bildirim.dene))
    akis.onaylandi = bildirimci.uyandir
    uygulama.state.bildirimci = bildirimci
    bildirimci.basla()
    yield
    akis.kapat()
    bildirimci.kapat()
    havuz.close(force=True)


app = FastAPI(title="Uçuş aksama sistemi", lifespan=yasam)
acik = APIRouter(prefix="/api")  # giriş istemeyenler: yalnızca sağlık ve giriş
api = APIRouter(prefix="/api", dependencies=[Depends(giris.oturumdaki)])


# scope="function": kayıt, cevap gönderilmeden önce tamamlanır
def baglanti(istek: Request) -> Iterator[oracledb.Connection]:
    with islem(istek.app.state.havuz) as b:
        yield b


def akis_ver(istek: Request) -> Akis:
    akis: Akis = istek.app.state.akis
    return akis


Baglanti = Annotated[oracledb.Connection, Depends(baglanti, scope="function")]
Akisi = Annotated[Akis, Depends(akis_ver)]
Kisi = Annotated[dict[str, Any], Depends(giris.oturumdaki)]
Operator = Annotated[dict[str, Any], Depends(giris.rol("operator"))]
Amir = Annotated[dict[str, Any], Depends(giris.rol("amir"))]


@app.exception_handler(oracledb.DatabaseError)
def veritabani_hatasi(_: Request, hata: oracledb.DatabaseError) -> JSONResponse:
    if (bilinen := cevir(hata)) is None:
        raise hata
    return JSONResponse({"detail": str(bilinen)}, status_code=bilinen.kod)


@app.exception_handler(KararHatasi)
def karar_hatasi(_: Request, hata: KararHatasi) -> JSONResponse:
    return JSONResponse({"detail": str(hata)}, status_code=hata.kod)


class YeniAksama(BaseModel):
    ucus_id: int
    tur: Literal["iptal", "gecikme"]
    gecikme_dk: int | None = Field(None, ge=1, le=2880)
    neden: Literal["teknik", "operasyonel", "hava", "grev", "guvenlik"]
    bildirim_zamani: AwareDatetime | None = None  # boşsa şimdi

    @model_validator(mode="after")
    def gecikme_tutarli(self) -> Self:
        if (self.tur == "gecikme") != (self.gecikme_dk is not None):
            raise ValueError("Gecikmede dakika yazılmalı, iptalde yazılmamalı.")
        return self


class Karar(BaseModel):
    surum: int  # ekranda görülen plan; bu arada değiştiyse karar geçmez


class YeniYol(BaseModel):
    u1: int
    u2: int | None = None


class GirisBilgisi(BaseModel):
    kullanici_adi: str = Field(max_length=40)
    sifre: str = Field(max_length=200)


UCUS = """
SELECT u.ucus_id, u.ucus_no, u.nereden, u.nereye, u.kalkis, u.varis, u.gecikme_dk, u.durum,
       u.tahmini_kalkis, u.tahmini_varis, k.koltuk, k.dolu
FROM ucus u JOIN (SELECT ucus_id, COUNT(*) koltuk, COUNT(rezervasyon_id) dolu
                  FROM ucus_koltuk GROUP BY ucus_id) k ON k.ucus_id = u.ucus_id
"""


@acik.get("/saglik")
def saglik(b: Baglanti) -> dict[str, str]:
    satirlar(b, "SELECT 1 FROM dual")
    return {"durum": "calisiyor"}


@acik.post("/giris")
def gir(g: GirisBilgisi, istek: Request, cevap: Response) -> Any:
    with islem(istek.app.state.havuz) as b:
        s = giris.gir(b, g.kullanici_adi, g.sifre)
    if s.kullanici is None:
        return JSONResponse({"detail": s.mesaj}, status_code=s.kod)
    # HttpOnly: sayfadaki kod anahtarı okuyamaz. SameSite=Strict: başka siteden gelen istek onu taşımaz
    cevap.set_cookie(
        giris.CEREZ, s.anahtar, max_age=int(giris.SURE.total_seconds()), path="/api", httponly=True,
        samesite="strict", secure=istek.url.scheme == "https",
    )  # fmt: skip
    return s.kullanici


@api.get("/ben")
def ben(kisi: Kisi) -> dict[str, Any]:
    return kisi


@api.post("/cikis", status_code=204)
def cik(istek: Request, cevap: Response) -> None:
    with islem(istek.app.state.havuz) as b:
        giris.cik(b, istek.cookies[giris.CEREZ])
    cevap.delete_cookie(giris.CEREZ, path="/api")


@api.get("/ucuslar")
def ucuslar(
    b: Baglanti, gun: date, nereden: str | None = None, nereye: str | None = None
) -> list[dict[str, Any]]:
    bas = datetime(gun.year, gun.month, gun.day)
    return satirlar(
        b,
        UCUS + " WHERE u.kalkis >= :bas AND u.kalkis < :son AND u.nereden = NVL(:nereden, u.nereden)"
        " AND u.nereye = NVL(:nereye, u.nereye) ORDER BY u.kalkis, u.ucus_id",
        bas=bas, son=bas + timedelta(days=1), nereden=nereden, nereye=nereye,
    )  # fmt: skip


@api.get("/gunler")
def gunler(b: Baglanti) -> list[date]:
    """Uçuş olan günler."""
    return [s["gun"].date() for s in satirlar(b, "SELECT DISTINCT TRUNC(kalkis) gun FROM ucus ORDER BY 1")]


@api.get("/havalimanlari")
def havalimanlari(b: Baglanti) -> dict[str, str]:
    return {s["kod"]: s["sehir"] for s in satirlar(b, "SELECT kod, sehir FROM havalimani ORDER BY sehir")}


@api.post("/aksamalar", status_code=201)
def aksama_ekle(y: YeniAksama, istek: Request, akis: Akisi, kisi: Operator) -> dict[str, Any]:
    with islem(istek.app.state.havuz) as b, b.cursor() as c:
        kimlik = int(c.callfunc(
            "aksama_pkg.planla", oracledb.NUMBER,
            [y.ucus_id, y.tur, y.gecikme_dk, y.neden, utc(y.bildirim_zamani or datetime.now(UTC)),
             kisi["kullanici_id"]],
        ))  # fmt: skip
    akis.baslat(kimlik)  # plan hazır ve kayıtlı; ajanlar arkada çalışır
    return ayrintili(istek, akis, kimlik)


@api.get("/aksamalar")
def aksamalar(b: Baglanti) -> list[dict[str, Any]]:
    return satirlar(
        b,
        "SELECT a.aksama_id, u.ucus_no, u.nereden, u.nereye, u.kalkis, a.tur, a.gecikme_dk, a.neden, a.durum,"
        " a.karar_veren, a.olusturma FROM aksama a JOIN ucus u ON u.ucus_id = a.ucus_id"
        " ORDER BY a.aksama_id DESC FETCH FIRST 100 ROWS ONLY",
    )


@api.get("/aksamalar/{aksama_id}")
def aksama_oku(aksama_id: int, istek: Request, akis: Akisi) -> dict[str, Any]:
    return ayrintili(istek, akis, aksama_id)


@api.get("/aksamalar/{aksama_id}/yolcular/{yolcu}/secenekler")
def secenekler(aksama_id: int, yolcu: int, b: Baglanti) -> list[dict[str, Any]]:
    return secenekleri_oku(b, aksama_id, yolcu)


def karar_ver(istek: Request, akis: Akis, aksama_id: int, karar: dict[str, Any]) -> dict[str, Any]:
    with islem(istek.app.state.havuz) as b:
        plan_oku(b, aksama_id)  # plan yoksa 404
    akis.karar(aksama_id, karar)
    return ayrintili(istek, akis, aksama_id)


@api.post("/aksamalar/{aksama_id}/onay")
def onayla(aksama_id: int, y: Karar, istek: Request, akis: Akisi, kisi: Amir) -> dict[str, Any]:
    return karar_ver(istek, akis, aksama_id, {"tur": "onay", "kim": kisi["kullanici_id"], "surum": y.surum})


@api.post("/aksamalar/{aksama_id}/red")
def reddet(aksama_id: int, y: Karar, istek: Request, akis: Akisi, kisi: Amir) -> dict[str, Any]:
    return karar_ver(istek, akis, aksama_id, {"tur": "red", "kim": kisi["kullanici_id"], "surum": y.surum})


@api.post("/aksamalar/{aksama_id}/yolcular/{yolcu}")
def yolcu_degistir(
    aksama_id: int, yolcu: int, y: YeniYol, istek: Request, akis: Akisi, kisi: Operator
) -> dict[str, Any]:
    return karar_ver(
        istek,
        akis,
        aksama_id,
        {"tur": "degistir", "yolcu": yolcu, "u1": y.u1, "u2": y.u2, "kim": kisi["kullanici_id"]},
    )


@api.post("/aksamalar/{aksama_id}/asistan")
def asistana_yeniden_sor(aksama_id: int, istek: Request, akis: Akisi, _: Operator) -> dict[str, Any]:
    return karar_ver(istek, akis, aksama_id, {"tur": "yenile"})


@api.post("/aksamalar/{aksama_id}/bildirimler")
def bildirimleri_yeniden_dene(
    aksama_id: int, istek: Request, akis: Akisi, _: Annotated[Any, Depends(giris.rol("operator", "amir"))]
) -> dict[str, Any]:
    """Gönderilemeyen mesajları yeniden kuyruğa alır."""
    with islem(istek.app.state.havuz) as b:
        bildirim.yeniden_dene(b, aksama_id)
    istek.app.state.bildirimci.uyandir()
    return ayrintili(istek, akis, aksama_id)


def ayrintili(istek: Request, akis: Akis, aksama_id: int) -> dict[str, Any]:
    """Plan ve ajanların yazdıkları birlikte."""
    # Akış kaydı da havuzdan bağlantı alır. Bir bağlantı tutarken ikincisi istenmez: on istek aynı anda
    # gelince hepsi birbirini beklerdi
    calisiyor = akis.calisiyor(aksama_id)
    cikti = akis.ciktilar(aksama_id)
    ajan_durumlari = akis.ajan_durumlari(aksama_id, cikti)
    with islem(istek.app.state.havuz) as b:
        p = plan_oku(b, aksama_id)
        p["bildirim"] = bildirim.ozet(b, aksama_id)
        gidenler = bildirim.durumlar(b, aksama_id) if p["bildirim"] else {}
        p["izler"] = izleri_oku(b, aksama_id)

    def cevaplar(ad: str) -> dict[str, dict[str, Any]]:
        sonuc: dict[str, dict[str, Any]] = (cikti.get(ad) or {}).get("cevaplar", {})
        return sonuc

    if not p["metin_uygun"]:
        next(a for a in ajan_durumlari if a["ad"] == "haklar").update(durum="atlandi", sure_ms=None)
    haklar, mesajlar, yerler = (cevaplar(ad) for ad in ("haklar", "mesaj", "yerlestirme"))
    # Düzeltme turundan sonra da geçemeyenler; akış sürerken henüz belli değil
    elenen: dict[str, dict[str, str]] = {} if calisiyor else cikti.get("hatalar") or {}
    gruplar = []
    for g, uyeler in ajanlar.grupla(p["yolcular"], ajanlar.hak_grubu).items():
        cevap = haklar.get(g)
        # Denetimden geçmemiş cevap akışın ortasında görünmesin
        if cevap and ajanlar.hak_denetle(cevap, uyeler[0]):
            cevap = None
        ilk = uyeler[0]
        gec = [y["gec_varis_dk"] for y in uyeler if y["gec_varis_dk"] is not None]
        gruplar.append({
            "yolcu_sayisi": len(uyeler),
            **{a: ilk[a] for a in ("tazminat_avro", "tazminat_madde", "hizmet_madde", "iade", "incelenmeli")},
            "yeri_degisen": ilk["durum"] is not None,
            "gec_varis_dk": [min(gec), max(gec)] if gec else None,
            "nedenler": list(dict.fromkeys(y["tazminat_nedeni"] for y in uyeler)),
            "elendi": g in elenen.get("haklar", {}),
            "asistan": cevap and {
                "maddeler": cevap["maddeler"], "gerekce": cevap["gerekce"],
                "uyusuyor": ajanlar.kodla_uyusuyor(cevap, ilk),
            },
        })  # fmt: skip
    for y in p["yolcular"]:
        grup = ajanlar.mesaj_grubu(y)
        m = mesajlar.get(grup)
        giden = gidenler.get(y["rezervasyon_id"])
        y["bildirim"] = giden and {a: giden[a] for a in ("durum", "deneme", "hata")}
        if giden:  # yolcuya ne gittiyse o görünür
            y["mesaj"], y["hazir_metin"] = giden["metin"], giden["hazir_metin"]
        elif calisiyor and not m:
            y["mesaj"], y["hazir_metin"] = None, False
        else:
            y["mesaj"], y["hazir_metin"] = bildirim.yazilacak(p, y, m)
        y["mesaj_elendi"] = grup in elenen.get("mesaj", {})
        no = str(y["rezervasyon_id"])
        y["elendi"] = no in elenen.get("yerlestirme", {})
        simdi = [y["yeni_ucuslar"], y["yeni_kalkis"] and y["yeni_kalkis"].isoformat()]
        kod = (cikti.get("kod") or {}).get(no)
        # Uçuş sonradan değiştiyse kodun söylediği eskimiştir
        y["kod"] = {a: kod[a] for a in ("secilen", "metin")} if kod and kod["icin"] == simdi else None
        o = yerler.get(no)
        y["asistan"], y["calisan_secti"] = None, False
        if o and ajanlar.yer_denetle(o) is None:
            s = o["secilen"]
            if simdi == o["icin"] or (s and simdi == [s["ucuslar"], s["kalkis"]]):
                y["asistan"] = {"gerekce": o["gerekce"], "secilen": s}
            else:  # gerekçe başka bir uçuş için yazılmıştı
                y["calisan_secti"] = True
    p["hak_gruplari"] = sorted(gruplar, key=lambda g: -g["yolcu_sayisi"])
    p["asistan"] = {
        "calisiyor": calisiyor,
        "notlar": sorted({n for ad in AJANLAR if (n := (cikti.get(ad) or {}).get("not"))}),
        "ajanlar": ajan_durumlari,
        "duzeltilen": 0
        if calisiyor
        else sum(g in cevaplar(ad) for ad, gs in (cikti.get("ilk_hatalar") or {}).items() for g in gs),
        "elenen": [
            {"ajan": ad, "neden": n, "adet": adet}
            for ad, hs in elenen.items()
            for n, adet in Counter(hs.values()).items()
        ],
    }
    return p


@api.get("/mevzuat/{madde:path}")
def mevzuat(madde: str, b: Baglanti) -> dict[str, str]:
    bulunan = satirlar(
        b,
        "SELECT madde, baslik, metin FROM mevzuat WHERE madde IN (:tam, :fikra) ORDER BY LENGTH(madde) DESC",
        tam=madde, fikra=madde.partition("-")[0],
    )  # fmt: skip
    if not bulunan:
        raise KararHatasi("Madde bulunamadı.", 404)
    return bulunan[0]


app.include_router(acik)
app.include_router(api)
if SITE.is_dir():
    app.mount("/", StaticFiles(directory=SITE, html=True))
