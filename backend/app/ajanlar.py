"""Üç ajan: yerleştirme, haklar, mesaj.

Ajanlar öneri ve açıklama yazar. Tutarı, koltuğu ve maddeyi PL/SQL belirler; ajanın her cevabını
buradaki denetim kontrol eder, geçemeyen cevap çalışana gösterilmez.
"""

import json
import re
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any, Protocol

from app.gemini import AsistanHatasi
from app.mevzuat import ayir, var_mi
from app.plan import TURKIYE, daha_uygun, oneri_mi, varis_gunu

Satir = dict[str, Any]
SURE_SINIRI = 120  # saniye, bir ajanın toplam süresi; dakikalık sınırda bekleme dahil
EN_FAZLA_OZEL = 8  # bir planda ajanın tek tek baktığı özel ihtiyaçlı yolcu

NEDENLER = {
    "teknik": "teknik arıza",
    "operasyonel": "operasyonel neden",
    "hava": "kötü hava",
    "grev": "grev",
    "guvenlik": "güvenlik riski",
}


class Model(Protocol):
    def adimlar(
        self, girdi: list[Satir], araclar: list[Satir] | None = None, sema: Satir | None = None
    ) -> list[Satir]: ...

    def gom(self, metinler: list[str]) -> list[list[float]]: ...


# ---- Yolcuları gruplama: aynı durumda olanlar için tek açıklama ve tek mesaj yazılır ----


def hak_grubu(y: Satir) -> str:
    """Aynı kurala göre aynı hakkı alan yolcular."""
    return "|".join(
        str(x)
        for x in (
            y["tazminat_madde"],
            y["tazminat_avro"],
            y["iade"],
            y["incelenmeli"],
            y["durum"] is not None,
        )
    )


def mesaj_grubu(y: Satir) -> str:
    yer = {None: "ayni_ucus", "koltuk_yok": "yer_yok"}.get(y["durum"], "yeni_ucus")
    if y["kacan_aktarma"]:
        yer = "aktarma_yok" if yer == "yer_yok" else "yeni_aktarma"
    if y["incelenmeli"]:
        tazminat = "inceleniyor"
    else:
        tazminat = "var" if y["tazminat_avro"] else "yok"
    ek = [ad for ad in ("iade", "konaklama", "ikram") if y[ad]]
    return "|".join([yer, tazminat, *ek])


def grupla(yolcular: list[Satir], anahtar: Callable[[Satir], str]) -> dict[str, list[Satir]]:
    gruplar: dict[str, list[Satir]] = {}
    for y in yolcular:
        gruplar.setdefault(anahtar(y), []).append(y)
    return gruplar


def saat(zaman: datetime | None) -> str:
    return zaman.astimezone(TURKIYE).strftime("%d.%m.%Y %H:%M") if zaman else ""


def sure(dakika: float) -> str:
    """Model dakikayı saate çevirirken yanılıyor; hazır verilir."""
    s, dk = divmod(round(dakika), 60)
    return " ".join(p for p in (f"{s} saat" if s else "", f"{dk} dakika" if dk or not s else "") if p)


def grup_no(g: Any) -> str:
    """Model bazen "1" yerine "grup 1" yazıyor."""
    m = re.search(r"\d+", str(g))
    return m[0] if m else ""


# ---- Araç döngüsü ----


def arac(ad: str, aciklama: str, ozellikler: Satir) -> Satir:
    sema = {"type": "object", "properties": ozellikler, "required": list(ozellikler)}
    return {"type": "function", "name": ad, "description": aciklama, "parameters": sema}


def _metin(s: str) -> Satir:
    return {"type": "user_input", "content": [{"type": "text", "text": s}]}


HARF = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")


def cevap_listesi(degerler: Satir, bitir: Satir) -> list[Satir] | None:
    """Cevap aracının tek listesi. Model alan adını bazen bozuyor: "gruplar" yerine "grups", "gerekçe" gibi."""
    ((ad, ozellik),) = bitir["parameters"]["properties"].items()
    listeler = [v for v in degerler.values() if isinstance(v, list)]
    liste = degerler.get(ad, listeler[0] if len(listeler) == 1 else None)
    if not isinstance(liste, list) or not all(isinstance(g, dict) for g in liste):
        return None
    duzgun = [{str(k).translate(HARF): v for k, v in g.items()} for g in liste]
    return duzgun if duzgun and all(set(ozellik["items"]["required"]) <= set(g) for g in duzgun) else None


