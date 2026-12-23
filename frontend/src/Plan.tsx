import { useCallback, useEffect, useState } from 'react'
import { api, ApiHatasi, avro, butunYol, DURUM, gunSaat, type HakGrubu, type Madde, NEDEN, type Plan, type Secenek, suankiMi, sure, type Yol, type Yolcu } from './api'

const IHTIYAC = { yok: '', hareket_kisitli: 'Hareket kısıtlı', yalniz_cocuk: 'Yalnız çocuk' }
const SAYFA = 25
type Suz = 'hepsi' | 'yersiz' | 'ozel' | 'tazminat'

export function PlanEkrani({ no, ad, degisti }: { no: number; ad: (k: string) => string; degisti: () => void }) {
  const [p, setP] = useState<Plan>()
  const [hata, setHata] = useState<ApiHatasi>()
  const [bekle, setBekle] = useState(false)
  const [kim, setKim] = useState(() => localStorage.getItem('kim') ?? '')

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
  useEffect(() => {
    if (!calisiyor) return
    const z = setInterval(yukle, 1500)
    return () => clearInterval(z)
  }, [calisiyor, yukle])

  async function gonder(yol: string, govde: object = {}) {
    setBekle(true)
    setHata(undefined)
    try {
      setP(await api<Plan>(`/aksamalar/${no}${yol}`, govde))
      degisti()
    } catch (h) {
      setHata(h as ApiHatasi)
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

  function karar(tur: 'onay' | 'red') {
    localStorage.setItem('kim', kim.trim())
    void gonder(`/${tur}`, { karar_veren: kim })
  }

  if (!p) return hata ? <p className="hata">{hata.message}</p> : <p className="alt">Plan açılıyor…</p>
  const taslak = p.durum === 'taslak'
  const bekleyen = (y: Yolcu) => !!y.asistan?.secilen && !suankiMi(y, y.asistan.secilen)
  const ozel = p.yolcular
    .filter((y) => y.ozel_ihtiyac !== 'yok' && y.durum)
    .sort((a, b) => Number(bekleyen(b)) - Number(bekleyen(a)))
  const oneriSayisi = ozel.filter(bekleyen).length
  const degistir = (y: Yolcu, s: Yol) => gonder(`/yolcular/${y.rezervasyon_id}`, { u1: s.u1, u2: s.u2 })

  return (
    <article className="plan">
      <div className="baslik">
        <div>
          <h2>
            {ad(p.nereden)} – {ad(p.nereye)}, {p.tur === 'iptal' ? 'iptal' : `${p.gecikme_dk} dakika gecikme`}
          </h2>
          <p className="alt">
            {p.ucus_no} · {gunSaat(p.kalkis)} · {NEDEN[p.neden]}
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
          {p.ozet.incelenmesi_gereken > 0 && <dd className="alt">{p.ozet.incelenmesi_gereken} yolcu incelenecek</dd>}
        </div>
      </dl>
      {p.yolcular.length === 0 && <p className="bilgi">Bu aksama kimseyi yerinden etmiyor: aktarmasını kaçıran ya da hakkı doğan yolcu yok.</p>}

      {calisiyor && (
        <p className="bilgi calisiyor" role="status">
          Asistan özel yolculara bakıyor, gerekçeleri ve mesajları yazıyor. Bitince onaylayabilirsin.
        </p>
      )}
      {!calisiyor && p.asistan.notlar.length > 0 && (
        <p className="bilgi">
          {p.asistan.notlar.join(' ')} Plan ve haklar tamam, yalnızca açıklamalar ve mesajlar eksik.{' '}
          {taslak && (
            <button className="baglanti" disabled={bekle} onClick={() => gonder('/asistan')}>
              Yeniden sor
            </button>
          )}
        </p>
      )}

      {ozel.length > 0 && (
        <section>
          <h3>Önce bunlara bak</h3>
          <ul className="ozeller">
            {ozel.map((y) => {
              const oneri = y.asistan?.secilen
              return (
              <li key={y.rezervasyon_id}>
                <div>
                  <b>{y.ad}</b> <span className="etiket">{IHTIYAC[y.ozel_ihtiyac]}</span>
                  <small>
                    {ad(y.nereden)} – {ad(y.nereye)} ·{' '}
                    {y.yeni_varis ? `${butunYol(y)}, ${gunSaat(y.yeni_varis)} varış` : 'yer bulunamadı'}
                  </small>
                  {y.asistan ? (
                    <p>{y.asistan.gerekce}</p>
                  ) : (
                    !calisiyor && <p className="alt">{y.calisan_secti ? 'Uçuşunu çalışan seçti.' : 'Asistan bu yolcu için bir şey yazmadı.'}</p>
                  )}
                </div>
                {taslak && oneri && bekleyen(y) && (
                  <button disabled={bekle || calisiyor} onClick={() => degistir(y, oneri)}>
                    {oneri.ucuslar} uçuşuna geçir
                    <small>
                      {gunSaat(oneri.kalkis)} kalkış, {gunSaat(oneri.varis)} varış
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
          <ul className="haklar">
            {p.hak_gruplari.map((g, i) => (
              <Hak key={i} g={g} calisiyor={!!calisiyor} />
            ))}
          </ul>
        </section>
      )}

      {p.yolcular.length > 0 && <Yolcular p={p} ad={ad} kilitli={!taslak || bekle || !!calisiyor} degistir={degistir} />}

      {(taslak || hata) && (
        <footer>
          {hata && (
            <p className="hata" role="alert">
              {hata.message}{' '}
              {taslak && hata.kod === 409 && !calisiyor && (
                <button className="baglanti" disabled={bekle} onClick={yenidenPlanla}>
                  Planı yeniden yap
                </button>
              )}
            </p>
          )}
          {taslak && (
            <>
              <label>
                Kararı veren
                <input value={kim} maxLength={80} placeholder="Adın" onChange={(e) => setKim(e.target.value)} />
              </label>
              <p className="alt">
                {oneriSayisi > 0 && <b>Asistanın {oneriSayisi} uçuş önerisi bekliyor. </b>}
                Reddedersen {p.tur === 'iptal' ? 'uçuş iptal kalır' : 'gecikme kayıtlı kalır'}, yolcuların yeri değişmez.
              </p>
              <button disabled={bekle || calisiyor || kim.trim().length < 2} onClick={() => karar('red')}>
                Reddet
              </button>
              <button className="ana" disabled={bekle || calisiyor || kim.trim().length < 2} onClick={() => karar('onay')}>
                {p.ozet.yer_onerilen > 0 ? `Onayla, ${p.ozet.yer_onerilen} yolcuyu geçir` : 'Onayla'}
              </button>
            </>
          )}
        </footer>
      )}
      {p.karar_veren && (
        <p className="alt">
          Kararı veren: {p.karar_veren}. Mesajlar gerçekten gönderilmez, yalnızca burada gösterilir.
        </p>
      )}
    </article>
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
        {g.asistan ? <p>{!g.asistan.uyusuyor && <b>Asistana göre: </b>}{g.asistan.gerekce}</p> : calisiyor && <p className="alt">Gerekçe yazılıyor…</p>}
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

function Yolcular({ p, ad, kilitli, degistir }: {
  p: Plan
  ad: (k: string) => string
  kilitli: boolean
  degistir: (y: Yolcu, s: Yol) => Promise<void>
}) {
  const [suz, setSuz] = useState<Suz>('hepsi')
  const [adet, setAdet] = useState(SAYFA)
  const [acik, setAcik] = useState<number>()
  const suzgecler: Record<Suz, [string, (y: Yolcu) => boolean]> = {
    hepsi: ['Hepsi', () => true],
    yersiz: ['Yer bulunamayan', (y) => y.durum === 'koltuk_yok'],
    ozel: ['Özel ihtiyaçlı', (y) => y.ozel_ihtiyac !== 'yok'],
    tazminat: ['Tazminat alan', (y) => !!y.tazminat_avro],
  }
  const liste = p.yolcular.filter(suzgecler[suz][1])
  return (
    <section>
      <h3>Yolcular</h3>
      <div className="suzgecler">
        {Object.entries(suzgecler).map(([k, [etiket, f]]) => (
          <button key={k} aria-pressed={suz === k} onClick={() => { setSuz(k as Suz); setAdet(SAYFA) }}>
            {etiket} <small>{p.yolcular.filter(f).length}</small>
          </button>
        ))}
      </div>
      <ul className="yolcular">
        {liste.slice(0, adet).map((y) => (
          <li key={y.rezervasyon_id}>
            <button className="satir" aria-expanded={acik === y.rezervasyon_id} onClick={() => setAcik(acik === y.rezervasyon_id ? undefined : y.rezervasyon_id)}>
              <span>
                <b>{y.ad}</b>
                {y.ozel_ihtiyac !== 'yok' && <span className="etiket">{IHTIYAC[y.ozel_ihtiyac]}</span>}
                <small>
                  {ad(y.nereden)} – {ad(y.nereye)}
                </small>
              </span>
              <span>
                {y.durum === 'koltuk_yok' ? <b className="kirmizi">Yer bulunamadı</b> : (y.yeni_ucuslar ? butunYol(y) : 'Kendi uçuşunda')}
                <small>
                  {y.yeni_varis && `${gunSaat(y.yeni_varis)} varış, `}
                  {y.gec_varis_dk !== null && `${sure(y.gec_varis_dk)} geç`}
                </small>
              </span>
              <span className="para">{y.tazminat_avro === null ? 'Belirsiz' : y.tazminat_avro ? avro(y.tazminat_avro) : '–'}</span>
            </button>
            {acik === y.rezervasyon_id && <Ayrinti p={p} y={y} kilitli={kilitli} degistir={degistir} />}
          </li>
        ))}
      </ul>
      {liste.length > adet && (
        <button onClick={() => setAdet(adet + 100)}>Kalan {liste.length - adet} yolcuyu göster</button>
      )}
      {liste.length === 0 && <p className="alt">Bu durumda yolcu yok.</p>}
    </section>
  )
}

function Ayrinti({ p, y, kilitli, degistir }: { p: Plan; y: Yolcu; kilitli: boolean; degistir: (y: Yolcu, s: Yol) => Promise<void> }) {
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
        <h4>Verilecekler</h4>
        {verilecek.length ? <ul>{verilecek.map((v) => <li key={String(v)}>{v}</li>)}</ul> : <p className="alt">Ek bir hizmet yok.</p>}
        {p.durum === 'taslak' && y.durum && !secenekler && (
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
        {secenekler && (
          <ul className="secenekler">
            {secenekler.map((s) => {
              const simdiki = suankiMi(y, s)
              return (
                <li key={`${s.u1}-${s.u2}`}>
                  <button disabled={kilitli || simdiki} onClick={() => degistir(y, s)}>
                    <b>{s.ucuslar}</b> {gunSaat(s.kalkis)} – {gunSaat(s.varis)}
                    <small>{simdiki ? 'şu anki öneri' : s.aktarma_dk !== null ? `${sure(s.aktarma_dk)} aktarma` : 'aktarmasız'}</small>
                  </button>
                </li>
              )
            })}
          </ul>
        )}
      </div>
      <div>
        <h4>Yolcuya mesaj</h4>
        {y.mesaj ? <p className="mesaj">{y.mesaj}</p> : <p className="alt">Asistan bu yolcu için mesaj yazmadı.</p>}
      </div>
    </div>
  )
}
