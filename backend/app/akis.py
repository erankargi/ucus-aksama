"""LangGraph akışı: hazırla → üç ajan aynı anda → denetle → çalışanın kararını bekle → uygula.

Akışın nerede kaldığı Oracle'da durur; program kapanıp açılsa da onay bekleyen plan kaybolmaz.
"""

import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, TypedDict

import oracledb
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from langgraph_oracledb.checkpoint.oracle import OracleSaver

from app import ajanlar, bildirim, mevzuat
from app.ajanlar import Model, Satir
from app.gemini import AsistanHatasi, Gemini, Istek
from app.plan import KararHatasi, karari_uygula, ozel_yolcuya_bak, plan_oku, secenekleri_oku
from app.veritabani import islem

AJANLAR = ("yerlestirme", "haklar", "mesaj")
EN_FAZLA_DUZELTME = 1
KARAR_SINIRI = 60  # saniye
YARIM_KARAR = {"kod": 500, "mesaj": "Karar uygulanamadı, hiçbir şey değişmedi. Yeniden dene."}
kayitci = logging.getLogger(__name__)


class Durum(TypedDict, total=False):
    aksama_id: int
    kod: dict[str, Satir]  # kodun özel yolcular için bulduğu
    # Her ajan yalnızca kendi alanına yazar: {"durum": ..., "sure_ms": ..., "cevaplar": {grup: cevap}}
    yerlestirme: Satir
    haklar: Satir
    mesaj: Satir
    hatalar: dict[str, dict[str, str]]
    ilk_hatalar: dict[str, list[str]]  # düzeltme turuna giden cevaplar
    deneme: int
    geri_cevrilen: int  # denetimden geçemeyen cevap sayısı
    karar: Satir
    karar_hatasi: Satir | None


ModelYap = Callable[[int, str], Model]


