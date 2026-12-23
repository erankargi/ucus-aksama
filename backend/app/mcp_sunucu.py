"""MCP sunucusu: Claude gibi bir yapay zekâ aracı sisteme buradan soru sorar.  bash scripts/mcp.sh

Hiçbir araç kayıt değiştirmez. Plan yalnızca ekrandan, bir çalışan tarafından onaylanır.
Yolcu adı verilmez, yalnızca sayılar döner.
"""

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal

import oracledb
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from app import mevzuat
from app.gemini import AsistanHatasi, Gemini
from app.plan import AKTARMA_DK, TURKIYE, KararHatasi, cevir, plan_oku
from app.rapor import raporlar
from app.veritabani import ayarlar, satirlar, utc

mcp = MCPServer(
    "ucus-aksama",
    instructions="Hayalî bir havayolunun uçuş aksamalarını okur. Saatler Türkiye saatidir. Kayıt değiştirmez: "
    "plan onayı ve yolcu değişikliği yalnızca uygulamanın ekranından yapılır.",
    log_level="WARNING",
)
OKUR = ToolAnnotations(read_only_hint=True, open_world_hint=False)
Gun = Annotated[date, Field(description="Türkiye saatiyle uçuş günü, 2027-01-05 gibi")]
UcusNo = Annotated[str, Field(description="Uçuş numarası, HV103 gibi")]


@contextmanager
def salt_okur() -> Iterator[oracledb.Connection]:
    """Araç ne yaparsa yapsın sonunda geri alınır; hiçbir değişiklik kaydedilmez."""
    try:
        with oracledb.connect(**ayarlar()) as b:
            try:
                yield b
            finally:
                b.rollback()
    except KararHatasi as h:
        raise ToolError(str(h)) from None
    except oracledb.DatabaseError as h:
        raise ToolError(
            str(cevir(h) or "Veritabanına ulaşılamadı. Önce uygulama açılmalı: bash basla.sh")
        ) from None


def saat(zaman: datetime | None) -> str | None:
    return zaman.astimezone(TURKIYE).strftime("%d.%m.%Y %H:%M") if zaman else None


def gun_araligi(gun: date) -> dict[str, datetime]:
    bas = datetime(gun.year, gun.month, gun.day, tzinfo=TURKIYE)
    return {"bas": utc(bas), "son": utc(bas + timedelta(days=1))}


@mcp.tool(annotations=OKUR)
def gunun_durumu(gun: Gun) -> dict[str, Any]:
    """Bir gündeki uçuş, iptal ve gecikme sayısı; şu anki duruma göre aktarmasını kaçıracak ya da uçuşu iptal olup
    henüz yeni uçuşa geçmemiş yolcular."""
    with salt_okur() as b:
        aralik = gun_araligi(gun)
        ucus = satirlar(
            b,
            "SELECT COUNT(*) toplam, COUNT(CASE WHEN durum = 'iptal' THEN 1 END) iptal,"
            " COUNT(CASE WHEN durum = 'planli' AND gecikme_dk > 0 THEN 1 END) geciken"
            " FROM ucus WHERE kalkis >= :bas AND kalkis < :son",
            **aralik,
        )[0]
        if not ucus["toplam"]:
            gunler = satirlar(b, "SELECT MIN(kalkis) ilk, MAX(kalkis) son FROM ucus")[0]
            raise ToolError(
                f"Bu günde uçuş yok. Uçuşlar {saat(gunler['ilk'])} ile {saat(gunler['son'])} arasında."
            )
        bekleyen = satirlar(
            b,
            "SELECT u.ucus_no, u.nereden, u.nereye, u.durum, COUNT(*) yolcu"
            " FROM ucus u JOIN rezervasyon_ucus ru ON ru.ucus_id = u.ucus_id"
            " LEFT JOIN rezervasyon_ucus rn ON rn.rezervasyon_id = ru.rezervasyon_id AND rn.sira = ru.sira + 1"
            " LEFT JOIN ucus n ON n.ucus_id = rn.ucus_id"
            " WHERE u.kalkis >= :bas AND u.kalkis < :son AND (u.durum = 'iptal' OR"
            "  (n.durum = 'planli' AND n.tahmini_kalkis < u.tahmini_varis + :aktarma / 1440))"
            " GROUP BY u.ucus_no, u.nereden, u.nereye, u.durum ORDER BY yolcu DESC, u.ucus_no",
            aktarma=AKTARMA_DK,
            **aralik,
        )

        def grup(durum: str) -> dict[str, Any]:
            secilen = [s for s in bekleyen if s["durum"] == durum]
            return {
                "toplam": sum(s["yolcu"] for s in secilen),
                "ucuslar": [
                    f"{s['ucus_no']} {s['nereden']}-{s['nereye']}: {s['yolcu']} yolcu" for s in secilen
                ],
            }

        return {
            "ucus": ucus,
            "aktarmasini_kaciracak": grup("planli"),
            "iptal_ucusta_bekleyen": grup("iptal"),
        }