def calistir(
    model: Model,
    istek: str,
    araclar: list[Satir],
    isle: Callable[[str, Satir], Any],
    bitir: Satir,
    tur: int = 6,
) -> list[Satir]:
    """Model araç çağırdıkça sonucu geri verir; `bitir` aracını düzgün çağırınca cevap listesini döner."""
    girdi = [_metin(istek)]
    son_an = time.monotonic() + SURE_SINIRI
    for _ in range(tur):
        if time.monotonic() > son_an:
            break
        adimlar = model.adimlar(girdi, [*araclar, bitir])
        girdi += adimlar  # model kendi adımlarını olduğu gibi geri görmeli
        cagrilar = [a for a in adimlar if a.get("type") == "function_call"]
        if not cagrilar:
            girdi.append(_metin(f"Cevabını {bitir['name']} aracını çağırarak ver."))
        for c in cagrilar:
            degerler = c.get("arguments") or {}
            if c["name"] == bitir["name"]:
                if (cevap := cevap_listesi(degerler, bitir)) is not None:
                    return cevap
                sonuc = {
                    "hata": "Alan adları yanlış ya da eksik. Aracı tanımındaki alan adlarıyla yeniden çağır."
                }
            else:
                try:
                    sonuc = isle(c["name"], degerler)
                except (KeyError, TypeError, ValueError) as h:
                    sonuc = {"hata": f"Araç yanlış çağrıldı: {h}"}
            metin = json.dumps(sonuc, ensure_ascii=False, default=str)
            girdi.append(
                {"type": "function_result", "name": c["name"], "call_id": c["id"],
                 "result": [{"type": "text", "text": metin}]}
            )  # fmt: skip
    raise AsistanHatasi("Asistan süresinde cevap veremedi.")


def _duzeltme(hatalar: dict[str, str]) -> str:
    if not hatalar:
        return ""
    return "\n\nÖnceki cevabın şu nedenlerle kabul edilmedi, düzelt:\n" + "\n".join(
        f"- {no}: {h}" for no, h in hatalar.items()
    )


# ---- Haklar ajanı ----

HAK_ISTEGI = """Bir havayolunun yolcu hakları uzmanısın. Bir uçuş aksadı ve sistem yolcu gruplarının haklarını \
hesapladı. Her grup için, bu sonucun SHY-YOLCU yönetmeliğinde hangi fıkralara dayandığını bul ve gerekçesini yaz.

- Önce mevzuat_ara aracıyla ara. Gelen maddelerin bütün fıkralarını oku. Yalnızca aramada gördüğün fıkraları \
göster, ezberden madde yazma.
- Önce kuralı koyan fıkrayı yaz (tazminatın neden doğduğu ya da neden doğmadığı), sonra tutarı belirleyeni.
- Gerekçe: çalışanın okuyacağı 1-2 kısa Türkçe cümle. Sistemin verdiği tutardan başka tutar yazma.
- Sonuç bulduğun fıkralarla çelişiyorsa uygun=false yaz ve gerekçede nedenini söyle.
- Uçuşun gecikmesi ile yolcunun gecikmesi farklıdır: kısa bir gecikme aktarmayı kaçırtıp yolcuyu saatlerce geç \
vardırabilir. Son varış yerine ne kadar geç varıldığı grupta yazar; varış süresine bakan kurallarda onu kullan.

Uçuş: {ucus}
Gruplar:
{gruplar}"""


def aralik(dakikalar: list[int]) -> str:
    en_az, en_cok = min(dakikalar), max(dakikalar)
    return sure(en_az) if en_az == en_cok else f"en az {sure(en_az)}, en çok {sure(en_cok)}"


def hak_istegi(aksama: Satir, gruplar: dict[str, list[Satir]]) -> str:
    satirlar = []
    for no, g in gruplar.items():
        y = g[0]
        gec = [x["gec_varis_dk"] for x in g if x["gec_varis_dk"] is not None]
        km = [round(x["mesafe_km"]) for x in g]
        hatlar = {"iç hat" if x["ic_hat"] else "dış hat" for x in g}
        if y["tazminat_avro"] is None:
            tutar = "belirsiz (yeni uçuş bulunamadı)"
        else:
            tutar = f"{y['tazminat_avro']} avro" if y["tazminat_avro"] else "yok"
        satirlar.append(
            f"- grup {no}: {len(g)} yolcu, {'/'.join(sorted(hatlar))}, mesafe {min(km) if min(km) == max(km) else f'{min(km)}-{max(km)}'} km. "
            + ("Yeni uçuş arandı. " if y["durum"] else "Kendi uçuşunda kaldı. ")
            + (f"Son varış yerine {aralik(gec)} geç varıyor. " if gec else "Yer bulunamadı. ")
            + ("Aktarmasını kaçırıyor. " if y["incelenmeli"] and aksama["tur"] == "gecikme" else "")
            + f"Sistemin sonucu: tazminat {tutar}, bilet iadesi hakkı {'var' if y['iade'] else 'yok'}."
        )
    return HAK_ISTEGI.format(ucus=aksama_metni(aksama), gruplar="\n".join(satirlar))