class Akis:
    def __init__(self, havuz: oracledb.ConnectionPool, model_yap: ModelYap | None = None) -> None:
        self.havuz = havuz
        self.model_yap = model_yap or self._gemini
        self.isciler = ThreadPoolExecutor(2, thread_name_prefix="akis")
        # Kararlar ayrı sırada: ajanlar iki dakika sürse de onay beklemez
        self.kararcilar = ThreadPoolExecutor(4, thread_name_prefix="karar")
        self.kilit = threading.Lock()
        self.vektor_kilidi = threading.Lock()
        self.calisan: dict[int, Future[None]] = {}
        self.kararlar: dict[int, Future[None]] = {}
        self.canli: dict[tuple[int, str], str] = {}  # ajanların şu anki hâli, yalnızca ekranda göstermek için
        kayit = OracleSaver(havuz)
        kayit.setup()
        self.graf = self._kur().compile(checkpointer=kayit)
        self.onaylandi: Callable[[], None] = lambda: None  # kuyruğu boşaltan işçiyi uyandırır

    def _gemini(self, aksama_id: int, ajan: str) -> Model:
        def kaydet(i: Istek) -> None:
            with islem(self.havuz) as b, b.cursor() as c:
                c.execute(
                    "INSERT INTO model_istegi (aksama_id, ajan, model, sure_ms, girdi_token, cikti_token, hata)"
                    " VALUES (:1, :2, :3, :4, :5, :6, :7)",
                    [aksama_id, ajan, *i],
                )

        return Gemini(kaydet)

    def _kur(self) -> Any:
        g: Any = StateGraph(Durum)
        g.add_node("hazirla", self._hazirla)
        g.add_node("yerlestirme", self._yerlestirme)
        g.add_node("haklar", self._haklar)
        g.add_node("mesaj", self._mesaj)
        g.add_node("denetle", self._denetle)
        g.add_node("onay", lambda s: {"karar": interrupt({"aksama_id": s["aksama_id"]})})
        g.add_node("uygula", self._uygula)
        g.add_edge(START, "hazirla")
        for ajan in AJANLAR:
            g.add_edge("hazirla", ajan)
            g.add_edge(ajan, "denetle")
        g.add_conditional_edges("denetle", self._denetimden_sonra, [*AJANLAR, "onay"])
        g.add_edge("onay", "uygula")
        g.add_conditional_edges("uygula", self._karardan_sonra, ["hazirla", "onay", END])
        return g

    # ---- Düğümler ----

    def _hazirla(self, s: Durum) -> Satir:
        """Özel ihtiyaçlı yolcuların hepsine önce kod bakar; Gemini kapalı olsa da çalışır."""
        for ad in AJANLAR:
            self.canli[s["aksama_id"], ad] = "bekliyor"
        kod: dict[str, Satir] = {}
        try:
            with islem(self.havuz) as b:
                for y in ozel_yolcular(plan_oku(b, s["aksama_id"])):
                    no = y["rezervasyon_id"]
                    yollar = secenekleri_oku(b, s["aksama_id"], no) if y["durum"] == "oneri" else []
                    kod[str(no)] = ozel_yolcuya_bak(y, yollar)
        except Exception:  # bu kontrol bozulsa da plan onaylanabilmeli
            kayitci.exception("Özel yolculara bakılamadı")
        return {"deneme": 0, "hatalar": {}, "ilk_hatalar": {}, "karar_hatasi": None, "kod": kod}

    @staticmethod
    def _sorulacak_ozel(s: Durum, plan: Satir) -> list[Satir]:
        """Ajanın tek tek baktığı yolcular: kodun sorun bulduğu öne geçer, fazlasına yalnızca kod bakar."""
        kod = s.get("kod") or {}
        yolcular = [{**y, "kod": kod.get(str(y["rezervasyon_id"]))} for y in ozel_yolcular(plan)]
        yolcular.sort(key=lambda y: not (y["kod"] and y["kod"]["secilen"]))
        return yolcular[: ajanlar.EN_FAZLA_OZEL]

    def _ajan(
        self, s: Durum, ad: str, gereken: list[str], sor: Callable[[Model, list[str]], dict[str, Satir]]
    ) -> Satir:
        """Yalnızca cevabı eksik gruplar için sorar; hepsi varsa modele gitmez."""
        kutu: Any = s.get(ad) or {}
        eski: dict[str, Satir] = kutu.get("cevaplar", {})
        eksik = [g for g in gereken if g not in eski]
        an = (s["aksama_id"], ad)
        if not eksik:
            self.canli[an] = "bitti"
            return {ad: {"durum": "tamam", "sure_ms": kutu.get("sure_ms", 0), "cevaplar": eski}}
        self.canli[an] = "duzeltiyor" if s["deneme"] else "calisiyor"
        basla = time.monotonic()
        sonuc: Satir = {"durum": "tamam", "cevaplar": eski}
        try:
            yeni = sor(self.model_yap(s["aksama_id"], ad), eksik)
            sonuc["cevaplar"] = {**eski, **yeni}
        except AsistanHatasi as h:
            sonuc |= {"durum": "olmadi", "not": str(h)}
        except Exception:  # bir ajanın bozulması planı ve öteki ajanları durdurmaz
            kayitci.exception("%s ajanı bozuldu", ad)
            sonuc |= {"durum": "olmadi", "not": "Asistanda beklenmeyen bir hata oldu."}
        # Düzeltme turunda süre önceki turun üstüne eklenir
        once = kutu.get("sure_ms", 0) if s["deneme"] else 0
        self.canli[an] = "bitti"
        return {ad: {**sonuc, "sure_ms": once + round((time.monotonic() - basla) * 1000)}}

    def _plan(self, s: Durum) -> Satir:
        with islem(self.havuz) as b:
            return plan_oku(b, s["aksama_id"])

    def _yerlestirme(self, s: Durum) -> Satir:
        yolcular = {str(y["rezervasyon_id"]): y for y in self._sorulacak_ozel(s, self._plan(s))}

        def secenekler(no: int) -> list[Satir]:
            with islem(self.havuz) as b:
                return secenekleri_oku(b, s["aksama_id"], no)

        return self._ajan(
            s, "yerlestirme", list(yolcular),
            lambda m, eksik: ajanlar.yerlestirme_ajani(
                m, [yolcular[e] for e in eksik], secenekler, s["hatalar"].get("yerlestirme", {})
            ),
        )  # fmt: skip

    def _haklar(self, s: Durum) -> Satir:
        p = self._plan(s)
        gruplar = hak_gruplari(p)

        def sor(m: Model, eksik: list[str]) -> dict[str, Satir]:
            with self.vektor_kilidi, islem(self.havuz) as b:
                mevzuat.vektorle(b, m)

            def ara(soru: str) -> list[dict[str, str]]:
                with islem(self.havuz) as b:
                    return mevzuat.maddeleriyle(b, mevzuat.ara(b, m, soru))

            return ajanlar.haklar_ajani(
                m, p, {g: gruplar[g] for g in eksik}, ara, s["hatalar"].get("haklar", {})
            )

        return self._ajan(s, "haklar", list(gruplar), sor)

    def _mesaj(self, s: Durum) -> Satir:
        p = self._plan(s)
        gruplar = list(ajanlar.grupla(p["yolcular"], ajanlar.mesaj_grubu))
        return self._ajan(
            s,
            "mesaj",
            gruplar,
            lambda m, eksik: ajanlar.mesaj_ajani(m, p, eksik, s["hatalar"].get("mesaj", {})),
        )

    def _denetle(self, s: Durum) -> Satir:
        """Kabul edilmeyen cevabı atar. Ajan bir kez daha dener; yine olmazsa o grup boş kalır."""
        p = self._plan(s)
        gruplar = hak_gruplari(p)
        gereken: dict[str, list[str]] = {
            "yerlestirme": [str(y["rezervasyon_id"]) for y in self._sorulacak_ozel(s, p)],
            "haklar": list(gruplar),
            "mesaj": list(ajanlar.grupla(p["yolcular"], ajanlar.mesaj_grubu)),
        }
        denetim: dict[str, Callable[[str, Satir], str | None]] = {
            "yerlestirme": lambda g, c: ajanlar.yer_denetle(c),
            "haklar": lambda g, c: ajanlar.hak_denetle(c, gruplar[g][0]) if g in gruplar else None,
            "mesaj": lambda g, c: ajanlar.mesaj_denetle(c["metin"], g),
        }
        cikti: Satir = {"hatalar": {}}
        for ad, denet in denetim.items():
            kutu: Satir = s[ad]  # type: ignore[literal-required]
            hatalar = {g: h for g, c in kutu["cevaplar"].items() if (h := denet(g, c))}
            if kutu["durum"] == "tamam":
                hatalar |= {g: "Bunun için cevap vermedin." for g in gereken[ad] if g not in kutu["cevaplar"]}
            if hatalar:
                kalan = {g: c for g, c in kutu["cevaplar"].items() if g not in hatalar}
                cikti["hatalar"][ad] = hatalar
                cikti[ad] = {**kutu, "cevaplar": kalan}
        if retler := [(s["aksama_id"], ad, h) for ad, hs in cikti["hatalar"].items() for h in hs.values()]:
            with islem(self.havuz) as b, b.cursor() as c:
                c.executemany("INSERT INTO asistan_ret (aksama_id, ajan, neden) VALUES (:1, :2, :3)", retler)
        if not s["deneme"]:
            cikti["ilk_hatalar"] = {ad: list(hs) for ad, hs in cikti["hatalar"].items()}
        cikti["deneme"] = s["deneme"] + 1
        cikti["geri_cevrilen"] = s.get("geri_cevrilen", 0) + sum(map(len, cikti["hatalar"].values()))
        return cikti

    @staticmethod
    def _denetimden_sonra(s: Durum) -> list[str]:
        if s["hatalar"] and s["deneme"] <= EN_FAZLA_DUZELTME:
            return list(s["hatalar"])
        return ["onay"]

    def _uygula(self, s: Durum) -> Satir:
        try:
            with islem(self.havuz) as b:
                karari_uygula(b, s["aksama_id"], s["karar"])
                if s["karar"]["tur"] == "onay":  # onay ile mesajlar aynı işlemde: ya ikisi de olur ya hiçbiri
                    cevaplar = (s.get("mesaj") or {}).get("cevaplar", {})
                    bildirim.kuyruga_yaz(b, plan_oku(b, s["aksama_id"]), cevaplar)
        except KararHatasi as h:
            return {"karar_hatasi": {"kod": h.kod, "mesaj": str(h)}}
        except (
            Exception
        ):  # işlem geri alındı; akış burada kalırsa plan kilitlenir, o yüzden yeniden onaya döner
            kayitci.exception("Karar uygulanamadı: plan %s", s["aksama_id"])
            return {"karar_hatasi": YARIM_KARAR}
        if s["karar"]["tur"] == "onay":
            self.onaylandi()
        return {"karar_hatasi": None}

    @staticmethod
    def _karardan_sonra(s: Durum) -> str:
        if s["karar_hatasi"]:
            return "onay"
        return "hazirla" if s["karar"]["tur"] in ("degistir", "yenile") else END

    # ---- Dışarıdan çağrılanlar ----

    def _ayar(self, aksama_id: int) -> Any:
        return {"configurable": {"thread_id": f"aksama-{aksama_id}"}}

    def _yurut(self, aksama_id: int, girdi: Any) -> None:
        """Akışı onay beklenen yere ya da sona kadar götürür."""
        try:
            for _ in self.graf.stream(girdi, self._ayar(aksama_id), stream_mode="updates"):
                pass
        except Exception:
            kayitci.exception("Akış %s durdu", aksama_id)

    def _karari_yurut(self, aksama_id: int, karar: Satir, sonuc: Future[None]) -> None:
        """Yalnızca kararı uygular. Ajanların yeniden çalışması gerekiyorsa onu öteki sıraya bırakır."""
        hata: Exception | None = KararHatasi("Bu plan artık onay beklemiyor.", 409)
        try:
            ayar = self._ayar(aksama_id)
            for adim in self.graf.stream(
                Command(resume=karar), ayar, stream_mode="updates", interrupt_after=["uygula"]
            ):
                if "uygula" in adim:
                    h = adim["uygula"]["karar_hatasi"]
                    hata = KararHatasi(h["mesaj"], h["kod"]) if h else None
            siradaki = self.graf.get_state(ayar).next
            if siradaki == ("onay",):
                self._yurut(aksama_id, None)  # yeniden onay beklemeye geçer
            elif siradaki:
                with self.kilit:
                    self.calisan[aksama_id] = self.isciler.submit(self._yurut, aksama_id, None)
        except Exception as h:
            kayitci.exception("Karar %s yarım kaldı", aksama_id)
            hata = h
        with self.kilit:  # karar bitti; ajanlar çalışmıyorsa hemen yeni karar verilebilir
            if self.calisan.get(aksama_id) is self.kararlar.pop(aksama_id, None):
                self.calisan.pop(aksama_id, None)
        if hata:
            sonuc.set_exception(hata)
        else:
            sonuc.set_result(None)

    def _bos_olmali(self, aksama_id: int) -> None:
        if self.calisiyor(aksama_id):
            raise KararHatasi("Asistan bu plan üzerinde çalışıyor, birkaç saniye sonra yeniden dene.", 409)

    def _baslat(self, aksama_id: int, girdi: Any) -> None:
        with self.kilit:
            self._bos_olmali(aksama_id)
            self.calisan[aksama_id] = self.isciler.submit(self._yurut, aksama_id, girdi)

    def baslat(self, aksama_id: int) -> None:
        self._baslat(aksama_id, {"aksama_id": aksama_id})

    def karar(self, aksama_id: int, karar: Satir) -> None:
        """Kararı akışa verir ve uygulanmasını bekler. Ajanlar gerekiyorsa arkada çalışmayı sürdürür."""
        if not self.calisiyor(aksama_id) and self.graf.get_state(self._ayar(aksama_id)).next != ("onay",):
            raise KararHatasi("Bu plan artık onay beklemiyor.", 409)
        sonuc: Future[None] = Future()
        with self.kilit:
            self._bos_olmali(aksama_id)
            is_ = self.kararcilar.submit(self._karari_yurut, aksama_id, karar, sonuc)
            self.calisan[aksama_id] = self.kararlar[aksama_id] = is_
        try:
            sonuc.result(timeout=KARAR_SINIRI)
        except TimeoutError:
            if is_.cancel():  # hiç başlamamış
                raise KararHatasi("Sistem meşgul, karar uygulanmadı. Yeniden dene.", 503) from None
            raise KararHatasi("Karar hâlâ uygulanıyor. Biraz sonra sayfayı yenile.", 503) from None

    def calisiyor(self, aksama_id: int) -> bool:
        f = self.calisan.get(aksama_id)
        return f is not None and not f.done()

    def ajan_durumlari(self, aksama_id: int, cikti: Satir) -> list[Satir]:
        """Her ajanın hâli: çalışırken bellekten, bitince akışın Oracle'daki kaydından."""
        calisiyor = self.calisiyor(aksama_id)
        return [
            {
                "ad": ad,
                "durum": self.canli.get((aksama_id, ad), "bekliyor")
                if calisiyor
                else (cikti.get(ad) or {}).get("durum", "olmadi"),
                "sure_ms": None if calisiyor else (cikti.get(ad) or {}).get("sure_ms"),
            }
            for ad in AJANLAR
        ]

    def ciktilar(self, aksama_id: int) -> Satir:
        return dict(self.graf.get_state(self._ayar(aksama_id)).values)

    def yarim_kalanlari_surdur(self, aksamalar: list[int]) -> None:
        """Program ajanlar çalışırken kapandıysa kaldığı yerden devam eder."""
        for no in aksamalar:
            durum = self.graf.get_state(self._ayar(no))
            if durum.next == ("uygula",):
                # Karar uygulanırken kapanmış ve işlem geri alınmış. Kendiliğinden uygulanmaz, yeniden sorulur
                self.graf.update_state(self._ayar(no), {"karar_hatasi": YARIM_KARAR}, as_node="uygula")
                self._baslat(no, None)
            elif durum.next != ("onay",):
                self._baslat(no, None if durum.next else {"aksama_id": no})

    def kapat(self) -> None:
        self.kararcilar.shutdown(wait=True)
        self.isciler.shutdown(wait=True)


def hak_gruplari(plan: Satir) -> dict[str, list[Satir]]:
    """Ajanın bakacağı gruplar. Eldeki yönetmelik metni planın kuralına ait değilse ajana sorulmaz."""
    return ajanlar.grupla(plan["yolcular"], ajanlar.hak_grubu) if plan["metin_uygun"] else {}


def ozel_yolcular(plan: Satir) -> list[Satir]:
    return [y for y in plan["yolcular"] if y["ozel_ihtiyac"] != "yok" and y["durum"]]
