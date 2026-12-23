"""Örnek senaryo: İzmir-İstanbul uçağı 50 dakika gecikiyor."""

from datetime import datetime, timedelta

from aksama import Ucus, Yolcu, etkilenenler, gecikme_tazminati, yerlestir


def saat(s, gun=5):
    return datetime(2027, 1, gun, *map(int, s.split(":")))


def senaryo():
    liste = [
        Ucus("HV101", "ADB", "IST", saat("14:00"), saat("15:10"), 180, 150),
        Ucus("HV201", "IST", "LHR", saat("16:30"), saat("20:40"), 180, 170),
        Ucus("HV203", "IST", "LHR", saat("19:30"), saat("23:40"), 180, 171),
        Ucus("HV205", "IST", "LHR", saat("08:00", 6), saat("12:10", 6), 180, 120),
        Ucus("HV301", "IST", "FRA", saat("18:00"), saat("21:10"), 180, 140),
        Ucus("HV401", "IST", "JFK", saat("16:45"), saat("03:45", 6), 300, 290),
        Ucus("HV403", "IST", "JFK", saat("20:00"), saat("07:00", 6), 300, 298),
    ]
    ucuslar = {u.no: u for u in liste}
    yolcular = [Yolcu(f"Londra {i:02}", ["HV101", "HV201"], oncelikli=i in (7, 11)) for i in range(1, 13)]
    yolcular += [Yolcu(f"New York {i:02}", ["HV101", "HV401"]) for i in range(1, 4)]
    yolcular += [Yolcu(f"Frankfurt {i:02}", ["HV101", "HV301"]) for i in range(1, 9)]
    yolcular += [Yolcu(f"İstanbul {i:03}", ["HV101"]) for i in range(1, 128)]
    return ucuslar, yolcular


if __name__ == "__main__":
    ucuslar, yolcular = senaryo()
    print(f"Gecikmeden önce açıkta kalan: {len(etkilenenler(ucuslar, yolcular))}")
    ucuslar["HV101"].gecikme = timedelta(minutes=50)
    plan = yerlestir(ucuslar, yolcular)
    print(f"HV101 50 dakika gecikti. {len(yolcular)} yolcunun {len(plan)} tanesi aktarmasını kaçırıyor.\n")
    for o in plan:
        ilk = o.yolcu.ucuslar[0]
        if not o.yeni:
            print(f"{o.yolcu.ad:13} {o.eski.no} -> UYGUN KOLTUK YOK, çalışan karar verir")
            continue
        t = gecikme_tazminati(ucuslar[ilk].nereden, o.eski.nereye, o.gec_varis, "teknik")
        print(f"{o.yolcu.ad:13} {o.eski.no} -> {o.yeni.no}  {o.yeni.yeni_kalkis:%d.%m %H:%M}  "
              f"{o.gec_varis} geç  tazminat {t} avro{'  (öncelikli)' if o.yolcu.oncelikli else ''}")
