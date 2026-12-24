"""SHY-YOLCU yönetmeliğini fıkralara böler ve anlamca yakın fıkraları Oracle'da vektörle arar."""

import array
import re
from pathlib import Path
from typing import NamedTuple, Protocol

import oracledb

from app.veritabani import satirlar

METIN = Path(__file__).resolve().parents[2] / "veri" / "shy-yolcu.txt"
METIN_KURALI = 2  # metnin karşılığı olan kural_surumu satırı; metin yenilenince bu da değişir
BOYUT = 768


class Gomucu(Protocol):
    def gom(self, metinler: list[str]) -> list[list[float]]: ...


class Parca(NamedTuple):
    madde: str  # "7/3"; tanımlarda bent de var: "4/1-ğ"
    baslik: str
    metin: str


def bol(metin: str) -> list[Parca]:
    parcalar: list[Parca] = []
    satir = metin.splitlines()
    baslik, no = "", ""
    for i, s in enumerate(satir):
        if s.startswith("GEÇİCİ MADDE"):  # yalnızca COVID-19 dönemi içindi
            no = ""
            continue
        if i + 1 < len(satir) and satir[i + 1].startswith("MADDE "):
            baslik = s
            continue
        if re.search(r"BÖLÜM$|^BİRİNCİ|^Uygulama Esasları$|^Çeşitli ve Son", s):
            continue
        if m := re.match(r"MADDE (\d+) – ", s):
            no, s = m[1], s[m.end() :]
        if not no:
            continue
        if m := re.match(r"\((\d+)\) ", s):
            parcalar.append(Parca(f"{no}/{m[1]}", baslik, s[m.end() :]))
        elif no == "4" and (m := re.match(r"([a-zçğıöşü])\) ", s)):
            parcalar.append(Parca(f"4/1-{m[1]}", baslik, s[m.end() :]))
        else:
            son = parcalar[-1]
            parcalar[-1] = son._replace(metin=f"{son.metin}\n{s}")
    return [p for p in parcalar if p.madde != "4/1"]  # yalnızca "Bu Yönetmelikte geçen;"


def yukle(b: oracledb.Connection) -> None:
    """Metin değiştiyse tabloyu yeniler; değişmediyse hesaplanmış vektörlere dokunmaz."""
    yeni = bol(METIN.read_text(encoding="utf-8"))
    eski = satirlar(b, "SELECT madde, baslik, metin FROM mevzuat")
    if {tuple(e.values()) for e in eski} == set(yeni):
        return
    with b.cursor() as c:
        c.execute("DELETE FROM mevzuat")
        c.executemany("INSERT INTO mevzuat (madde, baslik, metin) VALUES (:1, :2, :3)", yeni)


def aranacak(p: dict[str, str]) -> str:
    """Vektörü çıkarılan metin: yönetmelik gecikmeye "tehir" der, yolcu demez."""
    metin = re.sub(r"\((?:Ek|Değişik):RG-[^)]*\)\s*", "", p["metin"])
    return re.sub(r"\b([Tt]ehir)", r"\1 (gecikme)", f"title: {p['baslik']} | text: {metin}")


def var_mi(madde: str, gorulen: dict[str, str]) -> bool:
    """`madde` aramada görülen bir fıkra ya da onun gerçekten var olan bendi mi? Örnek: 8/1, 8/1-b"""
    if madde in gorulen:
        return True
    fikra, _, bent = madde.partition("-")
    return (
        bool(bent) and re.search(rf"^{re.escape(bent)}\) ", gorulen.get(fikra, ""), re.MULTILINE) is not None
    )


def ayir(madde: str) -> list[str]:
    """Model iki bendi tek numarada yazabiliyor: "7/1-c-3" → 7/1-c ve 7/1-3. İkisi de ayrıca denetlenir."""
    fikra, *bentler = madde.split("-")
    return [f"{fikra}-{b}" for b in bentler] if len(bentler) > 1 else [madde]


def vektorle(b: oracledb.Connection, model: Gomucu) -> None:
    """Vektörü eksik fıkralar için bir kez model çağırır."""
    eksik = satirlar(b, "SELECT madde, baslik, metin FROM mevzuat WHERE vektor IS NULL")
    if not eksik:
        return
    vektorler = model.gom([aranacak(e) for e in eksik])
    with b.cursor() as c:
        c.executemany(
            "UPDATE mevzuat SET vektor = :1 WHERE madde = :2",
            [(array.array("f", v), e["madde"]) for v, e in zip(vektorler, eksik, strict=True)],
        )


def ara(b: oracledb.Connection, model: Gomucu, soru: str, adet: int = 5) -> list[dict[str, str]]:
    (vektor,) = model.gom([f"task: search result | query: {soru}"])
    return satirlar(
        b,
        "SELECT madde, baslik, metin FROM mevzuat WHERE vektor IS NOT NULL"
        " ORDER BY VECTOR_DISTANCE(vektor, :v, COSINE) FETCH FIRST :adet ROWS ONLY",
        v=array.array("f", vektor), adet=adet,
    )  # fmt: skip


def maddeleriyle(b: oracledb.Connection, bulunan: list[dict[str, str]]) -> list[dict[str, str]]:
    """Bulunan fıkraların maddesini bütün fıkralarıyla verir: kural ile istisnası ayrı fıkralarda olabiliyor.

    4. maddedeki tanımlar birbirinden bağımsız olduğu için tek tek kalır.
    """
    sira = {m: i for i, m in reversed(list(enumerate(s["madde"].split("/")[0] for s in bulunan)))}
    tam = {s["madde"].split("/")[0] for s in bulunan if "-" not in s["madde"]}
    tek = {s["madde"] for s in bulunan}
    hepsi = satirlar(b, "SELECT madde, baslik, metin FROM mevzuat ORDER BY madde")
    secilen = [
        s for s in hepsi if s["madde"] in tek or ("-" not in s["madde"] and s["madde"].split("/")[0] in tam)
    ]
    return sorted(secilen, key=lambda s: sira[s["madde"].split("/")[0]])