def aksama_metni(a: Satir) -> str:
    if a["tur"] == "iptal":
        gun = (a["kalkis"] - a["bildirim_zamani"]).total_seconds() / 86400
        once = f"kalkıştan {int(gun)} gün önce" if gun >= 1 else "kalkış günü"
        ne = f"iptal edildi, yolculara {once} haber verildi"
    else:
        ne = f"{sure(a['gecikme_dk'])} gecikiyor"
    return f"{a['nereden']}-{a['nereye']} uçuşu {ne}. Neden: {NEDENLER[a['neden']]}."


ARA = arac(
    "mevzuat_ara",
    "Yönetmelikte anlamca en yakın maddeleri getirir. Birden çok kez, farklı sorularla çağrılabilir.",
    {"soru": {"type": "string", "description": "Aranan kural, tam bir Türkçe cümleyle"}},
)


def haklar_ajani(
    model: Model,
    aksama: Satir,
    gruplar: dict[str, list[Satir]],
    ara: Callable[[str], list[dict[str, str]]],
    hatalar: dict[str, str],
) -> dict[str, Satir]:
    nolar = {str(i): anahtar for i, anahtar in enumerate(gruplar, 1)}
    gorulen: dict[str, str] = {}

    def isle(ad: str, d: Satir) -> Any:
        if ad != "mevzuat_ara":
            raise ValueError(ad)
        sonuc = ara(str(d["soru"]))
        gorulen.update({s["madde"]: s["metin"] for s in sonuc})
        return sonuc

    bitir = arac("cevap_ver", "Bütün grupların cevabını bir kerede verir.", {
        "gruplar": {"type": "array", "items": {
            "type": "object",
            "required": ["grup", "maddeler", "gerekce", "uygun"],
            "properties": {
                "grup": {"type": "string", "enum": list(nolar)},
                "maddeler": {"type": "array", "items": {"type": "string"},
                             "description": "Dayanılan fıkralar, aramadaki yazımıyla; bent varsa sonuna eklenir. Örnek: 5/2, 11/2-a"},
                "gerekce": {"type": "string"},
                "uygun": {"type": "boolean"},
            },
        }},
    })  # fmt: skip
    ters = {anahtar: no for no, anahtar in nolar.items()}
    istek = hak_istegi(aksama, {no: gruplar[a] for no, a in nolar.items()})
    istek += _duzeltme({f"grup {ters[a]}": h for a, h in hatalar.items() if a in ters})
    cevap = calistir(model, istek, [ARA], isle, bitir)
    return {
        nolar[grup_no(g.get("grup"))]: {
            "maddeler": (
                maddeler := list(dict.fromkeys(p for m in g.get("maddeler") or [] for p in ayir(str(m))))
            ),
            "uydurma": [m for m in maddeler if not var_mi(m, gorulen)],
            "gerekce": str(g.get("gerekce") or "").strip(),
            "uygun": bool(g.get("uygun")),
        }
        for g in cevap
        if grup_no(g.get("grup")) in nolar
    }


UC_SAATTEN_AZ = re.compile(
    r"\b(?:3|üç) saat(?:\w*\s+(?:altında|az\b|kısa|bulma|aşma|geçme|dolma|ulaşma)|[^.,;]{0,40}m[ae](?:dı|di|mış|miş|yan|yen))"
)


def hak_denetle(cevap: Satir, y: Satir) -> str | None:
    """Uydurma madde ya da tutar varsa nedenini döner."""
    if not cevap["maddeler"] or not cevap["gerekce"]:
        return "Madde ya da gerekçe boş."
    if cevap["uydurma"]:
        return f"Aramada görmediğin fıkrayı yazdın: {', '.join(cevap['uydurma'])}."
    if len(cevap["gerekce"]) > 500:
        return "Gerekçe çok uzun."
    izinli = {y["tazminat_avro"], y["indirimli_avro"]}
    for t in re.findall(r"(\d+(?:[.,]\d+)?)\s*(?:€|avro|euro)", cevap["gerekce"], re.IGNORECASE):
        if float(t.replace(",", ".")) not in izinli:
            return f"Sistemin vermediği bir tutar yazdın: {t} avro."
    if (
        y["tazminat_avro"]
        and y["tazminat_madde"].startswith("7/3")
        and UC_SAATTEN_AZ.search(cevap["gerekce"])
    ):
        return f"Yolcu son varış yerine {sure(y['gec_varis_dk'])} geç varıyor; 3 saatin altında yazdın."
    return None


