"""Planı okur, özel yolculara daha uygun uçuş arar ve çalışanın kararını PL/SQL'e iletir."""

from datetime import datetime, timedelta, timezone
from typing import Any

import oracledb

from app.mevzuat import METIN_KURALI
from app.veritabani import satirlar

TURKIYE = timezone(timedelta(hours=3))
AKTARMA_DK = 60  # paket.sql ile aynı
RAHAT_AKTARMA_DK = 90  # hareket kısıtlı yolcunun aktarması bundan kısa olmasın

# Paketteki RAISE_APPLICATION_ERROR kodları
HATA_KODLARI = {
    20001: 404,
    20002: 409,
    20003: 409,
    20030: 403,
    20031: 403,
    20010: 409,
    20012: 409,
    20013: 409,
    20014: 409,
}


class KararHatasi(Exception):
    def __init__(self, mesaj: str, kod: int) -> None:
        super().__init__(mesaj)
        self.kod = kod


def cevir(hata: oracledb.DatabaseError) -> KararHatasi | None:
    """Paketin bilerek verdiği hatayı kullanıcıya gösterilecek mesaja çevirir."""
    ayrinti = hata.args[0]
    if (kod := HATA_KODLARI.get(ayrinti.code)) is None:
        return None
    return KararHatasi(ayrinti.message.split("\n")[0].split(": ", 1)[1], kod)


def karari_uygula(b: oracledb.Connection, aksama_id: int, k: dict[str, Any]) -> None:
    try:
        with b.cursor() as c:
            if k["tur"] == "onay":
                c.callproc("aksama_pkg.onayla", [aksama_id, k["kim"], k["surum"]])
            elif k["tur"] == "red":
                c.callproc("aksama_pkg.reddet", [aksama_id, k["kim"], k["surum"]])
            elif k["tur"] == "degistir":
                c.callproc("aksama_pkg.yolcu_degistir", [aksama_id, k["yolcu"], k["u1"], k["u2"], k["kim"]])
    except oracledb.DatabaseError as h:
        if bilinen := cevir(h):
            raise bilinen from None
        raise


def gece_var(bas: datetime, son: datetime) -> bool:
    """Aralıkta Türkiye saatiyle gece üç var mı, yani yolcu geceyi havalimanında mı geçiriyor?"""
    uc = bas.astimezone(TURKIYE).replace(hour=3, minute=0, second=0, microsecond=0)
    if uc < bas:
        uc += timedelta(days=1)
    return uc < son


def secenekleri_oku(
    b: oracledb.Connection, aksama_id: int, yolcu: int, adet: int = 10
) -> list[dict[str, Any]]:
    with b.cursor() as c:
        imlec = c.callfunc("aksama_pkg.secenekler", oracledb.DB_TYPE_CURSOR, [aksama_id, yolcu, adet])
        yollar = [(int(u1), u2 and int(u2)) for u1, u2, _, _ in imlec]
    # Yolcu bozulan uçuştan önce başka uçuşa biniyorsa oradan indiği an; o bekleme de aktarmadır
    inis = satirlar(
        b,
        "SELECT MAX(u.tahmini_varis) an FROM yerlestirme y JOIN rezervasyon_ucus ru"
        " ON ru.rezervasyon_id = y.rezervasyon_id AND ru.sira < y.bozulan_sira JOIN ucus u ON u.ucus_id = ru.ucus_id"
        " WHERE y.aksama_id = :a AND y.rezervasyon_id = :y",
        a=aksama_id, y=yolcu,
    )[0]["an"]  # fmt: skip
    sonuc = []
    for u1, u2 in yollar:
        ucus = satirlar(
            b,
            "SELECT ucus_no, tahmini_kalkis, tahmini_varis FROM ucus WHERE ucus_id IN (:u1, :u2)"
            " ORDER BY tahmini_kalkis",
            u1=u1, u2=u2,
        )  # fmt: skip
        inisler = ([inis] if inis else []) + [u["tahmini_varis"] for u in ucus[:-1]]
        aktarmalar = (
            list(zip(inisler, [u["tahmini_kalkis"] for u in ucus][-len(inisler) :], strict=True))
            if inisler
            else []
        )
        sonuc.append({
            "u1": u1, "u2": u2, "ucuslar": " + ".join(u["ucus_no"] for u in ucus),
            "kalkis": ucus[0]["tahmini_kalkis"], "varis": ucus[-1]["tahmini_varis"],
            "aktarma_dk": min((round((k - i).total_seconds() / 60) for i, k in aktarmalar), default=None),
            "gece_aktarma": any(gece_var(i, k) for i, k in aktarmalar),
        })  # fmt: skip
    return sonuc


