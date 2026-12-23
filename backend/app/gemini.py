"""Gemini'ye giden istekler. Anahtar yalnızca ortam değişkeninden okunur."""

import os
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any, NamedTuple

import httpx

from app.mevzuat import BOYUT

KOK = "https://generativelanguage.googleapis.com/v1beta"
GOMME_MODELI = "gemini-embedding-2"
BEKLEMELER = (2.0, 6.0, 15.0)  # model doluyken denemeler arası saniye
DAKIKADA = 14  # ücretsiz katman dakikada 15 isteğe izin veriyor


class Sira:
    """Bütün ajanların isteklerini dakikalık sınırın altında tutar."""

    def __init__(self, adet: int) -> None:
        self.anlar: deque[float] = deque(maxlen=adet)
        self.kilit = threading.Lock()

    def bekle(self) -> None:
        with self.kilit:
            simdi = time.monotonic()
            an = max(simdi, self.anlar[0] + 60) if len(self.anlar) == self.anlar.maxlen else simdi
            self.anlar.append(an)
        time.sleep(an - simdi)


SIRA = Sira(DAKIKADA)


class AsistanHatasi(Exception):
    """Mesajı çalışana gösterilir. `kayit` yalnızca model_istegi tablosuna yazılır."""

    def __init__(self, mesaj: str, kayit: str = "") -> None:
        super().__init__(mesaj)
        self.kayit = kayit


class Istek(NamedTuple):
    model: str
    sure_ms: int
    girdi: int | None = None
    cikti: int | None = None
    hata: str | None = None


class Gemini:
    def __init__(self, kaydet: Callable[[Istek], None]) -> None:
        self.anahtar = os.environ.get("GEMINI_API_KEY", "")
        self.model = os.environ.get("GEMINI_MODELI", "gemini-3.5-flash-lite")
        self.kaydet = kaydet

    def adimlar(
        self,
        girdi: list[dict[str, Any]],
        araclar: list[dict[str, Any]] | None = None,
        sema: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Modelin attığı adımlar: düşünme, araç çağrısı ya da metin."""
        govde: dict[str, Any] = {"model": self.model, "store": False, "input": girdi}
        if araclar:
            govde["tools"] = araclar
        if sema:
            govde["response_format"] = {"type": "text", "mime_type": "application/json", "schema": sema}
        yanit = self._gonder(f"{KOK}/interactions", govde, self.model)
        adimlar = yanit.get("steps")
        if not isinstance(adimlar, list):
            raise AsistanHatasi("Asistanın cevabı okunamadı.")
        return adimlar

    def gom(self, metinler: list[str]) -> list[list[float]]:
        """Her metin için bir vektör."""
        ad = f"models/{GOMME_MODELI}"
        istekler = [
            {"model": ad, "content": {"parts": [{"text": m}]}, "output_dimensionality": BOYUT}
            for m in metinler
        ]
        yanit = self._gonder(f"{KOK}/{ad}:batchEmbedContents", {"requests": istekler}, GOMME_MODELI)
        vektorler = [v["values"] for v in yanit.get("embeddings", [])]
        if len(vektorler) != len(metinler) or any(len(v) != BOYUT for v in vektorler):
            raise AsistanHatasi("Yönetmelikte arama yapılamadı.")
        return vektorler

    def _gonder(self, adres: str, govde: dict[str, Any], model: str) -> dict[str, Any]:
        if not self.anahtar:
            raise AsistanHatasi("Asistan bağlı değil: Gemini anahtarı yok.")
        for bekle in (*BEKLEMELER, None):
            if model != GOMME_MODELI:
                SIRA.bekle()
            basla = time.monotonic()
            hata, dolu = None, None
            try:
                y = httpx.post(
                    adres,
                    json=govde,
                    headers={"x-goog-api-key": self.anahtar, "Api-Revision": "2026-05-20"},
                    timeout=30,
                )
            except httpx.HTTPError as h:
                hata, kod = type(h).__name__, 0
            else:
                kod = y.status_code
                if kod != 200:
                    hata = f"HTTP {kod}: {y.text[:300]}"
                    # Dakikalık sınırda Gemini kaç saniye bekleneceğini söyler; günlük sınırda beklemek işe yaramaz
                    if kod == 429 and re.search(r"per ?minute", y.text, re.IGNORECASE):
                        dolu = re.search(r"retry in (\d+)", y.text)
            sure = round((time.monotonic() - basla) * 1000)
            if hata is None:
                veri: dict[str, Any] = y.json()
                kullanim = veri.get("usage") or {}
                self.kaydet(
                    Istek(
                        model, sure, kullanim.get("total_input_tokens"), kullanim.get("total_output_tokens")
                    )
                )
                return veri
            self.kaydet(Istek(model, sure, hata=hata))
            if bekle is None or not (dolu or kod in (500, 503)):
                break
            time.sleep(min(int(dolu[1]) + 1, 60) if dolu else bekle)
        if kod == 429 and "per day" in (hata or ""):
            raise AsistanHatasi("Asistanın bugünkü ücretsiz sınırı doldu, yarın yeniden dene.", hata or "")
        if kod == 429:
            raise AsistanHatasi("Asistanın ücretsiz sınırı doldu. Biraz sonra yeniden dene.", hata or "")
        raise AsistanHatasi("Asistan şu an cevap vermiyor. Biraz sonra yeniden dene.", hata or "")
