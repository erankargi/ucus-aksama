import { useCallback, useEffect, useState } from 'react'
import {
  type AjanAdi, type AjanDurumu, api, ApiHatasi, avro, butunYol, DURUM, gecikme, gunSaat, type HakGrubu, type Iz, type Madde, NEDEN,
  type Plan, type Rol, type Secenek, suankiMi, sure, type Yol, type Yolcu,
} from './api'

const IHTIYAC = { yok: '', hareket_kisitli: 'Hareket kısıtlı', yalniz_cocuk: 'Yalnız çocuk' }
const SAYFA = 25
const AJAN: Record<AjanAdi, string> = { yerlestirme: 'Özel yolcular', haklar: 'Yönetmelik', mesaj: 'Yolcu mesajları' }
const AJAN_DURUMU: Record<AjanDurumu, string> = {
  bekliyor: 'sırada',
  calisiyor: 'çalışıyor…',
  duzeltiyor: 'düzeltiyor…',
  bitti: '✓',
  tamam: '✓',
  olmadi: 'yazamadı',
  atlandi: 'bakmadı: metin bu kurala ait değil',
}
const ELENDI = 'Asistanın yazdığı denetimden geçmedi, gösterilmiyor.'
type Suz = 'hepsi' | 'yersiz' | 'ozel' | 'kacan' | 'tazminat' | 'gitmeyen'

