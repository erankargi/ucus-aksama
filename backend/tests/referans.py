"""Aynı kuralların Python'da ayrıca yazılmış hâli. PL/SQL'in sonucu bununla karşılaştırılır."""

from datetime import timedelta
from math import asin, cos, radians, sin, sqrt

DK = timedelta(minutes=1)
GUN = timedelta(days=1)


class Durum:
    def __init__(self, oku):
        self.yer = {h["kod"]: h for h in oku("SELECT * FROM havalimani")}
        self.ucus = {
            u["ucus_id"]: u
            for u in oku("SELECT ucus_id, nereden, nereye, kalkis, varis, gecikme_dk FROM ucus")
        }
        self.bos = {
            s["ucus_id"]: s["bos"]
            for s in oku(
                "SELECT ucus_id, COUNT(*) - COUNT(rezervasyon_id) bos FROM ucus_koltuk GROUP BY ucus_id"
            )
        }
        self.rez = {
            r["rezervasyon_id"]: r
            for r in oku(
                "SELECT r.*, y.ozel_ihtiyac FROM rezervasyon r JOIN yolcu y ON y.yolcu_id = r.yolcu_id"
            )
        }
        self.yol, self.binen = {}, {}
        for s in oku("SELECT * FROM rezervasyon_ucus ORDER BY rezervasyon_id, sira"):
            self.yol.setdefault(s["rezervasyon_id"], []).append(s["ucus_id"])
            self.binen.setdefault(s["ucus_id"], []).append(s["rezervasyon_id"])

    def km(self, a, b):
        e1, b1, e2, b2 = (radians(self.yer[x][y]) for x in (a, b) for y in ("enlem", "boylam"))
        h = sin((e2 - e1) / 2) ** 2 + cos(e1) * cos(e2) * sin((b2 - b1) / 2) ** 2
        return 2 * 3962.6 * 1.609344 * asin(sqrt(h))

    def sinif(self, a, b):
        """(tazminat, süre sınırı): madde 8/1 ve 7/1"""
        if self.yer[a]["ulke"] == self.yer[b]["ulke"] == "TR":
            return 100, 120
        km = self.km(a, b)
        return (250, 120) if km <= 1500 else (400, 180) if km <= 3500 else (600, 240)


