"""Gerçek Gemini ile ölçüm: bash scripts/olc.sh. Yaklaşık 100 istek atar; ücretsiz sınır günde 500.

Ayrı kullanıcıda (ucus_olcum) çalışır, uygulamadaki veriyi değiştirmez.
"""

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import oracledb
from app import ajanlar, mevzuat
from app.akis import Akis, ozel_yolcular
from app.gemini import Gemini
from app.kur import deneme_kullanicisi, kur, sifirla
from app.plan import plan_oku, secenekleri_oku
from app.veri import doldur
from app.veritabani import ayarlar, havuz_ac, islem, satirlar

KLASOR = Path(__file__).parent
# (nereden, nereye, tür, gecikme dakikası, neden, kaç gün önce haber verildi, Türkiye saatiyle kalkış; yoksa ilk uçuş)
SENARYOLAR = [
    ("ESB", "IST", "iptal", None, "teknik", 0, "14:50"),
    ("GZT", "IST", "iptal", None, "teknik", 0, "17:00"),
    ("ADB", "IST", "gecikme", 240, "teknik", 0),
    ("ESB", "IST", "gecikme", 90, "operasyonel", 0),
    ("AYT", "IST", "gecikme", 320, "hava", 0),
    ("TZX", "IST", "gecikme", 200, "operasyonel", 0),
    ("IST", "LHR", "iptal", None, "teknik", 0),
    ("IST", "FRA", "iptal", None, "hava", 0),
    ("IST", "ADB", "iptal", None, "operasyonel", 20),
    ("IST", "ESB", "iptal", None, "teknik", 10),
    ("AYT", "IST", "iptal", None, "teknik", 0, "15:45"),
]


class Saklayan:
    """Alınan vektörleri dosyada tutar; ölçüm yinelenince aynı metin yeniden sorulmaz."""

    dosya = KLASOR / ".vektorler.json"

    def __init__(self) -> None:
        self.eski = json.loads(self.dosya.read_text()) if self.dosya.exists() else {}

    def gom(self, metinler: list[str]) -> list[list[float]]:
        if eksik := [m for m in metinler if m not in self.eski]:
            self.eski.update(zip(eksik, Gemini(lambda i: None).gom(eksik), strict=True))
            self.dosya.write_text(json.dumps(self.eski))
        return [self.eski[m] for m in metinler]


def arama_olc(havuz: oracledb.ConnectionPool, dosya: str) -> dict:
    sorular = []
    for s in (KLASOR / dosya).read_text(encoding="utf-8").splitlines():
        if s and not s.startswith("#"):
            soru, dogru = s.split(" | ")
            sorular.append((soru, set(dogru.split(", "))))
    model = Saklayan()
    with islem(havuz) as b:
        mevzuat.vektorle(b, model)
    ilk, bes, madde, kacan = 0, 0, 0, []
    vektorler = model.gom([f"task: search result | query: {s}" for s, _ in sorular])

    class Hazir:
        def __init__(self, v):
            self.v = v

        def gom(self, metinler):
            return [self.v]

    for (soru, dogru), v in zip(sorular, vektorler, strict=True):
        with islem(havuz) as b:
            sonuc = mevzuat.ara(b, Hazir(v), soru)
            madde += bool(dogru & {s["madde"] for s in mevzuat.maddeleriyle(b, sonuc)})
        bulunan = [s["madde"] for s in sonuc]
        ilk += bulunan[0] in dogru
        if dogru & set(bulunan):
            bes += 1
        else:
            kacan.append({"soru": soru, "dogru": sorted(dogru), "bulunan": bulunan})
    return {"soru": len(sorular), "ilk_sirada": ilk, "ilk_beste": bes, "maddesi_gelen": madde, "kacan": kacan}