export function PlanEkrani({ no, ad, rol, degisti }: { no: number; ad: (k: string) => string; rol: Rol; degisti: () => void }) {
  const [p, setP] = useState<Plan>()
  const [hata, setHata] = useState<ApiHatasi>()
  const [bekle, setBekle] = useState(false)

  const yukle = useCallback(
    () =>
      api<Plan>(`/aksamalar/${no}`)
        .then(setP)
        .catch((h: ApiHatasi) => setHata(h)),
    [no],
  )
  useEffect(() => {
    void yukle()
  }, [yukle])
  const calisiyor = p?.asistan.calisiyor
  const gidiyor = !!p?.bildirim && p.bildirim.bekliyor + p.bildirim.yeniden_denenecek > 0
  useEffect(() => {
    if (!calisiyor && !gidiyor) return
    // Önceki cevap gelmeden yenisi istenmez; yavaşlayan sunucuda istekler birikmesin
    let z = 0
    const bekleyip = () => {
      z = setTimeout(() => void yukle().then(bekleyip), 1500)
    }
    bekleyip()
    return () => clearTimeout(z)
  }, [calisiyor, gidiyor, yukle])

  async function gonder(yol: string, govde: object = {}) {
    setBekle(true)
    setHata(undefined)
    try {
      setP(await api<Plan>(`/aksamalar/${no}${yol}`, govde))
      degisti()
    } catch (h) {
      setHata(h as ApiHatasi)
      await yukle()  // plan bu arada değişmiş ya da başkası karar vermiş olabilir
      degisti()
    }
    setBekle(false)
  }

  async function yenidenPlanla() {
    if (!p) return
    setBekle(true)
    try {
      const yeni = await api<Plan>('/aksamalar', { ucus_id: p.ucus_id, tur: p.tur, neden: p.neden, gecikme_dk: p.gecikme_dk })
      degisti()
      location.hash = `#/plan/${yeni.aksama_id}`
    } catch (h) {
      setHata(h as ApiHatasi)
      setBekle(false)
    }
  }

  if (!p) return hata ? <p className="hata">{hata.message}</p> : <p className="alt">Plan açılıyor…</p>
  const taslak = p.durum === 'taslak'
  const degistirebilir = taslak && rol === 'operator'
  // Uçuş önerisini asistan yazmadıysa kodun bulduğu kalır
  const onerilen = (y: Yolcu) => y.asistan?.secilen ?? y.kod?.secilen
  const bekleyen = (y: Yolcu) => {
    const o = onerilen(y)
    return !!o && !suankiMi(y, o)
  }
  const ozel = p.yolcular
    .filter((y) => y.ozel_ihtiyac !== 'yok' && y.durum)
    .sort((a, b) => Number(bekleyen(b)) - Number(bekleyen(a)))
  const incelenecek = p.yolcular.reduce((t, y) => t + (y.incelenmeli ? (y.tazminat_avro ?? 0) : 0), 0)
  const oneriSayisi = ozel.filter(bekleyen).length
  async function degistir(y: Yolcu, s: Yol) {
    await gonder(`/yolcular/${y.rezervasyon_id}`, { u1: s.u1, u2: s.u2 })
  }

  return (
    <article className="plan">
      <div className="baslik">
        <div>
          <h2>
            {ad(p.nereden)} – {ad(p.nereye)}, {p.tur === 'iptal' ? 'iptal' : `${p.gecikme_dk} dakika gecikme`}
          </h2>
          <p className="alt">
            {p.ucus_no} · {gunSaat(p.kalkis)} · {NEDEN[p.neden]}
            {p.hazirlayan && ` · Hazırlayan: ${p.hazirlayan}`}
          </p>
        </div>
        <em className={'d-' + p.durum}>{DURUM[p.durum]}</em>
      </div>

      <dl className="ozet">
        <div>
          <dt>{p.durum === 'onaylandi' ? 'Yeni uçuşa geçti' : 'Yeni uçuş bulundu'}</dt>
          <dd>{p.ozet.yer_onerilen}</dd>
        </div>
        <div className={p.ozet.koltuk_bulunamayan ? 'uyari' : ''}>
          <dt>Yer bulunamadı</dt>
          <dd>{p.ozet.koltuk_bulunamayan}</dd>
        </div>
        <div>
          <dt>Toplam tazminat</dt>
          <dd>{avro(p.ozet.tazminat_avro)}</dd>
          {p.ozet.incelenmesi_gereken > 0 && (
            <dd className="alt">
              Kesin değil: {avro(incelenecek)} için {p.ozet.incelenmesi_gereken} yolcu incelenecek
            </dd>
          )}
        </div>
      </dl>
      {p.yolcular.length === 0 && <p className="bilgi">Bu aksama kimseyi yerinden etmiyor: aktarmasını kaçıran ya da hakkı doğan yolcu yok.</p>}

      <Ajanlar a={p.asistan} />
      {!calisiyor && p.asistan.notlar.length > 0 && (
        <p className="bilgi">
          {p.asistan.notlar.join(' ')} Plan ve haklar tamam, yalnızca açıklamalar eksik. Yolculara hazır metin gider.{' '}
          {degistirebilir && (
            <button className="baglanti" disabled={bekle} onClick={() => gonder('/asistan')}>
              Yeniden sor
            </button>
          )}
        </p>
      )}

      {ozel.length > 0 && (
        <section>
          <h3>{taslak && (oneriSayisi > 0 || ozel.some((y) => y.durum === 'koltuk_yok')) ? 'Önce bunlara bak' : 'Özel ihtiyaçlı yolcular'}</h3>
          <ul className="ozeller">
            {ozel.map((y) => {
              const oneri = onerilen(y)
              return (
              <li key={y.rezervasyon_id}>
                <div>
                  <b>{y.ad}</b> <span className="etiket">{IHTIYAC[y.ozel_ihtiyac]}</span>
                  <small>
                    {ad(y.nereden)} – {ad(y.nereye)} ·{' '}
                    {y.yeni_varis ? `${butunYol(y)}, ${gunSaat(y.yeni_varis)} varış, ${gecikme(y, y.yeni_varis)}` : 'yer bulunamadı'}
                  </small>
                  {y.asistan && <p>{y.asistan.gerekce}</p>}
                  {!y.asistan && y.calisan_secti && <p className="alt">Uçuşunu çalışan seçti.</p>}
                  {!y.asistan && y.kod && <p>Sistem kontrolü: {y.kod.metin}</p>}
                  {y.elendi && <p className="alt">{ELENDI}</p>}
                </div>
                {degistirebilir && oneri && bekleyen(y) && (
                  <button disabled={bekle || calisiyor} onClick={() => degistir(y, oneri)}>
                    {oneri.ucuslar} uçuşuna geçir
                    <small>
                      {gunSaat(oneri.varis)} varış, {gecikme(y, oneri.varis)}
                    </small>
                  </button>
                )}
              </li>
              )
            })}
          </ul>
        </section>
      )}

      {p.hak_gruplari.length > 0 && (
        <section>
          <h3>Haklar</h3>
          <p className="alt kural">
            Uçuş günü geçerli olan kuralla hesaplandı: {p.kural_kaynagi}.
          </p>
          <ul className="haklar">
            {p.hak_gruplari.map((g, i) => (
              <Hak key={i} g={g} calisiyor={!!calisiyor} />
            ))}
          </ul>
        </section>
      )}

      {p.yolcular.length > 0 && <Yolcular p={p} ad={ad} degistirebilir={degistirebilir} kilitli={bekle || !!calisiyor} degistir={degistir} />}

      {p.bildirim && (
        <Bildirimler b={p.bildirim} bekle={bekle} yeniden={rol === 'izleyici' ? undefined : () => void gonder('/bildirimler')} />
      )}

      {p.izler.length > 0 && <Izler izler={p.izler} />}

      {(taslak || hata) && (
        <footer>
          {hata && (
            <p className="hata" role="alert">
              {hata.message}{' '}
              {rol === 'amir' && taslak && hata.message.includes('yeniden yapılmalı') && 'Bunu operatör yapabilir.'}
            </p>
          )}
          {taslak && (
            <>
              <p className="alt">
                {oneriSayisi > 0 && <b>{oneriSayisi} uçuş önerisi bekliyor. </b>}
                {rol === 'amir'
                  ? `Reddedersen ${p.tur === 'iptal' ? 'uçuş iptal kalır' : 'gecikme kayıtlı kalır'}, yolcuların yeri değişmez.`
                  : 'Bu planı amir onaylayacak. Onaylanana kadar kimsenin koltuğu değişmez.'}
              </p>
              {rol === 'operator' && (
                <button disabled={bekle || calisiyor} onClick={yenidenPlanla}>
                  Planı yeniden yap
                </button>
              )}
              {rol === 'amir' && (
                <>
                  <button disabled={bekle || calisiyor} onClick={() => void gonder('/red', { surum: p.surum })}>
                    Reddet
                  </button>
                  <button className="ana" disabled={bekle || calisiyor} onClick={() => void gonder('/onay', { surum: p.surum })}>
                    {p.ozet.yer_onerilen > 0 ? `Onayla, ${p.ozet.yer_onerilen} yolcuyu geçir` : 'Onayla'}
                  </button>
                </>
              )}
            </>
          )}
        </footer>
      )}
      {p.karar_veren && p.izler.length === 0 && (
        <p className="alt">
          Kararı veren: {p.karar_veren}
        </p>
      )}
    </article>
  )
}