def varis_gunu(y: dict[str, Any], varis: datetime) -> str:
    gun = (varis.astimezone(TURKIYE).date() - y["planlanan_varis"].astimezone(TURKIYE).date()).days
    return "planlanan gün" if gun <= 0 else f"planlanandan {gun} gün geç"


def oneri_mi(y: dict[str, Any], s: dict[str, Any]) -> bool:
    return bool(s["varis"] == y["yeni_varis"] and s["kalkis"] == y["yeni_kalkis"])


def _kisa(y: dict[str, Any], s: dict[str, Any]) -> bool:
    dk = s["aktarma_dk"]
    return y["ozel_ihtiyac"] == "hareket_kisitli" and dk is not None and dk < RAHAT_AKTARMA_DK


def daha_uygun(
    y: dict[str, Any], secenekler: list[dict[str, Any]], simdiki: dict[str, Any]
) -> tuple[int, str] | None:
    """Özel ihtiyaçlı yolcu için aynı gün varan daha uygun uçuşun numarası ve nedeni.

    Geceyi aktarmada geçirmek, hareket kısıtlının kısa aktarmasından ağırdır. Eşitse erken varan kalır.
    """

    def sorun(s: dict[str, Any]) -> int:
        return 2 * int(s["gece_aktarma"]) + int(_kisa(y, s))

    gun = varis_gunu(y, simdiki["varis"])
    adaylar = [
        (sorun(s), i)
        for i, s in enumerate(secenekler, 1)
        if varis_gunu(y, s["varis"]) == gun and sorun(s) < sorun(simdiki)
    ]
    if not adaylar:
        return None
    no = min(adaylar)[1]
    if simdiki["gece_aktarma"] and not secenekler[no - 1]["gece_aktarma"]:
        return no, "Bu uçuşla geceyi aktarma yerinde geçirmez."
    dk = secenekler[no - 1]["aktarma_dk"]
    return no, "Bu uçuşla " + (f"aktarma için {dk} dakikası olur." if dk else "aktarma yapmaz.")


def ozel_yolcuya_bak(y: dict[str, Any], secenekler: list[dict[str, Any]]) -> dict[str, Any]:
    """Yapay zekâdan bağımsız kontrol: gece aktarmada mı geçiyor, aktarma çok mu kısa, daha uygunu var mı?"""
    simdiki = next((s for s in secenekler if oneri_mi(y, s)), None)
    sonuc: dict[str, Any] = {
        "icin": [y["yeni_ucuslar"], y["yeni_kalkis"] and y["yeni_kalkis"].isoformat()],
        "secilen": None,
        "metin": "Aktarma süresi ve gece beklemesi uygun."
        if simdiki and simdiki["aktarma_dk"] is not None
        else "Aktarmasız uçuyor.",
    }
    if y["durum"] == "koltuk_yok":
        sonuc["metin"] = "Üç gün içinde boş yer yok, yolcuyla sen ilgilen."
    elif simdiki is None:  # çalışan listenin dışında bir uçuş seçmiş
        sonuc["metin"] = "Bu uçuşa kod bakamadı, sen kontrol et."
    elif bulunan := daha_uygun(y, secenekler, simdiki):
        s = secenekler[bulunan[0] - 1]
        sonuc["secilen"] = {
            **{a: s[a] for a in ("u1", "u2", "ucuslar")},
            **{a: s[a].isoformat() for a in ("kalkis", "varis")},
        }
        sonuc["metin"] = bulunan[1]
    elif simdiki["gece_aktarma"]:
        sonuc["metin"] = "Geceyi aktarma yerinde geçiriyor; aynı gün varan daha uygun uçuş yok."
    elif _kisa(y, simdiki):
        sonuc["metin"] = (
            f"Aktarma için yalnızca {simdiki['aktarma_dk']} dakikası var; aynı gün varan daha uygun uçuş yok."
        )
    return sonuc