def senaryo_olc(havuz: oracledb.ConnectionPool, akis: Akis, s: tuple, okunacak: list[str]) -> dict:
    nereden, nereye, tur, gecikme, neden, gun, *kalkis = s
    with islem(havuz) as b, b.cursor() as c:
        u = satirlar(
            b,
            "SELECT ucus_id, kalkis FROM ucus WHERE nereden = :a AND nereye = :b AND durum = 'planli'"
            " AND gecikme_dk = 0 AND (:s IS NULL OR TO_CHAR(kalkis + 3/24, 'HH24:MI') = :s)"
            " ORDER BY kalkis FETCH FIRST 1 ROW ONLY",
            a=nereden, b=nereye, s=kalkis[0] if kalkis else None,
        )[0]  # fmt: skip
        bildirim = u["kalkis"].replace(tzinfo=None) - timedelta(days=gun)
        no = int(
            c.callfunc(
                "aksama_pkg.planla",
                oracledb.NUMBER,
                [u["ucus_id"], tur, gecikme, neden, bildirim],
            )
        )
    akis.baslat(no)
    akis.calisan[no].result()
    durum = akis.ciktilar(no)
    with islem(havuz) as b:
        p = plan_oku(b, no)
    if any("bugünkü" in (k.get("not") or "") for k in durum.values() if isinstance(k, dict)):
        sys.exit("Gemini'nin günlük sınırı doldu; ölçüm yarım kaldı, eski sonuç dosyaları değişmedi.")
    haklar = ajanlar.grupla(p["yolcular"], ajanlar.hak_grubu)
    mesajlar = ajanlar.grupla(p["yolcular"], ajanlar.mesaj_grubu)
    ozel = akis._sorulacak_ozel(durum, p)

    okunacak.append(f"## {ajanlar.aksama_metni(p)} (plan {no})")
    for d in akis.graf.get_state_history(akis._ayar(no)):
        if d.next and d.next != ("onay",) and d.values.get("hatalar") and "denetle" not in d.next:
            okunacak.append(f"- Geri çevrilen: {d.values['hatalar']}")
    for ad in ("yerlestirme", "haklar", "mesaj"):
        if n := durum[ad].get("not"):
            okunacak.append(f"- **{ad} ajanı:** {n}")
    for g, uyeler in haklar.items():
        c = durum["haklar"]["cevaplar"].get(g)
        y = uyeler[0]
        okunacak.append(
            f"- **Hak**, {len(uyeler)} yolcu, {y['tazminat_avro']} €, kod: {y['tazminat_madde'] or y['hizmet_madde']}"
            f" → {c and (c['maddeler'], c['uygun'], c['gerekce'])}"
        )
    for y in ozel:
        c = durum["yerlestirme"]["cevaplar"].get(str(y["rezervasyon_id"]))
        okunacak.append(
            f"- **{y['ozel_ihtiyac']}** {y['nereden']}-{y['nereye']}, öneri {y['yeni_ucuslar']} "
            f"{ajanlar.saat(y['yeni_kalkis'])} → {ajanlar.saat(y['yeni_varis'])}: {c}"
        )
    for g, uyeler in mesajlar.items():
        c = durum["mesaj"]["cevaplar"].get(g)
        okunacak.append(f"- **Mesaj** `{g}`:\n\n  > {c and ajanlar.mesaj_doldur(c['metin'], p, uyeler[0])}\n")
    # Öneri geceyi aktarmada geçirtiyorsa ve aynı gün varan gecesiz bir seçenek varsa kod ve ajan onu buluyor mu?
    # Kodun kendi işlevi kullanılmaz, burada ayrıca hesaplanır.
    gerekir = kod_buldu = degisti = 0
    hepsi = ozel_yolcular(p)
    for y in hepsi:
        with islem(havuz) as b:
            secenek = secenekleri_oku(b, no, y["rezervasyon_id"])
        oneri = next(
            (x for x in secenek if x["varis"] == y["yeni_varis"] and x["kalkis"] == y["yeni_kalkis"]), None
        )
        if not oneri or not oneri["gece_aktarma"]:
            continue
        gun = ajanlar.varis_gunu(y, y["yeni_varis"])
        if any(not x["gece_aktarma"] and ajanlar.varis_gunu(y, x["varis"]) == gun for x in secenek):
            gerekir += 1
            kod_buldu += bool(durum["kod"][str(y["rezervasyon_id"])]["secilen"])
            c = durum["yerlestirme"]["cevaplar"].get(str(y["rezervasyon_id"]))
            degisti += bool(c and c["secilen"])
            okunacak.append(f"- Daha uygunu olabilir: {y['rezervasyon_id']} {oneri['aktarma_dk']} dk, "
                            f"{[(x['ucuslar'], x['aktarma_dk'], ajanlar.saat(x['varis'])) for x in secenek]}")  # fmt: skip
    cevap = durum["haklar"]["cevaplar"]
    return {
        "hak_grubu": len(haklar),
        "hak_cevabi": sum(g in cevap for g in haklar),
        "kodla_uyusan": sum(g in cevap and ajanlar.kodla_uyusuyor(cevap[g], y[0]) for g, y in haklar.items()),
        "mesaj_grubu": len(mesajlar),
        "mesaj_cevabi": sum(g in durum["mesaj"]["cevaplar"] for g in mesajlar),
        "ozel_toplam": len(hepsi),
        "kodun_baktigi": sum(str(y["rezervasyon_id"]) in durum["kod"] for y in hepsi),
        "ozel_yolcu": len(ozel),
        "ozel_cevabi": sum(str(y["rezervasyon_id"]) in durum["yerlestirme"]["cevaplar"] for y in ozel),
        "daha_uygunu_olan": gerekir,
        "kodun_buldugu": kod_buldu,
        "ajanin_buldugu": degisti,
        "geri_cevrilen": durum["geri_cevrilen"],
    }


