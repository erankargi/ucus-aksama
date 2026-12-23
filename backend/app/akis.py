"""LangGraph akışı: hazırla → üç ajan aynı anda → denetle → çalışanın kararını bekle → uygula.

Akışın nerede kaldığı Oracle'da durur; program kapanıp açılsa da onay bekleyen plan kaybolmaz.
"""

import logging
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, TypedDict

import oracledb
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from langgraph_oracledb.checkpoint.oracle import OracleSaver

from app import ajanlar, mevzuat
from app.ajanlar import Model, Satir
from app.gemini import AsistanHatasi, Gemini, Istek
from app.plan import KararHatasi, karari_uygula, plan_oku, secenekleri_oku
from app.veritabani import islem

AJANLAR = ("yerlestirme", "haklar", "mesaj")
EN_FAZLA_DUZELTME = 1
kayitci = logging.getLogger(__name__)


class Durum(TypedDict, total=False):
    aksama_id: int
    # Her ajan yalnızca kendi alanına yazar: {"durum": ..., "cevaplar": {grup: cevap}}
    yerlestirme: Satir
    haklar: Satir
    mesaj: Satir
    hatalar: dict[str, dict[str, str]]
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
        self.kilit = threading.Lock()
        self.vektor_kilidi = threading.Lock()
        self.calisan: dict[int, Future[None]] = {}
        kayit = OracleSaver(havuz)
        kayit.setup()
        self.graf = self._kur().compile(checkpointer=kayit)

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
        g.add_node("hazirla", lambda s: {"deneme": 0, "hatalar": {}, "karar_hatasi": None})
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

    def _ajan(
        self, s: Durum, ad: str, gereken: list[str], sor: Callable[[Model, list[str]], dict[str, Satir]]
    ) -> Satir:
        """Yalnızca cevabı eksik gruplar için sorar; hepsi varsa modele gitmez."""
        kutu: Any = s.get(ad) or {}
        eski: dict[str, Satir] = kutu.get("cevaplar", {})
        eksik = [g for g in gereken if g not in eski]
        if not eksik:
            return {ad: {"durum": "tamam", "cevaplar": eski}}
        try:
            yeni = sor(self.model_yap(s["aksama_id"], ad), eksik)
            return {ad: {"durum": "tamam", "cevaplar": {**eski, **yeni}}}
        except AsistanHatasi as h:
            return {ad: {"durum": "olmadi", "not": str(h), "cevaplar": eski}}
        except Exception:  # bir ajanın bozulması planı ve öteki ajanları durdurmaz
            kayitci.exception("%s ajanı bozuldu", ad)
            return {ad: {"durum": "olmadi", "not": "Asistanda beklenmeyen bir hata oldu.", "cevaplar": eski}}

    def _plan(self, s: Durum) -> Satir:
        with islem(self.havuz) as b:
            return plan_oku(b, s["aksama_id"])

    def _yerlestirme(self, s: Durum) -> Satir:
        yolcular = {str(y["rezervasyon_id"]): y for y in ozel_yolcular(self._plan(s))}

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
        gruplar = ajanlar.grupla(p["yolcular"], ajanlar.hak_grubu)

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
        gruplar = ajanlar.grupla(p["yolcular"], ajanlar.hak_grubu)
        gereken: dict[str, list[str]] = {
            "yerlestirme": [str(y["rezervasyon_id"]) for y in ozel_yolcular(p)],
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
        except KararHatasi as h:
            return {"karar_hatasi": {"kod": h.kod, "mesaj": str(h)}}
        return {"karar_hatasi": None}

    @staticmethod
    def _karardan_sonra(s: Durum) -> str:
        if s["karar_hatasi"]:
            return "onay"
        return "hazirla" if s["karar"]["tur"] in ("degistir", "yenile") else END

    # ---- Dışarıdan çağrılanlar ----

    def _ayar(self, aksama_id: int) -> Any:
        return {"configurable": {"thread_id": f"aksama-{aksama_id}"}}

    def _yurut(self, aksama_id: int, girdi: Any, karar: Future[None] | None = None) -> None:
        ret: KararHatasi | None = None
        try:
            for adim in self.graf.stream(girdi, self._ayar(aksama_id), stream_mode="updates"):
                if karar and not karar.done() and "uygula" in adim:
                    h = adim["uygula"]["karar_hatasi"]
                    if h:
                        ret = KararHatasi(h["mesaj"], h["kod"])
                    else:
                        karar.set_result(None)
        except Exception as h:
            kayitci.exception("Akış %s durdu", aksama_id)
            if karar and not karar.done():
                karar.set_exception(h)
        if karar and ret:  # akış yeniden onay beklemeye geçti; hemen yeni karar verilebilir
            with self.kilit:
                self.calisan.pop(aksama_id, None)
            karar.set_exception(ret)

    def _baslat(self, aksama_id: int, girdi: Any, karar: Future[None] | None = None) -> None:
        with self.kilit:
            if self.calisiyor(aksama_id):
                raise KararHatasi(
                    "Asistan bu plan üzerinde çalışıyor, birkaç saniye sonra yeniden dene.", 409
                )
            self.calisan[aksama_id] = self.isciler.submit(self._yurut, aksama_id, girdi, karar)

    def baslat(self, aksama_id: int) -> None:
        self._baslat(aksama_id, {"aksama_id": aksama_id})

    def karar(self, aksama_id: int, karar: Satir) -> None:
        """Kararı akışa verir ve uygulanmasını bekler. Ajanlar gerekiyorsa arkada çalışmayı sürdürür."""
        if not self.calisiyor(aksama_id) and self.graf.get_state(self._ayar(aksama_id)).next != ("onay",):
            raise KararHatasi("Bu plan artık onay beklemiyor.", 409)
        sonuc: Future[None] = Future()
        self._baslat(aksama_id, Command(resume=karar), sonuc)
        sonuc.result(timeout=60)

    def calisiyor(self, aksama_id: int) -> bool:
        f = self.calisan.get(aksama_id)
        return f is not None and not f.done()

    def ciktilar(self, aksama_id: int) -> Satir:
        return dict(self.graf.get_state(self._ayar(aksama_id)).values)

    def yarim_kalanlari_surdur(self, aksamalar: list[int]) -> None:
        """Program ajanlar çalışırken kapandıysa kaldığı yerden devam eder."""
        for no in aksamalar:
            durum = self.graf.get_state(self._ayar(no))
            if durum.next != ("onay",):
                self._baslat(no, None if durum.next else {"aksama_id": no})

    def kapat(self) -> None:
        self.isciler.shutdown(wait=True)


def ozel_yolcular(plan: Satir) -> list[Satir]:
    ozel = [y for y in plan["yolcular"] if y["ozel_ihtiyac"] != "yok" and y["durum"]]
    return ozel[: ajanlar.EN_FAZLA_OZEL]