function Ajanlar({ a }: { a: Plan['asistan'] }) {
  const elenen = a.elenen.reduce((t, e) => t + e.adet, 0)
  if (!a.calisiyor && a.ajanlar.every((x) => x.durum === 'olmadi')) return null
  return (
    <div className="bilgi ajanlar">
      <ul role="status">
        {a.ajanlar.map((x) => (
          <li key={x.ad} className={x.durum}>
            <b>{AJAN[x.ad]}</b> {AJAN_DURUMU[x.durum]}
            {!!x.sure_ms && ` ${(x.sure_ms / 1000).toLocaleString('tr-TR', { maximumFractionDigits: 1 })} sn`}
          </li>
        ))}
      </ul>
      {a.calisiyor && <p>Üç asistan aynı anda çalışıyor. Plan, onlar bitince onaylanabilir.</p>}
      {!a.calisiyor && a.duzeltilen + elenen > 0 && (
        <details>
          <summary>
            Denetim {a.duzeltilen + elenen} cevabı geri çevirdi: {a.duzeltilen} düzeltildi, {elenen} gösterilmiyor.
          </summary>
          {elenen > 0 ? (
            <ul>
              {a.elenen.map((e) => (
                <li key={e.ajan + e.neden}>
                  {AJAN[e.ajan]}, {e.adet} cevap. Asistana verilen uyarı: “{e.neden}”
                </li>
              ))}
            </ul>
          ) : (
            <p>Düzeltilen cevaplar yeniden denetlendi ve geçti.</p>
          )}
        </details>
      )}
    </div>
  )
}