def main() -> None:
    deneme_kullanicisi("ucus_olcum")
    with oracledb.connect(**ayarlar()) as b:
        sifirla(b)
        kur(b)
        doldur(b, date(2027, 1, 5))
    havuz = havuz_ac()
    arama = {ad: arama_olc(havuz, f"{ad}.txt") for ad in ("sorular", "yeni_sorular")}
    for ad, a in arama.items():
        print(ad, json.dumps(a, ensure_ascii=False), flush=True)
    (KLASOR / "arama.json").write_text(
        json.dumps(arama, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if sys.argv[1:] == ["arama"]:
        return
    akis = Akis(havuz)
    okunacak: list[str] = ["# Ajanların yazdıkları\n"]
    toplam: dict[str, int] = {}
    secilen = [int(i) for i in sys.argv[1:]] or range(
        len(SENARYOLAR)
    )  # örnek: olc.sh 0 4; yalnızca arama: olc.sh arama
    for s in (SENARYOLAR[i] for i in secilen):
        sonuc = senaryo_olc(havuz, akis, s, okunacak)
        print(*s, sonuc, flush=True)
        for k, v in sonuc.items():
            toplam[k] = toplam.get(k, 0) + v
    with islem(havuz) as b:
        istekler = satirlar(
            b,
            "SELECT ajan, COUNT(*) istek, COUNT(hata) hata, ROUND(MEDIAN(sure_ms)) orta_ms, MAX(sure_ms) en_uzun_ms,"
            " SUM(girdi_token) girdi, SUM(cikti_token) cikti FROM model_istegi GROUP BY ajan ORDER BY ajan",
        )
    akis.kapat()
    sonuc = {"ajanlar": toplam, "istekler": istekler}
    (KLASOR / "sonuc.json").write_text(json.dumps(sonuc, ensure_ascii=False, indent=2, default=str) + "\n")
    (KLASOR / "okunacak.md").write_text("\n".join(okunacak) + "\n", encoding="utf-8")
    print(json.dumps(sonuc["ajanlar"]), json.dumps(istekler, default=str), sep="\n")


if __name__ == "__main__":
    main()
