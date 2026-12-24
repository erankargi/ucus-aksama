import { useCallback, useEffect, useState } from 'react'
import { type AksamaOzeti, api, DURUM, gunAdi, type Kisi, NEDEN, type Neden, type Plan, ROL, saat, type Tur, type Ucus } from './api'
import { Giris } from './Giris'
import { PlanEkrani } from './Plan'

type Secim = { tur: 'plan' | 'ucus'; no: number } | null

function adresten(): Secim {
  const m = location.hash.match(/^#\/(plan|ucus)\/(\d+)$/)
  return m ? { tur: m[1] as 'plan' | 'ucus', no: Number(m[2]) } : null
}

export function App() {
  const [kisi, setKisi] = useState<Kisi | null>()  // undefined: henüz bilinmiyor
  useEffect(() => {
    const bitti = () => setKisi(null)
    addEventListener('oturum-bitti', bitti)
    api<Kisi>('/ben').then(setKisi, () => setKisi(null))
    return () => removeEventListener('oturum-bitti', bitti)
  }, [])
  if (kisi === undefined) return null
  if (!kisi) return <Giris girdi={setKisi} />
  return <Uygulama key={kisi.kullanici_id} kisi={kisi} cikti={() => setKisi(null)} />
}

function Uygulama({ kisi, cikti }: { kisi: Kisi; cikti: () => void }) {
  const [gunler, setGunler] = useState<string[]>([])
  const [gun, setGun] = useState('')
  const [sehir, setSehir] = useState<Record<string, string>>({})
  const [ucuslar, setUcuslar] = useState<Ucus[]>([])
  const [planlar, setPlanlar] = useState<AksamaOzeti[]>([])
  const [sekme, setSekme] = useState<'ucuslar' | 'planlar'>(kisi.rol === 'operator' ? 'ucuslar' : 'planlar')
  const [ara, setAra] = useState('')
  const [secim, setSecim] = useState<Secim>(adresten)
  const [hata, setHata] = useState('')

  // Oturum sunucuda kapanmadıysa giriş ekranı gösterilmez; yoksa sonraki kişi sayfayı yenileyip bu hesaba girerdi
  const cik = () => api('/cikis', {}).then(cikti, (h: Error) => setHata(`Çıkılamadı. ${h.message}`))

  useEffect(() => {
    const dinle = () => setSecim(adresten())
    addEventListener('hashchange', dinle)
    return () => removeEventListener('hashchange', dinle)
  }, [])

  useEffect(() => {
    Promise.all([api<string[]>('/gunler'), api<Record<string, string>>('/havalimanlari')])
      .then(([g, s]) => {
        setGunler(g)
        setSehir(s)
        setGun((eski) => eski || g[0] || '')
      })
      .catch((h: Error) => setHata(h.message))
  }, [])

  const yenile = useCallback(() => {
    if (!gun) return
    Promise.all([api<Ucus[]>(`/ucuslar?gun=${gun}`), api<AksamaOzeti[]>('/aksamalar')])
      .then(([u, p]) => {
        setUcuslar(u)
        setPlanlar(p)
        setHata('')
      })
      .catch((h: Error) => setHata(h.message))
  }, [gun])
  useEffect(yenile, [yenile])
  useEffect(() => {  // başkasının hazırladığı ya da onayladığı plan da görünsün
    const z = setInterval(yenile, 10_000)
    return () => clearInterval(z)
  }, [yenile])

  const ad = (kod: string) => sehir[kod] ?? kod
  const aranan = ara.trim().toLocaleLowerCase('tr')
  const uyan = <T extends { ucus_no: string; nereden: string; nereye: string }>(liste: T[]) =>
    liste.filter((u) => `${u.ucus_no} ${ad(u.nereden)} ${ad(u.nereye)}`.toLocaleLowerCase('tr').includes(aranan))
  const seciliUcus = secim?.tur === 'ucus' ? ucuslar.find((u) => u.ucus_id === secim.no) : undefined
  const bekleyen = planlar.filter((p) => p.durum === 'taslak').length

  return (
    <div className={'sayfa' + (secim ? ' secili' : '')}>
      <aside>
        <header>
          <h1>Uçuş aksama sistemi</h1>
          <p>Hayalî bir havayolu, uydurma yolcular</p>
          <p className="kisi">
            <span>
              {kisi.ad} · {ROL[kisi.rol]}
            </span>
            <button className="baglanti" onClick={() => void cik()}>
              Çık
            </button>
          </p>
        </header>
        <div className="sekmeler" role="tablist">
          <button role="tab" aria-selected={sekme === 'ucuslar'} onClick={() => setSekme('ucuslar')}>
            Uçuşlar
          </button>
          <button role="tab" aria-selected={sekme === 'planlar'} onClick={() => setSekme('planlar')}>
            Planlar{bekleyen > 0 && <span className="sayi" title="Onay bekleyen plan">{bekleyen}</span>}
          </button>
        </div>
        <div className="suzgec">
          {sekme === 'ucuslar' && (
            <select aria-label="Gün" value={gun} onChange={(e) => setGun(e.target.value)}>
              {gunler.map((g) => (
                <option key={g} value={g}>
                  {gunAdi(g)}
                </option>
              ))}
            </select>
          )}
          <input type="search" aria-label="Uçuş ara" placeholder="Uçuş ya da şehir ara" value={ara} onChange={(e) => setAra(e.target.value)} />
        </div>
        {hata && <p className="hata">{hata}</p>}
        <ul className="liste">
          {sekme === 'ucuslar'
            ? uyan(ucuslar).map((u) => (
                <li key={u.ucus_id}>
                  <a href={`#/ucus/${u.ucus_id}`} aria-current={secim?.tur === 'ucus' && secim.no === u.ucus_id}>
                    <b className="saat">{saat(u.kalkis)}</b>
                    <span>
                      {ad(u.nereden)} – {ad(u.nereye)}
                      <small>
                        {u.ucus_no} · {u.dolu}/{u.koltuk} dolu
                      </small>
                    </span>
                    {u.durum === 'iptal' ? <em className="kirmizi">İptal</em> : u.gecikme_dk > 0 && <em className="sari">+{u.gecikme_dk} dk</em>}
                  </a>
                </li>
              ))
            : uyan(planlar).map((p) => (
                <li key={p.aksama_id}>
                  <a href={`#/plan/${p.aksama_id}`} aria-current={secim?.tur === 'plan' && secim.no === p.aksama_id}>
                    <b className="saat">{p.ucus_no}</b>
                    <span>
                      {ad(p.nereden)} – {ad(p.nereye)}
                      <small>
                        {p.tur === 'iptal' ? 'İptal' : `${p.gecikme_dk} dk gecikme`} · {NEDEN[p.neden]}
                      </small>
                    </span>
                    <em className={'d-' + p.durum}>{DURUM[p.durum]}</em>
                  </a>
                </li>
              ))}
        </ul>
        {!hata && (sekme === 'ucuslar' ? uyan(ucuslar) : uyan(planlar)).length === 0 && (
          <p className="bos">{aranan ? 'Aramana uyan bir şey yok.' : sekme === 'planlar' ? 'Henüz plan yok.' : 'Bu gün uçuş yok.'}</p>
        )}
      </aside>
      <main>
        {secim && (
          <a className="geri" href="#/">
            ← Uçuşlar
          </a>
        )}
        {secim?.tur === 'plan' ? (
          <PlanEkrani key={secim.no} no={secim.no} ad={ad} rol={kisi.rol} degisti={yenile} />
        ) : seciliUcus && kisi.rol === 'operator' ? (
          <AksamaFormu key={seciliUcus.ucus_id} ucus={seciliUcus} ad={ad} bitti={yenile} />
        ) : (
          <div className="karsilama">
            {kisi.rol === 'operator' ? (
              <>
                <h2>Aksayan uçuşu seç</h2>
                <p>Gecikmeyi ya da iptali gir. Sistem etkilenen yolculara yer arar, haklarını hesaplar ve bir plan hazırlar. Amir onaylamadan hiçbir yolcunun koltuğu değişmez.</p>
              </>
            ) : (
              <>
                <h2>Planlar sekmesinden bir plan aç</h2>
                <p>{kisi.rol === 'amir' ? 'Operatörün hazırladığı planları inceler, onaylar ya da reddedersin.' : 'Planları yalnızca görüntüleyebilirsin.'} Gecikme ve iptali operatör girer.</p>
              </>
            )}
          </div>
        )}
      </main>
    </div>
  )
}

function AksamaFormu({ ucus, ad, bitti }: { ucus: Ucus; ad: (k: string) => string; bitti: () => void }) {
  const [tur, setTur] = useState<Tur>(ucus.durum === 'iptal' ? 'iptal' : 'gecikme')
  const [dakika, setDakika] = useState('')
  const [neden, setNeden] = useState<Neden>('teknik')
  const [bekle, setBekle] = useState(false)
  const [hata, setHata] = useState('')
  const dk = Number(dakika)
  const gecerli = tur === 'iptal' || (Number.isInteger(dk) && dk >= 1 && dk <= 2880)

  async function gonder(e: React.FormEvent) {
    e.preventDefault()
    setBekle(true)
    setHata('')
    try {
      const p = await api<Plan>('/aksamalar', { ucus_id: ucus.ucus_id, tur, neden, gecikme_dk: tur === 'gecikme' ? dk : null })
      bitti()
      location.hash = `#/plan/${p.aksama_id}`
    } catch (h) {
      setHata((h as Error).message)
      setBekle(false)
    }
  }

  return (
    <form className="aksama" onSubmit={gonder}>
      <h2>
        {ad(ucus.nereden)} – {ad(ucus.nereye)}
      </h2>
      <p className="alt">
        {ucus.ucus_no} · {saat(ucus.kalkis)} kalkış, {saat(ucus.varis)} varış · {ucus.dolu} yolcu
      </p>
      <fieldset>
        <legend>Ne oldu?</legend>
        <div className="secmeli">
          {(['gecikme', 'iptal'] as const).map((t) => (
            <label key={t}>
              <input type="radio" name="tur" checked={tur === t} disabled={ucus.durum === 'iptal' && t === 'gecikme'} onChange={() => setTur(t)} />
              {t === 'gecikme' ? 'Gecikecek' : 'İptal edildi'}
            </label>
          ))}
        </div>
      </fieldset>
      {tur === 'gecikme' && (
        <label className="alan">
          Kaç dakika?
          <span className="dakika">
            <input inputMode="numeric" value={dakika} onChange={(e) => setDakika(e.target.value.replace(/\D/g, ''))} autoFocus />
            {[30, 60, 90, 180].map((d) => (
              <button type="button" key={d} onClick={() => setDakika(String(d))}>
                {d}
              </button>
            ))}
          </span>
        </label>
      )}
      <label className="alan">
        Neden?
        <select value={neden} onChange={(e) => setNeden(e.target.value as Neden)}>
          {Object.entries(NEDEN).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
        <small>Tazminat hakkı nedene göre değişir.</small>
      </label>
      {hata && <p className="hata">{hata}</p>}
      <button className="ana" disabled={!gecerli || bekle}>
        {bekle ? 'Plan hazırlanıyor…' : 'Planı hazırla'}
      </button>
    </form>
  )
}