function Bildirimler({ b, bekle, yeniden }: { b: NonNullable<Plan['bildirim']>; bekle: boolean; yeniden?: () => void }) {
  return (
    <section>
      <h3>Yolcu bildirimleri</h3>
      <dl className="ozet bildirim">
        <div>
          <dt>Gönderildi</dt>
          <dd>
            {b.gonderildi} / {b.toplam}
          </dd>
        </div>
        {b.bekliyor > 0 && (
          <div>
            <dt>Sırada</dt>
            <dd>{b.bekliyor}</dd>
          </div>
        )}
        {b.yeniden_denenecek > 0 && (
          <div>
            <dt>Takıldı, yeniden denenecek</dt>
            <dd>{b.yeniden_denenecek}</dd>
          </div>
        )}
        {b.gecersiz > 0 && (
          <div>
            <dt>Yeni plan yüzünden gönderilmedi</dt>
            <dd>{b.gecersiz}</dd>
          </div>
        )}
        {b.basarisiz > 0 && (
          <div className="uyari">
            <dt>Gönderilemedi</dt>
            <dd>{b.basarisiz}</dd>
          </div>
        )}
      </dl>
      {b.basarisiz > 0 && yeniden && (
        <button disabled={bekle} onClick={yeniden}>
          Gönderilemeyenleri yeniden dene
        </button>
      )}
      <p className="alt">
        Simülasyon: gerçek yolcuya mesaj gitmez, bazı hatalar bilerek üretilir.
        {b.hazir_metin > 0 && ` ${b.hazir_metin} yolcuya asistanın değil, sistemin hazır metni gitti.`}
      </p>
    </section>
  )
}

const BILDIRIM = {
  bekliyor: 'Gönderim sırasında',
  gonderildi: 'Gönderildi',
  basarisiz: 'Gönderilemedi',
  gecersiz: 'Gönderilmedi, yolcunun planı yeniden değişti',
}

function izMetni(i: Iz) {
  switch (i.olay) {
    case 'plan':
      return i.kim ? `${i.kim} planı hazırladı` : 'Plan hazırlandı'
    case 'eskidi':
      return 'Yerine yeni plan yapıldı'
    case 'onay':
      return `${i.kim} planı onayladı`
    case 'red':
      return `${i.kim} planı reddetti`
    case 'degisiklik':
      return `${i.kim}, yolcu ${i.yolcu} (rezervasyon ${i.rezervasyon_id}) için uçuşu değiştirdi: ${i.eski_yol ?? 'yer yoktu'} → ${i.yeni_yol}`
  }
}

function Izler({ izler }: { izler: Iz[] }) {
  return (
    <section>
      <h3>Kim ne yaptı?</h3>
      <ol className="izler">
        {izler.map((i, n) => (
          <li key={n}>
            <time dateTime={i.zaman}>{gunSaat(i.zaman)}</time>
            <span>
              {izMetni(i)}
              {i.ayrinti && <small>{i.ayrinti}</small>}
            </span>
          </li>
        ))}
      </ol>
      <p className="alt">Bu kayıtlar değiştirilemez ve silinemez.</p>
    </section>
  )
}

function gecAraligi([enAz, enCok]: [number, number]) {
  if (enCok <= 0) return 'zamanında varıyor'
  return enAz === enCok ? `${sure(enAz)} geç` : `${sure(enAz)} – ${sure(enCok)} geç`
}

function Hak({ g, calisiyor }: { g: HakGrubu; calisiyor: boolean }) {
  const maddeler = [g.tazminat_madde, g.hizmet_madde].filter(Boolean).join(', ').split(', ')
  return (
    <li>
      <div className="tutar">
        <b>{g.tazminat_avro === null ? 'Belirsiz' : g.tazminat_avro ? avro(g.tazminat_avro) : 'Tazminat yok'}</b>
        <small>{g.yolcu_sayisi} yolcu</small>
        {g.gec_varis_dk && <small>{gecAraligi(g.gec_varis_dk)}</small>}
      </div>
      <div>
        <p className="etiketler">
          {g.iade && <span className="etiket">Bilet iadesi</span>}
          {g.incelenmeli && <span className="etiket sari">İncele: {g.yeri_degisen ? 'kaçan aktarma' : 'belirsiz durum'}</span>}
          {g.asistan && !g.asistan.uyusuyor && <span className="etiket kirmizi">Asistan farklı düşünüyor</span>}
        </p>
        {g.nedenler.map((n) => (
          <p key={n}>{n}</p>
        ))}
        {g.elendi && <p className="alt">{ELENDI}</p>}
        {g.asistan ? <p className="alt"><b>Asistan: </b>{g.asistan.gerekce}</p> : calisiyor && <p className="alt">Gerekçe yazılıyor…</p>}
        <Maddeler baslik="Hesabın dayandığı" nolar={maddeler} />
        {g.asistan && <Maddeler baslik="Asistanın bulduğu" nolar={g.asistan.maddeler} />}
      </div>
    </li>
  )
}

