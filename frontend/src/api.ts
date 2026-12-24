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

export type Secenek = { u1: number; u2: number | null; ucuslar: string; kalkis: string; varis: string; aktarma_dk: number | null; gece_aktarma: boolean }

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
  hazir_metin: boolean
  bildirim: { durum: 'bekliyor' | 'gonderildi' | 'basarisiz' | 'gecersiz'; deneme: number; hata: string | null } | null
  asistan: { gerekce: string; secilen: Yol | null } | null
  calisan_secti: boolean
  kalan_ucuslar: string | null
  kacan_aktarma: boolean
  tazminat_nedeni: string
  kod: { secilen: Yol | null; metin: string } | null
  elendi: boolean
  mesaj_elendi: boolean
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
  nedenler: string[]
  elendi: boolean
  asistan: { maddeler: string[]; gerekce: string; uyusuyor: boolean } | null
}

export type Plan = AksamaOzeti & {
  ozet: { yer_onerilen: number; koltuk_bulunamayan: number; tazminat_avro: number; incelenmesi_gereken: number }
  yolcular: Yolcu[]
  hak_gruplari: HakGrubu[]
  asistan: {
    calisiyor: boolean
    notlar: string[]
    ajanlar: { ad: AjanAdi; durum: AjanDurumu; sure_ms: number | null }[]
    duzeltilen: number
    elenen: { ajan: AjanAdi; neden: string; adet: number }[]
  }
  izler: Iz[]
  hazirlayan: string | null
  kural_kaynagi: string
  surum: number
  bildirim: {
    toplam: number
    gonderildi: number
    bekliyor: number
    yeniden_denenecek: number
    basarisiz: number
    gecersiz: number
    hazir_metin: number
  } | null
}

export type Rol = 'operator' | 'amir' | 'izleyici'
export type Kisi = { kullanici_id: number; ad: string; rol: Rol }
export const ROL: Record<Rol, string> = { operator: 'Operatör', amir: 'Amir', izleyici: 'İzleyici' }

export type AjanAdi = 'yerlestirme' | 'haklar' | 'mesaj'
export type AjanDurumu = 'bekliyor' | 'calisiyor' | 'duzeltiyor' | 'bitti' | 'tamam' | 'olmadi' | 'atlandi'

export type Iz = {
  olay: 'plan' | 'degisiklik' | 'onay' | 'red' | 'eskidi'
  kim: string | null
  zaman: string
  eski_yol: string | null
  yeni_yol: string | null
  ayrinti: string | null
  rezervasyon_id: number | null
  yolcu: string | null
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
  if (y.status === 401 && yol !== '/giris') dispatchEvent(new Event('oturum-bitti'))
  if (!y.ok) {
    const h = await y.json().catch(() => null)
    throw new ApiHatasi(typeof h?.detail === 'string' ? h.detail : 'Beklenmeyen bir hata oldu.', y.status)
  }
  return y.status === 204 ? (undefined as T) : y.json()
}

/** Uçuş numaraları her gün tekrar eder; aynı uçuş olması için kalkış da tutmalı. */
export const suankiMi = (y: Yolcu, s: Yol) =>
  s.ucuslar === y.yeni_ucuslar && !!y.yeni_kalkis && Date.parse(s.kalkis) === Date.parse(y.yeni_kalkis)

/** Yolcunun değişmeyen önceki uçuşu da yazılır: "HV113 + HV108" */
export const butunYol = (y: Yolcu) => [y.kalan_ucuslar, y.yeni_ucuslar].filter(Boolean).join(' + ')

/** Yolcu ilk planına göre ne kadar geç varır? */
export function gecikme(y: Yolcu, varis: string) {
  const dk = Math.round((Date.parse(varis) - Date.parse(y.planlanan_varis)) / 60000)
  return dk > 0 ? `${sure(dk)} geç` : 'zamanında'
}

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