def kodla_uyusuyor(cevap: Satir, y: Satir) -> bool:
    """PL/SQL'in kararı dayandırdığı ilk fıkra, ajanın kendi bulduklarının içinde mi?

    Kod bent de veriyorsa (6/2-2) ajanın yazdığı bent aynı olmalı; bent yazmadıysa fıkra yeter.
    """
    # 24 Aralık 2026'dan önceki planlarda tazminatsız gecikmenin maddesi boş kaydedilmişti
    asil = {(y["tazminat_madde"] or "7/3").split(",")[0].strip()}
    fikralar = {a.partition("-")[0] for a in asil}
    yazilan = {m for m in cevap["maddeler"] if m.partition("-")[0] in fikralar}
    bentli = {m for m in yazilan if "-" in m}
    if bentli and any("-" in a for a in asil):
        yazilan = bentli & asil
    return bool(cevap["uygun"] and yazilan)


# ---- Yerleştirme ajanı ----

IHTIYAC = {"hareket_kisitli": "hareket kabiliyeti kısıtlı", "yalniz_cocuk": "tek başına seyahat eden çocuk"}

YER_ISTEGI = """Bir havayolunda özel ihtiyacı olan yolcuların yeni uçuşunu inceliyorsun. Sistem herkese en erken \
varan uçuşu önerdi; senin işin bunun yolcuya uygun olup olmadığına bakmak.

- Önce secenekleri_getir aracını listedeki bütün yolcular için bir kez çağır, sonra karar ver.
- gece_aktarmada=true olan uçuşta yolcu geceyi aktarma yerinde geçirir. Öneri böyleyse ve aynı varis_gunu ile varan, \
gece_aktarmada=false bir seçenek varsa onu seç; bu kural erken varıştan önce gelir. Yoksa öneriyi bırak ve gerekçede geceyi aktarmada geçireceğini yaz.
- Bir yolcuda "Kod daha uygun uçuş buldu" yazıyorsa o uçuşu seç ve nedenini gerekçede söyle.
- Tek başına seyahat eden çocuk: aktarmasız uçuş ve planlanan gün varış daha uygundur.
- Hareket kabiliyeti kısıtlı yolcu: aktarma varsa 90 dakikadan kısa olmasın, aktarmasız uçuş daha uygundur.
- Bunların dışında önerilen uçuş uygunsa değiştirme (secenek=0). Az bir iyileşme için yolcuyu saatlerce geç vardırma.
- Kararından sonra yolcu ilk plandan 5 saat ya da daha geç varıyorsa ne kadar geç vardığını gerekçede yaz. \
Gecikmeyi uygun olmanın nedeni gibi yazma: "Aktarmasız uçuyor, ancak 6 saat geç varıyor." gibi.
- Gerekçe: çalışanın okuyacağı tek kısa Türkçe cümle. Kararı neye dayandırdığını yaz: aktarma, bekleme, varış saati \
ya da gece kalma. Yalnızca "uygundur" yazma, alan adı (gece_aktarmada gibi) \
ya da seçenek numarası yazma; çalışan bunları görmüyor.

Yolcular:
{yolcular}"""

SECENEK_ARACI = arac(
    "secenekleri_getir",
    "Her yolcunun binebileceği uçuşları numarasıyla getirir, en erken varan önce.",
    {"yolcular": {"type": "array", "items": {"type": "integer"}}},
)


def gec_varis(y: Satir, varis: datetime | None) -> int:
    return max(0, round((varis - y["planlanan_varis"]).total_seconds() / 60)) if varis else 0


