export type Tur = 'iptal' | 'gecikme'
export type Neden = 'teknik' | 'operasyonel' | 'hava' | 'grev' | 'guvenlik'

export type Ucus = {
  ucus_id: number
  ucus_no: string
  nereden: string
  nereye: string
  kalkis: string
  varis: string
  tahmini_kalkis: string
  gecikme_dk: number
  durum: 'planli' | 'iptal'
  koltuk: number
  dolu: number
}

export type AksamaOzeti = {
  aksama_id: number
  ucus_id: number
  ucus_no: string
  nereden: string
  nereye: string
  kalkis: string
  tur: Tur
  gecikme_dk: number | null
  neden: Neden
  durum: 'taslak' | 'onaylandi' | 'reddedildi' | 'eskidi'
  karar_veren: string | null
}

export type Secenek = { u1: number; u2: number | null; ucuslar: string; kalkis: string; varis: string; aktarma_dk: number | null }

export type Yol = Pick<Secenek, 'u1' | 'u2' | 'ucuslar' | 'kalkis' | 'varis'>

export type Yolcu = {
  rezervasyon_id: number
  ad: string
  ozel_ihtiyac: 'yok' | 'hareket_kisitli' | 'yalniz_cocuk'
  nereden: string
  nereye: string
  planlanan_varis: string
  durum: 'oneri' | 'koltuk_yok' | 'uygulandi' | null
  yeni_ucuslar: string | null
  yeni_kalkis: string | null
  yeni_varis: string | null
  gec_varis_dk: number | null
  tazminat_avro: number | null
  indirimli_avro: number | null
  tazminat_madde: string | null
  hizmet_madde: string
  ikram: string | null
  konaklama: boolean
  iade: boolean
  incelenmeli: boolean
  mesaj: string | null
  asistan: { gerekce: string; secilen: Yol | null } | null
  calisan_secti: boolean
  kalan_ucuslar: string | null
}

export type HakGrubu = {
  yolcu_sayisi: number
  gec_varis_dk: [number, number] | null
  tazminat_avro: number | null
  tazminat_madde: string | null
  hizmet_madde: string
  iade: boolean
  incelenmeli: boolean
  yeri_degisen: boolean
  asistan: { maddeler: string[]; gerekce: string; uyusuyor: boolean } | null
}

export type Plan = AksamaOzeti & {
  ozet: { yer_onerilen: number; koltuk_bulunamayan: number; tazminat_avro: number; incelenmesi_gereken: number }
  yolcular: Yolcu[]
  hak_gruplari: HakGrubu[]
  asistan: { calisiyor: boolean; notlar: string[] }
}

export type Madde = { madde: string; baslik: string; metin: string }

export class ApiHatasi extends Error {
  kod: number
  constructor(mesaj: string, kod: number) {
    super(mesaj)
    this.kod = kod
  }
}

export async function api<T>(yol: string, govde?: unknown): Promise<T> {
  let y: Response
  try {
    y = await fetch('/api' + yol, govde === undefined ? undefined : {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(govde),
    })
  } catch {
    throw new ApiHatasi('Sunucuya ulaşılamadı. basla.sh çalışıyor mu?', 0)
  }
  if (!y.ok) {
    const h = await y.json().catch(() => null)
    throw new ApiHatasi(typeof h?.detail === 'string' ? h.detail : 'Beklenmeyen bir hata oldu.', y.status)
  }
  return y.json()
}

/** Uçuş numaraları her gün tekrar eder; aynı uçuş olması için kalkış da tutmalı. */
export const suankiMi = (y: Yolcu, s: Yol) =>
  s.ucuslar === y.yeni_ucuslar && !!y.yeni_kalkis && Date.parse(s.kalkis) === Date.parse(y.yeni_kalkis)

/** Yolcunun değişmeyen önceki uçuşu da yazılır: "HV113 + HV108" */
export const butunYol = (y: Yolcu) => [y.kalan_ucuslar, y.yeni_ucuslar].filter(Boolean).join(' + ')

const TR = 'Europe/Istanbul'
export const saat = (z: string) => new Date(z).toLocaleTimeString('tr-TR', { timeZone: TR, hour: '2-digit', minute: '2-digit' })
export const gunSaat = (z: string) =>
  new Date(z).toLocaleString('tr-TR', { timeZone: TR, day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
export const gunAdi = (g: string) =>
  new Date(g + 'T12:00:00Z').toLocaleDateString('tr-TR', { day: 'numeric', month: 'long', weekday: 'long' })
export const avro = (n: number) => n.toLocaleString('tr-TR') + ' €'
export function sure(dk: number) {
  const s = Math.floor(dk / 60)
  const d = dk % 60
  return [s && `${s} sa`, (d || !s) && `${d} dk`].filter(Boolean).join(' ')
}

export const NEDEN: Record<Neden, string> = {
  teknik: 'Teknik arıza',
  operasyonel: 'Operasyonel',
  hava: 'Kötü hava',
  grev: 'Grev',
  guvenlik: 'Güvenlik',
}
export const DURUM: Record<AksamaOzeti['durum'], string> = {
  taslak: 'Onay bekliyor',
  onaylandi: 'Onaylandı',
  reddedildi: 'Reddedildi',
  eskidi: 'Yenisi yapıldı',
}
