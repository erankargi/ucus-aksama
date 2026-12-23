"""Planı okur ve çalışanın kararını PL/SQL'e iletir."""

from datetime import datetime, timedelta, timezone
from typing import Any

import oracledb

from app.veritabani import satirlar

TURKIYE = timezone(timedelta(hours=3))
AKTARMA_DK = 60  # paket.sql ile aynı

# Paketteki RAISE_APPLICATION_ERROR kodları
HATA_KODLARI = {20001: 404, 20002: 409, 20010: 409, 20012: 409, 20013: 409}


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
                c.callproc("aksama_pkg.onayla", [aksama_id, k["kim"]])
            elif k["tur"] == "red":
                c.callproc("aksama_pkg.reddet", [aksama_id, k["kim"]])
            elif k["tur"] == "degistir":
                c.callproc("aksama_pkg.yolcu_degistir", [aksama_id, k["yolcu"], k["u1"], k["u2"]])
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


def plan_oku(b: oracledb.Connection, aksama_id: int) -> dict[str, Any]:
    bulunan = satirlar(
        b,
        "SELECT a.*, u.ucus_no, u.nereden, u.nereye, u.kalkis, u.tahmini_kalkis FROM aksama a"
        " JOIN ucus u ON u.ucus_id = a.ucus_id WHERE a.aksama_id = :id",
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
    ozet = {
        "yer_onerilen": sum(y["durum"] in ("oneri", "uygulandi") for y in yolcular),
        "koltuk_bulunamayan": sum(y["durum"] == "koltuk_yok" for y in yolcular),
        "tazminat_avro": sum(y["tazminat_avro"] or 0 for y in yolcular),
        "incelenmesi_gereken": sum(y["incelenmeli"] for y in yolcular),
    }
    return {**bulunan[0], "ozet": ozet, "yolcular": yolcular}
