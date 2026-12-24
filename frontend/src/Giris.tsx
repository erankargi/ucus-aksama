import { useState } from 'react'
import { api, type Kisi } from './api'

export function Giris({ girdi }: { girdi: (k: Kisi) => void }) {
  const [ad, setAd] = useState('')
  const [sifre, setSifre] = useState('')
  const [bekle, setBekle] = useState(false)
  const [hata, setHata] = useState('')

  async function gonder(e: React.FormEvent) {
    e.preventDefault()
    setBekle(true)
    setHata('')
    try {
      girdi(await api<Kisi>('/giris', { kullanici_adi: ad, sifre }))
    } catch (h) {
      setHata((h as Error).message)
      setSifre('')
      setBekle(false)
    }
  }

  return (
    <form className="giris" onSubmit={gonder}>
      <div>
        <h1>Uçuş aksama sistemi</h1>
        <p className="alt">Hayalî bir havayolu, uydurma yolcular</p>
      </div>
      <label className="alan">
        Kullanıcı adı
        <input value={ad} onChange={(e) => setAd(e.target.value)} autoComplete="username" autoCapitalize="none" maxLength={40} required autoFocus />
      </label>
      <label className="alan">
        Şifre
        <input type="password" value={sifre} onChange={(e) => setSifre(e.target.value)} autoComplete="current-password" maxLength={200} required />
      </label>
      {hata && (
        <p className="hata" role="alert">
          {hata}
        </p>
      )}
      <button className="ana" disabled={bekle}>
        {bekle ? 'Giriliyor…' : 'Gir'}
      </button>
      <p className="alt">
        Deneme hesapları: <b>operator</b> plan hazırlar, <b>amir</b> onaylar, <b>izleyici</b> yalnızca bakar. Şifreleri README’de yazıyor.
      </p>
    </form>
  )
}