OLAGANUSTU = {"hava": "Kötü hava", "grev": "Grev", "guvenlik": "Güvenlik riski"}


def tazminat_nedeni(a: dict[str, Any], y: dict[str, Any]) -> str:
    """PL/SQL'in tazminat kararını, dayandığı kuralla tek cümlede anlatır."""
    if y["ic_hat"]:
        hat = "iç hatta"
    else:
        km = y["mesafe_km"]
        hat = (
            "1.500 km'ye kadar"
            if km <= 1500
            else "1.500-3.500 km arası"
            if km <= 3500
            else "3.500 km'den uzun"
        )
        hat += " dış hatta"
    tutar = f"{hat} {y['tazminat_avro']:g} avro" if y["tazminat_avro"] else ""
    olagan = OLAGANUSTU.get(a["neden"])
    if a["tur"] == "gecikme":
        if a["gecikme_siniri_dk"] is None:
            return "Uçuş günü yürürlükte olan kuralda gecikme için tazminat yok."
        if olagan:
            return f"Neden {olagan.lower()}: gecikme tazminatı yalnızca teknik ve operasyonel nedenlerde doğuyor."
        if y["tazminat_avro"] is None:
            return "Yeni uçuş bulunamadığı için ne kadar geç varacağı belli değil, tazminatı sen incele."
        if tutar:
            return f"Neden havayolundan kaynaklanıyor ve yolcu en az {a['gecikme_siniri_dk'] // 60} saat geç varıyor: {tutar}."
        return f"Yolcu {a['gecikme_siniri_dk'] // 60} saatten az geç varıyor, tazminat doğmuyor."
    kural = {
        "6/4": f"{olagan} olağanüstü hâl sayıldığı için tazminat doğmuyor.",
        "6/2-1": "En az 14 gün önce haber verildiği için tazminat doğmuyor.",
        "6/2-2": "7-14 gün önce haber verildi ve yolcu en çok 4 saat geç varıyor, tazminat doğmuyor.",
        "6/2-3": "7 günden az kala haber verildi ama yolcu en çok 2 saat geç varıyor, tazminat doğmuyor.",
    }
    if y["tazminat_madde"] in kural:
        return kural[y["tazminat_madde"]]
    erken = a["kalkis"] - a["bildirim_zamani"] >= timedelta(days=7)
    haber = "7-14 gün önce" if erken else "7 günden az kala"
    if y["yeni_varis"] is None:
        return f"{haber} haber verildi ve yeni uçuş bulunamadı: {tutar}."
    return f"{haber} haber verildi ve yolcu {4 if erken else 2} saatten fazla geç varıyor: {tutar}."


def izleri_oku(b: oracledb.Connection, aksama_id: int) -> list[dict[str, Any]]:
    return satirlar(
        b,
        "SELECT i.olay, i.kim, i.zaman, i.eski_yol, i.yeni_yol, i.ayrinti, i.rezervasyon_id, yo.ad yolcu FROM denetim_izi i"
        " LEFT JOIN rezervasyon r ON r.rezervasyon_id = i.rezervasyon_id"
        " LEFT JOIN yolcu yo ON yo.yolcu_id = r.yolcu_id WHERE i.aksama_id = :id ORDER BY i.iz_id",
        id=aksama_id,
    )