def yerlestirme_ajani(
    model: Model, yolcular: list[Satir], secenekler: Callable[[int], list[Satir]], hatalar: dict[str, str]
) -> dict[str, Satir]:
    nolar = {y["rezervasyon_id"]: y for y in yolcular}
    gorulen: dict[int, list[Satir]] = {}

    def isle(ad: str, d: Satir) -> Any:
        istenen = {int(no) for no in d["yolcular"]}
        if ad != "secenekleri_getir" or not istenen <= set(nolar):
            raise ValueError("listede olmayan yolcu")
        for no in istenen:
            gorulen[no] = secenekler(no)
        return {
            no: [
                {
                    "secenek": i,
                    "ucuslar": s["ucuslar"],
                    "kalkis": saat(s["kalkis"]),
                    "varis": saat(s["varis"]),
                    "aktarma_dk": s["aktarma_dk"],
                    "gece_aktarmada": s["gece_aktarma"],
                    "varis_gunu": varis_gunu(nolar[no], s["varis"]),
                    "ilk_plandan_gec": sure(gec_varis(nolar[no], s["varis"])),
                    "sistemin_onerisi": oneri_mi(nolar[no], s),
                }
                for i, s in enumerate(gorulen[no], 1)
            ]
            for no in sorted(istenen)
        }

    bitir = arac("cevap_ver", "Bütün yolcuların kararını bir kerede verir.", {
        "yolcular": {"type": "array", "items": {
            "type": "object",
            "required": ["yolcu", "secenek", "gerekce"],
            "properties": {
                "yolcu": {"type": "integer"},
                "secenek": {"type": "integer", "description": "Seçenek numarası; öneri kalsın diyorsan 0"},
                "gerekce": {"type": "string"},
            },
        }},
    })  # fmt: skip
    satirlar = [
        f"- yolcu {y['rezervasyon_id']}: {IHTIYAC[y['ozel_ihtiyac']]}, {y['nereden']}-{y['nereye']}. "
        f"İlk planda varış {saat(y['planlanan_varis'])}. "
        + (
            f"Önce {y['kalan_ucuslar']} ile aktarma yerine gelir, yeni uçuşa orada biner. "
            if y.get("kalan_ucuslar")
            else ""
        )
        + (
            f"Önerilen: {y['yeni_ucuslar']}, {saat(y['yeni_kalkis'])} kalkış, {saat(y['yeni_varis'])} varış, "
            f"{varis_gunu(y, y['yeni_varis'])}, ilk plandan {sure(gec_varis(y, y['yeni_varis']))} geç."
            if y["yeni_ucuslar"]
            else "Uygun uçuş bulunamadı."
        )
        + (
            f" Kod daha uygun uçuş buldu: {k['secilen']['ucuslar']}, "
            f"{saat(datetime.fromisoformat(k['secilen']['varis']))} varış. {k['metin']}"
            if (k := y.get("kod")) and k["secilen"]
            else ""
        )
        for y in yolcular
    ]
    istek = YER_ISTEGI.format(yolcular="\n".join(satirlar)) + _duzeltme(hatalar)
    cevap = calistir(model, istek, [SECENEK_ARACI], isle, bitir)
    sonuc: dict[str, Satir] = {}
    for g in cevap:
        no, secenek = int(g.get("yolcu", 0)), int(g.get("secenek", -1))
        if no not in nolar:
            continue
        liste = gorulen.get(no, [])
        secilen = liste[secenek - 1] if 0 < secenek <= len(liste) else None
        varis = secilen["varis"] if secilen else nolar[no]["yeni_varis"]
        if secilen and oneri_mi(nolar[no], secilen):
            secilen, secenek = None, 0  # önerinin kendisini seçmiş
        son_hali = secilen or next((x for x in liste if oneri_mi(nolar[no], x)), None)
        sonuc[str(no)] = {
            "icin": [
                nolar[no]["yeni_ucuslar"],
                nolar[no]["yeni_kalkis"] and nolar[no]["yeni_kalkis"].isoformat(),
            ],
            "bakti": no in gorulen,
            "daha_uygun": son_hali and daha_uygun(nolar[no], liste, son_hali),
            "gece_aktarma": son_hali is not None and son_hali["gece_aktarma"],
            "aktarmali": son_hali is not None and son_hali["aktarma_dk"] is not None,
            "gec_dk": gec_varis(nolar[no], varis),
            "gec_gun": varis is not None and varis_gunu(nolar[no], varis) != "planlanan gün",
            "gecerli": secenek == 0 or secilen is not None,
            "gerekce": str(g.get("gerekce") or "").strip(),
            "secilen": secilen
            and {
                **{k: secilen[k] for k in ("u1", "u2", "ucuslar")},
                **{k: secilen[k].isoformat() for k in ("kalkis", "varis")},
            },
        }
    return sonuc