@mcp.tool(annotations=OKUR)
def gecikirse_ne_olur(
    ucus_no: UcusNo,
    gun: Gun,
    gecikme_dk: Annotated[int, Field(ge=1, le=2880)],
    neden: Literal["teknik", "operasyonel", "hava", "grev", "guvenlik"] = "teknik",
) -> dict[str, Any]:
    """Uçuş bu kadar gecikse kaç yolcu aktarmasını kaçırır, hangi uçuşlara geçerler, tazminat ne tutar?
    Deneme hesabıdır: uçuş gerçekten geciktirilmez, plan kaydedilmez."""
    with salt_okur() as b:
        ucus = satirlar(
            b,
            "SELECT ucus_id, durum, gecikme_dk FROM ucus WHERE ucus_no = :no AND kalkis >= :bas AND kalkis < :son",
            no=ucus_no.strip().upper(), **gun_araligi(gun),
        )  # fmt: skip
        if not ucus:
            raise ToolError(f"{gun:%d.%m.%Y} gününde {ucus_no} uçuşu yok.")
        if ucus[0]["durum"] == "iptal":
            raise ToolError("Bu uçuş iptal edilmiş.")
        with b.cursor() as c:
            no = int(
                c.callfunc(
                    "aksama_pkg.planla",
                    oracledb.NUMBER,
                    [ucus[0]["ucus_id"], "gecikme", gecikme_dk, neden, utc(datetime.now(UTC))],
                )
            )
        return {
            "simdiki_gecikme_dk": ucus[0]["gecikme_dk"],
            "kaydedildi": False,
            **ozetle(plan_oku(b, no), kaydedilen=False),
        }


def ozetle(p: dict[str, Any], kaydedilen: bool = True) -> dict[str, Any]:
    """Planın yolcu adı içermeyen özeti."""
    yeni = Counter(
        (y["nereye"], y["yeni_ucuslar"], saat(y["yeni_kalkis"]), saat(y["yeni_varis"]))
        for y in p["yolcular"]
        if y["yeni_ucuslar"]
    )
    ozet = {
        "ucus": f"{p['ucus_no']} {p['nereden']}-{p['nereye']}",
        "kalkis": saat(p["kalkis"]),
        "tur": p["tur"],
        "gecikme_dk": p["gecikme_dk"],
        "neden": p["neden"],
        "hakki_dogan_ya_da_yeri_degisen": len(p["yolcular"]),
        "aktarmasini_kaciran": sum(y["kacan_aktarma"] for y in p["yolcular"]),
        "yeni_ucus_bulunan": p["ozet"]["yer_onerilen"],
        "yer_bulunamayan": p["ozet"]["koltuk_bulunamayan"],
        "ozel_ihtiyacli": sum(y["ozel_ihtiyac"] != "yok" for y in p["yolcular"]),
        "tazminat_avro": p["ozet"]["tazminat_avro"],
        "yeni_ucuslar": [
            {"varis_yeri": yer, "ucuslar": u, "kalkis": k, "varis": v, "yolcu": n}
            for (yer, u, k, v), n in yeni.most_common(20)
        ],
    }
    if kaydedilen:
        ozet |= {"plan": p["aksama_id"], "durum": p["durum"], "karar_veren": p["karar_veren"]}
    return ozet


@mcp.tool(annotations=OKUR)
def planlar(
    durum: Literal["taslak", "onaylandi", "reddedildi", "eskidi"] | None = None,
) -> list[dict[str, Any]]:
    """Son 50 aksama planı, en yenisi önce. durum=taslak onay bekleyenlerdir."""
    with salt_okur() as b:
        bulunan = satirlar(
            b,
            "SELECT a.aksama_id plan, u.ucus_no, u.nereden, u.nereye, u.kalkis, a.tur, a.gecikme_dk, a.neden, a.durum"
            " FROM aksama a JOIN ucus u ON u.ucus_id = a.ucus_id WHERE a.durum = NVL(:durum, a.durum)"
            " ORDER BY a.aksama_id DESC FETCH FIRST 50 ROWS ONLY",
            durum=durum,
        )
        return [{**s, "kalkis": saat(s["kalkis"])} for s in bulunan]


@mcp.tool(annotations=OKUR)
def plan_ozeti(plan: int) -> dict[str, Any]:
    """Bir planın özeti: kaç yolcu etkilendi, kaçına yer bulundu, tazminat ne kadar, hangi uçuşlara geçiyorlar."""
    with salt_okur() as b:
        return ozetle(plan_oku(b, plan))


@mcp.tool(annotations=OKUR)
def ambar_raporlari() -> dict[str, Any]:
    """Veri ambarının raporları: en çok aksayan hatlar, tazminat maliyeti, kurtarılan aktarmalar, bekleme süreleri."""
    with salt_okur() as b:
        son = satirlar(b, "SELECT MAX(bitti) son FROM ambar_aktarim WHERE hata IS NULL")[0]["son"]
        return {"son_guncelleme": saat(son) or "Ambar henüz dolmadı.", "raporlar": raporlar(b)}


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
def yonetmelikte_ara(
    soru: Annotated[str, Field(min_length=3, max_length=500, description="Tam bir Türkçe cümle")],
) -> list[dict[str, str]]:
    """SHY-YOLCU yönetmeliğinde soruya anlamca en yakın maddeleri getirir. Soru Gemini'ye gider."""
    with salt_okur() as b:
        if not satirlar(b, "SELECT 1 FROM mevzuat WHERE vektor IS NOT NULL FETCH FIRST 1 ROW ONLY"):
            raise ToolError("Yönetmelik araması henüz hazır değil: ekrandan bir plan açılınca hazırlanır.")
        try:
            bulunan = mevzuat.ara(b, Gemini(lambda i: None), soru)
        except AsistanHatasi as h:
            raise ToolError(str(h)) from None
        return mevzuat.maddeleriyle(b, bulunan)


if __name__ == "__main__":
    mcp.run()