def hesapla(d, iptal_mi, bozuk, gecikme, havayolu_kusuru, bildirim):
    """{yolcu: (yeni uçuşlar, yeni varış, haklar)}"""
    gec = {i: u["gecikme_dk"] for i, u in d.ucus.items()}
    if not iptal_mi:
        gec[bozuk] = gecikme
    kalkis = {i: u["kalkis"] + gec[i] * DK for i, u in d.ucus.items()}
    varis = {i: u["varis"] + gec[i] * DK for i, u in d.ucus.items()}
    ucan = [i for i in d.ucus if not (iptal_mi and i == bozuk)]
    kalkanlar = {}
    for i in ucan:
        kalkanlar.setdefault(d.ucus[i]["nereden"], []).append(i)
    bos = dict(d.bos)
    f = d.ucus[bozuk]

    def haklar(rez, bozulan, kacan, yeni_ucus, yk, yv, yeni=()):
        r = d.rez[rez]
        tutar, sinir = d.sinif(r["nereden"], r["nereye"])
        gec_dk = None if yv is None else max(0, round((yv - r["planlanan_varis"]) / DK))
        eski = d.ucus[bozulan]["kalkis"]
        bekleme = None if yk is None else round((yk - eski) / DK)
        inceleme = kacan
        if iptal_mi:
            iade, para = True, tutar if havayolu_kusuru else 0
            kala = eski - bildirim
            if kala >= 14 * GUN:
                para = 0
            elif yk is not None:
                erken, en_gec = (120, 240) if kala >= 7 * GUN else (60, 120)
                if bekleme >= -erken and gec_dk <= en_gec:
                    para = 0
            ikram_siniri = 120
        else:
            para = tutar if havayolu_kusuru and gec_dk is not None and gec_dk >= 180 else 0
            iade = para > 0 or gecikme >= 300
            if havayolu_kusuru and gec_dk is None:
                para, inceleme, iade = None, True, True
            ikram_siniri = 120 if kacan else d.sinif(f["nereden"], f["nereye"])[1]
        yari = para / 2 if para and yeni_ucus and gec_dk is not None and gec_dk <= sinir else None
        if not iptal_mi and kacan and gecikme >= d.sinif(f["nereden"], f["nereye"])[1]:
            bekleme = max(bekleme or 0, gecikme)  # ilk uçuşu da bekledi
        yersiz = yeni_ucus and yv is None  # üç gün içinde yer yok: geceyi de geçirecek
        ikram = "içecek, yemek, ara yemek" if yersiz else None
        if not yersiz and bekleme is not None and bekleme >= ikram_siniri:
            ikram = (
                "içecek" + (", yemek" if bekleme >= 180 else "") + (", ara yemek" if bekleme >= 300 else "")
            )
        tr = 3 * timedelta(hours=1)
        otel = yersiz or (yk is not None and (yk + tr).date() > (eski + tr).date())
        if not iptal_mi:
            otel = otel or (kalkis[bozuk] + tr).date() > (f["kalkis"] + tr).date()
        for once, sonra in zip(yeni, yeni[1:], strict=False):  # aktarmada gece: saat saat 03.00'e bak
            an = varis[once]
            while an < kalkis[sonra]:
                otel = otel or ((an + tr).hour, (an + tr).minute) == (3, 0)
                an += DK
        return gec_dk, para, yari, ikram, otel, iade, inceleme

    def yer_bul(rez, sonrakiler, bas, son, hazir):
        def binebilir(i):
            return bos[i] > 0 or i in sonrakiler

        en_iyi = None
        for i in kalkanlar.get(bas, []):
            if not (hazir <= kalkis[i] <= hazir + 3 * GUN and binebilir(i)):
                continue
            if d.ucus[i]["nereye"] == son:
                adaylar = [(varis[i], 0, i, 0)]
            else:
                adaylar = [
                    (varis[j], 1, i, j) for j in kalkanlar.get(d.ucus[i]["nereye"], [])
                    if d.ucus[j]["nereye"] == son and varis[i] + 60 * DK <= kalkis[j] <= hazir + 3 * GUN
                    and binebilir(j)
                ]  # fmt: skip
            en_iyi = min([*adaylar, *([en_iyi] if en_iyi else [])], default=None)
        if en_iyi is None:
            return [], None, None
        yol = [x for x in en_iyi[2:] if x]
        for x in yol:
            if x not in d.yol[rez]:
                bos[x] -= 1
        return yol, kalkis[yol[0]], en_iyi[0]

    def oncelik(rez):
        return d.rez[rez]["ozel_ihtiyac"] == "yok", d.rez[rez]["planlanan_varis"], rez

    sonuc = {}
    for rez in sorted(d.binen.get(bozuk, []), key=oncelik):
        yol = d.yol[rez]
        s = yol.index(bozuk)
        if iptal_mi:
            hazir = max(f["kalkis"], varis[yol[s - 1]] + 60 * DK) if s else f["kalkis"]
            bozulan, bas = bozuk, f["nereden"]
        elif s + 1 < len(yol) and kalkis[yol[s + 1]] < varis[bozuk] + 60 * DK:
            s, hazir = s + 1, varis[bozuk] + 60 * DK
            bozulan, bas = yol[s], f["nereye"]
        else:
            if gecikme >= 120:
                sonuc[rez] = None, None, haklar(rez, bozuk, False, False, kalkis[bozuk], varis[yol[-1]])
            continue
        yeni, yk, yv = yer_bul(rez, yol[s + 1 :], bas, d.rez[rez]["nereye"], hazir)
        sonuc[rez] = yeni, yv, haklar(rez, bozulan, not iptal_mi, True, yk, yv, yeni)
    return sonuc