def yer_denetle(cevap: Satir) -> str | None:
    if not cevap["bakti"]:
        return "Yolcunun seçeneklerine bakmadan karar verdin; önce secenekleri_getir aracını çağır."
    if not cevap["gecerli"]:
        return "Listede olmayan bir seçenek yazdın."
    if not cevap["gerekce"] or len(cevap["gerekce"]) > 300:
        return "Gerekçe boş ya da çok uzun."
    if "_" in cevap["gerekce"] or re.search(r"\d+(\.| numaralı) seçene", cevap["gerekce"]):
        return "Gerekçeye alan adı ya da seçenek numarası yazdın; çalışanın anlayacağı sözle yaz."
    if cevap.get("aktarmali") and re.search(
        r"\baktarmasız(?!.*(?:yok|bulun|değil|olma))", cevap["gerekce"], re.IGNORECASE
    ):
        return "Yolculuk aktarmalı, aktarmasız yazdın."
    if cevap["gec_gun"] and re.search(r"aynı gün(?!.*\byok)", cevap["gerekce"], re.IGNORECASE):
        return "Yolcu planlanan günden sonra varıyor, aynı gün yazdın."
    if uygun := cevap.get("daha_uygun"):
        return f"Aynı gün varan daha uygun bir uçuş var, {uygun[0]}. seçeneği atladın. {uygun[1]}"
    if cevap["gece_aktarma"] and "gece" not in cevap["gerekce"].lower():
        return "Yolcu geceyi aktarma yerinde geçiriyor, bunu yazmadın."
    if (gec := cevap.get("gec_dk", 0)) >= 300 and not re.search(
        r"\b(geç|gecik\w*|ertesi|sonra\w*)\b", cevap["gerekce"], re.IGNORECASE
    ):
        return f"Yolcu ilk plandan {sure(gec)} geç varıyor, bunu yazmadın."
    return None


# ---- Mesaj ajanı ----

MESAJ_ISTEGI = """Bir havayolu adına, uçuşu aksayan yolculara gidecek kısa mesajlar yaz. Her grup için bir mesaj.

- Kibar ve sade ol; en çok 5 cümle. Ne olduğunu söyle, özür dile, yolcunun ne yapacağını anlat.
- Selamlama yazma, "Sayın ..." satırını sistem ekliyor.
- Türkçe harfleri (ı, ş, ğ, ç, ö, ü) eksiksiz yaz: "ucusunuz icin" değil "uçuşunuz için".
- Hiç rakam yazma. Değişen bilgiler için yalnızca o grupta verilen boşlukları kullan, hepsini kullan ve olduğu \
gibi bırak: {{uçuş_no}} gibi. {{yeni_uçuş}} uçuş numarasıdır, güzergâh değildir. {{yeni_kalkış}} ve {{yeni_varış}} \
gün ve saattir. {{ikram}} "içecek, yemek" gibi bir listedir.
- Grupta yazmayan bir hak ya da söz ekleme. Tazminat inceleniyorsa tutar ya da söz verme. Tazminat yoksa \
tazminattan hiç söz etme. Tazminat hakkı varsa tutarıyla yaz, ödendi deme.
- Bilet iadesi ile tazminat ayrı haklardır, yolcu ikisini de alabilir: ayrı cümlelerde yaz, aralarına "veya" koyma.

Uçuş: {ucus}
Gruplar:
{gruplar}"""

YER_METNI = {
    "yeni_ucus": "yolcu yeni uçuşa alındı",
    "yer_yok": "yeni uçuş henüz bulunamadı, çalışan yolcuyla ilgilenecek",
    "yeni_aktarma": "yolcu geciken uçuşa yine biniyor (bunu mesajın başına sistem yazıyor, sen yazma); bu uçuş geç "
    "vardığı için aktarma uçuşu değişti, yenisi {yeni_uçuş}",
    "aktarma_yok": "yolcu aktarma uçuşunu kaçırıyor, yeni aktarma uçuşu henüz bulunamadı, çalışan yolcuyla ilgilenecek",
    "ayni_ucus": "yolcu kendi uçuşunda kalıyor, uçuş geç kalkacak",
}


# IGNORECASE kullanılmaz: Python onunla ı ile i'yi aynı sayıyor
HARFSIZ = re.compile(
    r"\b(?:sayin|ucus|ucag|icin|ozur|degil|kalkis|varis|ucret|ulasim|yasan|aksakli[kg]|dolayi|saglan|sinirl|donus|lutfen)\w*"
)


TAZMINAT_METNI = {
    "var": "tazminat hakkı var, tutarı {tazminat}, yolcunun başvurması gerekmez",
    "yok": "tazminat yok",
    "inceleniyor": "tazminat hakkını biz inceliyoruz, yolcunun başvurması gerekmez",
}


