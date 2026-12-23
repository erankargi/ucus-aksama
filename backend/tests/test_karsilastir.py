"""PL/SQL planı, Python'da ayrıca yazılmış hesapla birebir aynı mı?"""

import random
from datetime import timedelta

import pytest

from tests.referans import Durum, hesapla

DURUM = []


@pytest.mark.parametrize("tohum", range(60))
def test_ayni_sonuc(k, tohum):
    if not DURUM:
        DURUM.append(Durum(k.oku))
    d = DURUM[0]
    r = random.Random(tohum)
    iptal = tohum % 3 == 0
    ag = [i for i, u in d.ucus.items() if u["kalkis"].year == 2027]
    aktarmali = [i for i in ag if any(d.yol[z][-1] != i for z in d.binen[i])]
    ucus = r.choice(ag if iptal else aktarmali)
    gecikme = None if iptal else r.choice([20, 35, 50, 75, 90, 125, 180, 240, 320, 600])
    neden = r.choice(["teknik", "operasyonel", "hava", "grev"])
    bildirim = d.ucus[ucus]["kalkis"] - timedelta(days=r.choice([0, 0, 3, 7, 10, 14, 20]))
    if tohum % 4 == 0:  # dolu gün: çoğu uçuşta yer yok
        dolu = [i for i in ag if r.random() < 0.8]
        with k.b.cursor() as c:
            c.executemany(
                "DELETE FROM ucus_koltuk WHERE ucus_id = :1 AND rezervasyon_id IS NULL", [(i,) for i in dolu]
            )
        eski, d.bos = d.bos, {i: 0 if i in dolu else n for i, n in d.bos.items()}
    try:
        beklenen = hesapla(d, iptal, ucus, gecikme, neden in ("teknik", "operasyonel"), bildirim)
    finally:
        if tohum % 4 == 0:
            d.bos = eski
    a = k.planla(ucus, gecikme, neden, bildirim.replace(tzinfo=None).isoformat())

    yollar = {}
    for s in k.oku("SELECT * FROM yerlestirme_ucus WHERE aksama_id = :a ORDER BY sira", a=a):
        yollar.setdefault(s["rezervasyon_id"], []).append(s["ucus_id"])
    yer = {s["rezervasyon_id"]: s for s in k.oku("SELECT * FROM yerlestirme WHERE aksama_id = :a", a=a)}
    bulunan = {
        h["rezervasyon_id"]: (
            yollar.get(h["rezervasyon_id"], []) if h["rezervasyon_id"] in yer else None,
            yer[h["rezervasyon_id"]]["yeni_varis"] if h["rezervasyon_id"] in yer else None,
            (h["gec_varis_dk"], h["tazminat_avro"], h["indirimli_avro"], h["ikram"],
             h["konaklama"], h["iade"], h["incelenmeli"]),
        )
        for h in k.oku("SELECT * FROM hak WHERE aksama_id = :a", a=a)
    }  # fmt: skip
    assert bulunan == beklenen
    assert set(yer) <= set(bulunan)

    k.onayla(a)
    k.tutarli()