function Maddeler({ baslik, nolar }: { baslik: string; nolar: string[] }) {
  const [acik, setAcik] = useState<Madde & { secilen: string }>()
  const tek = [...new Set(nolar)]
  return (
    <div className="maddeler">
      <span>{baslik}:</span>
      {tek.map((n) => (
        <button
          key={n}
          className="baglanti"
          aria-expanded={acik?.secilen === n}
          onClick={() => (acik?.secilen === n ? setAcik(undefined) : api<Madde>(`/mevzuat/${n}`).then((m) => setAcik({ ...m, secilen: n }), () => undefined))}
        >
          madde {n}
        </button>
      ))}
      {acik && (
        <blockquote>
          <b>{acik.baslik}</b>
          {acik.metin}
        </blockquote>
      )}
    </div>
  )
}

function Yolcular({ p, ad, degistirebilir, kilitli, degistir }: {
  p: Plan
  ad: (k: string) => string
  degistirebilir: boolean
  kilitli: boolean
  degistir: (y: Yolcu, s: Yol) => Promise<void>
}) {
  const [suz, setSuz] = useState<Suz>('hepsi')
  const [adet, setAdet] = useState(SAYFA)
  const [acik, setAcik] = useState<number>()
  const [ara, setAra] = useState('')
  const suzgecler: Record<Suz, [string, (y: Yolcu) => boolean]> = {
    hepsi: ['Hepsi', () => true],
    yersiz: ['Yer bulunamayan', (y) => y.durum === 'koltuk_yok'],
    ozel: ['Özel ihtiyaçlı', (y) => y.ozel_ihtiyac !== 'yok'],
    kacan: ['Aktarması kaçan', (y) => y.kacan_aktarma],
    tazminat: ['Tazminat alan', (y) => !!y.tazminat_avro],
    gitmeyen: ['Mesajı gitmeyen', (y) => y.bildirim?.durum === 'basarisiz'],
  }
  const aranan = ara.trim().toLocaleLowerCase('tr')
  const liste = p.yolcular.filter((y) => suzgecler[suz][1](y) && `${y.ad} ${y.rezervasyon_id}`.toLocaleLowerCase('tr').includes(aranan))
  return (
    <section>
      <h3>Yolcular</h3>
      <div className="suzgecler">
        {Object.entries(suzgecler).filter(([k]) => (k !== 'kacan' || p.tur === 'gecikme') && (k !== 'gitmeyen' || !!p.bildirim?.basarisiz)).map(([k, [etiket, f]]) => (
          <button key={k} aria-pressed={suz === k} onClick={() => { setSuz(k as Suz); setAdet(SAYFA) }}>
            {etiket} <small>{p.yolcular.filter(f).length}</small>
          </button>
        ))}
        <input type="search" aria-label="Yolcu ara" placeholder="Ad ya da rezervasyon" value={ara} onChange={(e) => { setAra(e.target.value); setAdet(SAYFA) }} />
      </div>
      <ul className="yolcular">
        {liste.slice(0, adet).map((y) => (
          <li key={y.rezervasyon_id}>
            <button className="satir" aria-expanded={acik === y.rezervasyon_id} onClick={() => setAcik(acik === y.rezervasyon_id ? undefined : y.rezervasyon_id)}>
              <span>
                <b>{y.ad}</b>
                {y.ozel_ihtiyac !== 'yok' && <span className="etiket">{IHTIYAC[y.ozel_ihtiyac]}</span>}
                <small>
                  {ad(y.nereden)} – {ad(y.nereye)} · rezervasyon {y.rezervasyon_id}
                </small>
              </span>
              <span>
                {y.durum === 'koltuk_yok' ? <b className="kirmizi">Yer bulunamadı</b> : (y.yeni_ucuslar ? butunYol(y) : 'Kendi uçuşunda')}
                <small>
                  {y.yeni_varis && `${gunSaat(y.yeni_varis)} varış, `}
                  {y.gec_varis_dk !== null && `${sure(y.gec_varis_dk)} geç`}
                </small>
              </span>
              <span className="para">
                {y.tazminat_avro === null ? 'Belirsiz' : y.tazminat_avro ? avro(y.tazminat_avro) : '–'}
                {y.incelenmeli && y.tazminat_avro !== 0 && <small>incelenecek</small>}
              </span>
            </button>
            {acik === y.rezervasyon_id && <Ayrinti p={p} y={y} degistirebilir={degistirebilir} kilitli={kilitli} degistir={degistir} />}
          </li>
        ))}
      </ul>
      {liste.length > adet && (
        <button onClick={() => setAdet(adet + 100)}>Kalan {liste.length - adet} yolcuyu göster</button>
      )}
      {liste.length === 0 && <p className="alt">{aranan ? 'Aramana uyan yolcu yok.' : 'Bu durumda yolcu yok.'}</p>}
    </section>
  )
}