def bosluklar(grup: str) -> set[str]:
    yer, tazminat, *ek = grup.split("|")
    b = {"uçuş_no"}
    if yer in ("yeni_ucus", "yeni_aktarma"):
        b |= {"yeni_uçuş", "yeni_kalkış", "yeni_varış"}
    if yer == "ayni_ucus":
        b |= {"yeni_kalkış"}
    if tazminat == "var":
        b |= {"tazminat"}
    if "ikram" in ek:
        b |= {"ikram"}
    return b


def mesaj_ajani(model: Model, aksama: Satir, gruplar: list[str], hatalar: dict[str, str]) -> dict[str, Satir]:
    nolar = {str(i): g for i, g in enumerate(gruplar, 1)}
    satirlar = []
    for no, g in nolar.items():
        yer, tazminat, *ek = g.split("|")
        haklar = [TAZMINAT_METNI[tazminat]]
        haklar += ["isterse bilet ücretini geri alabilir"] if "iade" in ek else []
        haklar += ["otel ve ulaşım sağlanıyor"] if "konaklama" in ek else []
        haklar += ["beklerken ikram veriliyor"] if "ikram" in ek else []
        bos = " ".join(f"{{{b}}}" for b in sorted(bosluklar(g)))
        satirlar.append(f"- grup {no}: {YER_METNI[yer]}; {', '.join(haklar)}. Boşluklar: {bos}")
    sema = {
        "type": "object",
        "required": ["mesajlar"],
        "properties": {"mesajlar": {"type": "array", "items": {
            "type": "object",
            "required": ["grup", "metin"],
            "properties": {"grup": {"type": "string", "enum": list(nolar)}, "metin": {"type": "string"}},
        }}},
    }  # fmt: skip
    ne = "iptal edildi" if aksama["tur"] == "iptal" else "gecikiyor"
    istek = MESAJ_ISTEGI.format(
        ucus=f"{{uçuş_no}} {ne}. Neden: {NEDENLER[aksama['neden']]}.", gruplar="\n".join(satirlar)
    )
    ters = {g: no for no, g in nolar.items()}
    istek += _duzeltme({f"grup {ters[g]}": h for g, h in hatalar.items() if g in ters})
    adimlar = model.adimlar([_metin(istek)], sema=sema)
    metin = "".join(
        p.get("text", "") for a in adimlar if a.get("type") == "model_output" for p in a.get("content") or []
    )
    try:
        cevap = json.loads(metin)["mesajlar"]
        return {
            nolar[no]: {"metin": m["metin"].strip()} for m in cevap if (no := grup_no(m["grup"])) in nolar
        }
    except (ValueError, KeyError, TypeError, AttributeError):
        raise AsistanHatasi("Asistanın mesajları okunamadı.") from None


def mesaj_denetle(metin: str, grup: str) -> str | None:
    beklenen = bosluklar(grup)
    bulunan = set(re.findall(r"\{(\w+)\}", metin))
    # Aktarması değişene ilk uçuşunun numarasını kod yazıyor (mesaj_doldur)
    kodun_yazdigi = {"uçuş_no"} if grup.startswith("yeni_aktarma|") else set()
    if eksik := beklenen - bulunan - kodun_yazdigi:
        return f"Eksik boşluk, cümle içinde aynen yaz: {' '.join(f'{{{e}}}' for e in sorted(eksik))}."
    if fazla := bulunan - beklenen:
        return f"Bu grupta olmayan boşluk: {', '.join(sorted(fazla))}."
    kalan = re.sub(r"\{\w+\}", "", metin)
    if re.search(r"[\d{}]", kalan):
        return "Metinde rakam ya da bozuk boşluk var."
    kucuk = kalan.replace("İ", "i").replace("I", "ı").lower()  # Python'un lower'ı Türkçe harfleri bozuyor
    yer, tazminat, *ek = grup.split("|")
    if yer in ("yeni_aktarma", "aktarma_yok") and not re.search(r"\baktarma(?!dı|lıs)", kucuk):
        return "Değişenin aktarma uçuşu olduğunu yazmadın; yolcu ilk uçuşuna yine binecek."
    if tazminat == "yok" and "tazminat" in kucuk:
        return "Tazminat hakkı olmayan gruba tazminattan söz ettin."
    if tazminat == "var" and "tazminat" not in kucuk:
        return "Tutarın tazminat olduğunu yazmadın."
    for cumle in re.split(r"[.!?]", kucuk):
        if (
            "tazminat" in cumle
            and re.search(r"\b(iade|bilet ücret)", cumle)
            and re.search(r"\b(veya|ya da)\b", cumle)
        ):
            return "İade ile tazminatı birbirinin yerine sundun; yolcu ikisini de alabilir."
        if "tazminat" in cumle and re.search(r"\bhesabınız", cumle):
            return "Ödemenin nasıl yapılacağı belli değil, hesaba yatacağını yazma."
        if "tazminat" in cumle and re.search(r"başvur|başlat", cumle) and "gerek" not in cumle:
            return "Yolcuyu tazminat için başvuruya yönlendirdin; bunu havayolu kendisi yapıyor."
    if "iade" not in ek and re.search(r"\biade", kucuk):
        return "İade hakkı olmayan gruba iadeden söz ettin."
    if "konaklama" not in ek and re.search(r"\b(otel|konakla)", kucuk):
        return "Konaklama hakkı olmayan gruba otelden söz ettin."
    if m := HARFSIZ.search(kucuk):
        return f"Türkçe harfler eksik: {m[0]}."
    if re.match(r"\W*(sayın|merhaba)", kucuk):
        return "Selamlama yazma, sistem ekliyor."
    if len(metin) > 900:
        return "Mesaj çok uzun."
    return None