def plan_oku(b: oracledb.Connection, aksama_id: int) -> dict[str, Any]:
    bulunan = satirlar(
        b,
        "SELECT a.*, u.ucus_no, u.nereden, u.nereye, u.kalkis, u.tahmini_kalkis, h.ad hazirlayan,"
        " k.kaynak kural_kaynagi, k.gecikme_siniri_dk,"
        " (SELECT NVL(MAX(i.iz_id), 0) FROM denetim_izi i WHERE i.aksama_id = a.aksama_id) surum"
        " FROM aksama a JOIN ucus u ON u.ucus_id = a.ucus_id JOIN kural_surumu k ON k.kural_no = a.kural_no"
        " LEFT JOIN kullanici h ON h.kullanici_id = a.hazirlayan_id WHERE a.aksama_id = :id",
        id=aksama_id,
    )
    if not bulunan:
        raise KararHatasi("Plan bulunamadı.", 404)
    # Hakkı doğan ya da yeri değişen her yolcu; yeri değişmeyenin yerleştirme alanları boştur
    yolcular = satirlar(
        b,
        "WITH mesafe AS (SELECT nereden, nereye, aksama_pkg.mesafe_km(nereden, nereye) km FROM ("
        "  SELECT DISTINCT r.nereden, r.nereye FROM hak h JOIN rezervasyon r ON r.rezervasyon_id = h.rezervasyon_id"
        "  WHERE h.aksama_id = :id))"
        " SELECT h.*, yo.ad, yo.ozel_ihtiyac, r.nereden, r.nereye, r.planlanan_varis,"
        "  y.durum, y.bozulan_ucus_id, y.yeni_kalkis, y.yeni_varis, m.km mesafe_km,"
        " (SELECT LISTAGG(f.ucus_no, ' + ') WITHIN GROUP (ORDER BY ru.sira) FROM rezervasyon_ucus ru"
        "  JOIN ucus f ON f.ucus_id = ru.ucus_id"
        "  WHERE ru.rezervasyon_id = h.rezervasyon_id AND ru.sira < y.bozulan_sira) kalan_ucuslar,"
        " (SELECT COUNT(*) = 2 FROM havalimani hl WHERE hl.kod IN (r.nereden, r.nereye) AND hl.ulke = 'TR') ic_hat,"
        " (SELECT LISTAGG(f.ucus_no, ' + ') WITHIN GROUP (ORDER BY yu.sira) FROM yerlestirme_ucus yu"
        "  JOIN ucus f ON f.ucus_id = yu.ucus_id"
        "  WHERE yu.aksama_id = h.aksama_id AND yu.rezervasyon_id = h.rezervasyon_id) yeni_ucuslar"
        " FROM hak h JOIN rezervasyon r ON r.rezervasyon_id = h.rezervasyon_id"
        " JOIN yolcu yo ON yo.yolcu_id = r.yolcu_id"
        " JOIN mesafe m ON m.nereden = r.nereden AND m.nereye = r.nereye"
        " LEFT JOIN yerlestirme y ON y.aksama_id = h.aksama_id AND y.rezervasyon_id = h.rezervasyon_id"
        " WHERE h.aksama_id = :id ORDER BY h.rezervasyon_id",
        id=aksama_id,
    )
    for y in yolcular:  # gecikmede yeri değişen yolcu geciken uçuşa yine biner, sonraki uçuşu değişir
        y["kacan_aktarma"] = bulunan[0]["tur"] == "gecikme" and y["durum"] is not None
        y["tazminat_nedeni"] = tazminat_nedeni(bulunan[0], y)
    ozet = {
        "yer_onerilen": sum(y["durum"] in ("oneri", "uygulandi") for y in yolcular),
        "koltuk_bulunamayan": sum(y["durum"] == "koltuk_yok" for y in yolcular),
        "tazminat_avro": sum(y["tazminat_avro"] or 0 for y in yolcular),
        "incelenmesi_gereken": sum(y["incelenmeli"] for y in yolcular),
    }
    # Yönetmelikte arama tek bir metinde yapılır; başka kuralla hesaplanan plan o metinle açıklanamaz
    metin_uygun = bulunan[0]["kural_no"] == METIN_KURALI
    return {**bulunan[0], "metin_uygun": metin_uygun, "ozet": ozet, "yolcular": yolcular}