function Ayrinti({ p, y, degistirebilir, kilitli, degistir }: { p: Plan; y: Yolcu; degistirebilir: boolean; kilitli: boolean; degistir: (y: Yolcu, s: Yol) => Promise<void> }) {
  const [secenekler, setSecenekler] = useState<Secenek[]>()
  const [hata, setHata] = useState('')
  const verilecek = [
    y.ikram && `Beklerken ${y.ikram}`,
    y.konaklama && 'Otel ve otele ulaşım',
    y.iade && 'İsterse bilet ücretini geri alır',
    y.indirimli_avro && `Havayolu tazminatı ${avro(y.indirimli_avro)} olarak ödeyebilir (madde 8/3)`,
  ].filter(Boolean)
  return (
    <div className="ayrinti">
      <div>
        {y.durum === 'koltuk_yok' && (
          <p className="bilgi">
            Üç gün içinde boş yer yok. {y.iade ? 'Yolcuya sor: bilet ücretini geri mi istiyor, sonraki bir tarihte mi uçmak istiyor? (madde 9/1)' : 'Yolcuyu ara, sonraki uçuşları birlikte konuşun.'}
          </p>
        )}
        <h4>Tazminat</h4>
        <p>{y.tazminat_nedeni}</p>
        <h4>Verilecekler</h4>
        {verilecek.length ? <ul>{verilecek.map((v) => <li key={String(v)}>{v}</li>)}</ul> : <p className="alt">Ek bir hizmet yok.</p>}
        {degistirebilir && y.durum && !secenekler && (
          <button
            disabled={kilitli}
            onClick={() =>
              api<Secenek[]>(`/aksamalar/${p.aksama_id}/yolcular/${y.rezervasyon_id}/secenekler`).then(setSecenekler, (h: Error) => setHata(h.message))
            }
          >
            Başka uçuş seç
          </button>
        )}
        {hata && <p className="hata">{hata}</p>}
        {secenekler?.length === 0 && <p className="alt">Üç gün içinde boş yer yok.</p>}
        {degistirebilir && secenekler && (
          <ul className="secenekler">
            {secenekler.map((s) => {
              const simdiki = suankiMi(y, s)
              return (
                <li key={`${s.u1}-${s.u2}`}>
                  <button disabled={kilitli || simdiki} onClick={() => degistir(y, s)}>
                    <b>{s.ucuslar}</b> {gunSaat(s.kalkis)} – {gunSaat(s.varis)}
                    <small>
                      {gecikme(y, s.varis)}, {s.aktarma_dk !== null ? `${sure(s.aktarma_dk)} aktarma` : 'aktarmasız'}
                      {s.gece_aktarma && ', geceyi aktarmada geçirir'}
                      {simdiki && ' · şu anki öneri'}
                    </small>
                  </button>
                </li>
              )
            })}
          </ul>
        )}
      </div>
      <div>
        <h4>Yolcuya mesaj</h4>
        {y.mesaj ? <p className="mesaj">{y.mesaj}</p> : <p className="alt">Asistan yazıyor…</p>}
        {y.hazir_metin && (
          <p className="alt">{y.mesaj_elendi ? 'Asistanın mesajı denetimden geçmedi, sistemin hazır metni kullanılıyor.' : 'Bu, sistemin hazır metni; asistan yazmadı.'}</p>
        )}
        {y.bildirim && (
          <p className={y.bildirim.durum === 'basarisiz' ? 'kirmizi' : 'alt'}>
            {y.bildirim.durum === 'bekliyor' && y.bildirim.deneme > 0 ? 'Takıldı, yeniden denenecek' : BILDIRIM[y.bildirim.durum]}
            {y.bildirim.hata && y.bildirim.durum !== 'gecersiz' && `: ${y.bildirim.hata}`}
            {y.bildirim.deneme > 1 && ` (${y.bildirim.deneme} deneme)`}
          </p>
        )}
      </div>
    </div>
  )
}