HAZIR_YER = {
    "yeni_ucus": "{uçuş_no} uçuşunuz iptal edildi. Yeni uçuşunuz {yeni_uçuş}: {yeni_kalkış} kalkış, {yeni_varış} varış.",
    "yer_yok": "{uçuş_no} uçuşunuz iptal edildi. Yeni uçuş henüz bulunamadı, çalışanımız sizi arayacak.",
    "yeni_aktarma": "Uçuşunuz geciktiği için aktarma uçuşunuz değişti. "
    "Yeni aktarma uçuşunuz {yeni_uçuş}: {yeni_kalkış} kalkış, {yeni_varış} varış.",
    "aktarma_yok": "{uçuş_no} uçuşunuz geciktiği için aktarma uçuşunuzu kaçırıyorsunuz. "
    "Yenisi henüz bulunamadı, çalışanımız sizi arayacak.",
    "ayni_ucus": "{uçuş_no} uçuşunuz gecikiyor. Yeni kalkış zamanı: {yeni_kalkış}.",
}
HAZIR_TAZMINAT = {
    "var": "{tazminat} tazminat hakkınız var, başvurmanız gerekmez.",
    "yok": "",
    "inceleniyor": "Tazminat hakkınızı inceliyoruz, başvurmanız gerekmez.",
}
HAZIR_EK = {
    "iade": "İsterseniz bilet ücretinizi geri alabilirsiniz.",
    "konaklama": "Oteliniz ve otele ulaşımınız karşılanıyor.",
    "ikram": "Beklerken ikramınız: {ikram}.",
}


def hazir_mesaj(grup: str) -> str:
    """Asistan yazamadığında giden metin. Asistanınkiyle aynı denetimden geçer."""
    yer, tazminat, *ek = grup.split("|")
    cumleler = [HAZIR_YER[yer], "Yaşanan aksaklık için özür dileriz.", HAZIR_TAZMINAT[tazminat]]
    return " ".join(c for c in (*cumleler, *(HAZIR_EK[e] for e in ek)) if c)


def mesaj_doldur(metin: str, aksama: Satir, y: Satir) -> str:
    kalkis = y["yeni_kalkis"] or aksama["tahmini_kalkis"]
    degerler = {
        "uçuş_no": aksama["ucus_no"],
        "yeni_uçuş": y["yeni_ucuslar"] or "",
        "yeni_kalkış": saat(kalkis),
        "yeni_varış": saat(y["yeni_varis"]),
        "tazminat": f"{y['tazminat_avro']:g} avro" if y["tazminat_avro"] else "",
        "ikram": y["ikram"] or "",
    }
    bas = f"Sayın {y['ad']},\n"
    if (
        y["kacan_aktarma"] and y["yeni_ucuslar"]
    ):  # yanlış anlaşılırsa yolcu uçağını kaçırır, bu yüzden kod yazar
        bas += (
            f"{aksama['ucus_no']} uçuşunuza yine bineceksiniz, yeni kalkışı {saat(aksama['tahmini_kalkis'])}. "
            "Değişen, aktarmadan sonraki uçuşunuz.\n"
        )
    return bas + re.sub(r"\{(\w+)\}", lambda m: degerler.get(m[1], m[0]), metin)
