# Uçuş aksama sistemi

Hayalî bir havayolunda uçuş gecikince ya da iptal olunca yolcuları yeni uçuşlara yerleştiren, haklarını hesaplayan ve amir onaylayınca uygulayan sistem.

![Plan ekranı](belgeler/ekran.png)

[Demo videosu](belgeler/demo.mp4): operatör geciken uçuşu girer, amir planı inceleyip onaylar. [Çalıştırma](#çalıştırma) adımları aşağıda.

**Kullanılanlar:** Oracle 26ai Free (PL/SQL, vektör araması, zamanlayıcı), Python, FastAPI, LangGraph, MCP, Gemini, React, TypeScript, Docker.

## Nasıl çalışır?
```mermaid
flowchart TD
    E["Operatör<br/>React ekranı"] -->|"uçuş gecikti ya da iptal"| A["API<br/>FastAPI"]
    A --> O[("Oracle, PL/SQL<br/>koltuk, hak, tazminat")]
    O -->|"plan hazır"| K["Kod, özel ihtiyaçlı<br/>yolcuların hepsine bakar"]
    K --> AJ
    subgraph AJ["Üç ajan aynı anda"]
        direction LR
        Y["Özel yolcular"] ~~~ H["Yönetmelik"] ~~~ M["Yolcu mesajları"]
    end
    AJ --> D["Denetim kodu"]
    D -->|"hatalıysa bir kez düzelttirir"| AJ
    D --> C["Amir karar verir"]
    C -->|"onay"| U["Ya hepsi yeni uçuşa geçer<br/>ya hiçbiri"]
    C -->|"red"| R["Yolcuların yeri değişmez"]
    U --> I[("Denetim izi, silinemez")]
    R --> I
    U --> B["Bildirim kuyruğu<br/>takılan mesaj yeniden denenir"]
```

1. Operatör bir uçuşu iptal eder ya da kaç dakika gecikeceğini ve nedenini girer.
2. Sistem yerinden olan yolcuları bulur, her birine en erken varan uçuşu arar. Hareket kısıtlı yolcular ve tek başına uçan çocuklar önce yerleşir. Gecikmede aktarmasına yetişen yolcuya dokunulmaz.
3. Her yolcunun hakkını yönetmelik maddesiyle birlikte yazar.
4. Kod, özel ihtiyaçlı yolcuların hepsine bakar: geceyi aktarmada mı geçiriyor, hareket kısıtlının aktarması 90 dakikadan kısa mı, aynı gün varan daha uygun uçuş var mı?
5. Üç ajan aynı anda çalışır: biri özel ihtiyaçlı yolcuların uçuşunu değerlendirir (bir planda en çok 8 yolcu, kodun sorun bulduğu öne geçer), biri hakların dayanağını yönetmelikte arar, biri yolcu mesajlarını yazar.
6. Operatör isterse bir yolcunun uçuşunu değiştirir. Planı amir onaylar ya da reddeder. Onaylanana kadar hiçbir koltuk değişmez. Onaylanan plan ya tamamen uygulanır ya da hiç uygulanmaz. Reddedilirse iptal ya da gecikme kayıtlı kalır, yolcuların yeri değişmez.
7. Onayla birlikte yolcu mesajları kuyruğa girer. Gönderim simülasyondur, gerçek yolcuya mesaj gitmez.

## Hesabı kod yapar, yapay zekâ açıklar
- Koltuk ve tazminat Oracle'da, PL/SQL ile hesaplanır. Ajanlar bunları değiştiremez.
- Yerleştirme ajanı yalnızca sistemin bulduğu uçuşlardan birini önerebilir. Kod aynı gün varan daha uygun bir uçuş bulduysa ajan onu atlayamaz.
- Haklar ajanı yalnızca aramada gördüğü maddeyi yazabilir. Kodun dayandığı maddeyi bulamazsa ya da sonuca katılmazsa ekranda "Asistan farklı düşünüyor" yazar.
- Mesaj ajanı rakam yazamaz, `{yeni_kalkış}` gibi boşluklar bırakır; boşlukları kod doldurur. Yolcu adları Gemini'ye gönderilmez.
- Özel ihtiyaçlı yolcu ilk plandan 5 saat ya da daha geç varacaksa ajan bunu yazmak zorundadır.
- Denetimden geçmeyen cevap bir kez düzelttirilir, yine geçmezse gösterilmez. Ekranda kaç cevabın geri çevrildiği, gösterilmeyenlerin nedeniyle birlikte yazar.
- Aktarma uçuşu değişen yolcuya, geciken uçuşa yine bineceğini ajan değil kod yazar. Yanlış anlaşılırsa yolcu uçağını kaçırır.
- Gemini kapalıysa plan, haklar ve onay yine çalışır, yolculara sistemin hazır metni gider. Açıksa onay, ajanlar işini bitirince verilir: 148 yolculu bir iptalde 7 saniye sürdü, aynı anda üç plan açılınca ücretsiz sınır yüzünden bir dakikayı buldu.

## Giriş, roller ve denetim izi
| Rol | Ne yapabilir? |
|---|---|
| Operatör | Aksamayı girer, planı hazırlar, yolcunun uçuşunu değiştirir |
| Amir | Planı onaylar ya da reddeder |
| İzleyici | Yalnızca bakar |

- **Hazırlayan onaylayamaz.** Rolü sonradan değişse bile kimse kendi hazırladığı ya da değiştirdiği planı onaylayamaz.
- **Amir gördüğünü onaylar.** Plan o bakarken değiştiyse onay geçmez, yeni hâli gösterilir.
- **Yetki iki yerde denetlenir:** API'de ve Oracle paketinde. API'deki bir hata tek başına yetkisiz onaya yol açmaz.
- **Şifre ve oturum:** Şifrenin scrypt özeti, oturum anahtarının SHA-256 özeti saklanır. Beş yanlış denemeden sonra hesap beş dakika kilitlenir. Oturum sekiz saat sürer.
- **Denetim izi:** Planın hazırlanması, elle yapılan her uçuş değişikliği, onay ve red kişiyle birlikte yazılır. Tablo Oracle'ın `IMMUTABLE` türündedir, satırları değiştirilemez ve silinemez. Kayıt kararla aynı işlemde yazılır, biri olmadan öteki olmaz. Testler şemayı baştan kurabilsin diye tablonun tamamı kaldırılabilir.

## Kural sürümleri
Tazminat tutarları ve gecikme sınırı kodda değil, yürürlük tarihiyle birlikte bir tabloda durur. Plan, uçuş günü geçerli olan kuralla hesaplanır ve hangi kuralı kullandığını saklar.

| Yürürlük | Kaynak | Gecikmede tazminat |
|---|---|---|
| 1 Ocak 2012 | 3.12.2011 tarihli ve 28131 sayılı Resmî Gazete | Yok |
| 10 Aralık 2024 | 10.12.2024 tarihli ve 32748 sayılı Resmî Gazete | 3 saat ve üstünde var |

İkisinde de avro tutarları aynı. Haber verme süreleri ve mesafe sınırları hâlâ kodda. Yönetmelik araması yalnızca güncel metinde yapılır.

## Bildirim kuyruğu
Mesajlar onayla aynı işlemde kuyruğa yazılır: onay geri alınırsa mesaj da olmaz, onaydan sonra program kapanırsa mesaj kaybolmaz. Arka plandaki işçi mesajları birer birer gönderir. Geçici hatada 5, 20 ve 60 saniye bekleyip yeniden dener. Adres geçersizse ya da dört deneme de tutmazsa "gönderilemedi" yazar, operatör ya da amir yeniden kuyruğa alabilir. Yolcunun planı yeniden değişirse eski planın gitmemiş mesajı artık gönderilmez.

Gönderen servis sahtedir ve bazı hataları bilerek üretir. Gerçek serviste mesaj numarası, aynı mesajın iki kez iletilmesini önlemek için kullanılır.

## Yönetmelikte arama
Yönetmelik 70 fıkraya bölündü. Soruya anlamca en yakın beş fıkra Oracle'ın vektör aramasıyla bulunur, ajana bu fıkraların maddeleri bütün hâlinde verilir. Çünkü bir kural ile istisnası ayrı fıkralarda olabiliyor.

| Soru takımı | Doğru fıkra ilk beşte | Doğru fıkranın maddesi getirildi |
|---|---|---|
| Aramayı ayarlarken kullanılan 24 soru | 23 | 24 |
| Arama ayarlandıktan sonra yazılan 14 soru | 12 | 13 |

Sorular, doğru cevapları ve sonuç `olcum/` klasöründe. Bazı soruların birden çok doğru fıkrası var, biri yeterli sayıldı. Soruları burada ajan değil, ölçüm betiği sorar.

## Ajanların ölçümü
11 iptal ve gecikme senaryosu gerçek Gemini ile çalıştırıldı (`gemini-3.5-flash-lite`, 24 Aralık 2026).

| Ne ölçüldü? | Sonuç |
|---|---|
| Kod, özel ihtiyaçlı yolculara baktı | 51 yolcunun 51'i |
| Haklar ajanı, denetimden geçen açıklama yazdı | 28 yolcu grubunun 28'i |
| Haklar ajanı, kodla aynı maddeye ve sonuca vardı | 28 yolcu grubunun 26'sı |
| Mesaj ajanı, denetimden geçen mesaj yazdı | 28 yolcu grubunun 28'i |
| Yerleştirme ajanı, denetimden geçen cevap verdi | sorulan 48 yolcunun 46'sı |

- **Uyuşmayan iki hak grubu:** Birinde ajan kötü hava gecikmesini iptal maddesine (6/4) dayandırdı. Ötekinde doğru maddeyi buldu ama sonuca "uygun değil" dedi. İkisinde de ekranda "Asistan farklı düşünüyor" yazar.
- **Daha uygun uçuş:** İki yolcu geceyi havalimanında geçirecekti, oysa aynı gün varan ve geceyi geçirtmeyen uçuş vardı. Kod ikisini de buldu. Ajan bu ölçümde ikisini, bir öncekinde yalnızca birini buldu; bu yüzden iş ajana bırakılmıyor.
- **Cevabı gösterilmeyen iki yolcu:** New York'a 17 saat 15 dakika geç varacaklarını ajan iki denemede de yazmadı. Ekranda kodun kontrolü görünür.
- **Madde nasıl karşılaştırılıyor?** Kod bent de yazdıysa (6/2-3 gibi) ajanın bendi aynı olmalı, yazmadıysa fıkraya (6/2) bakılır.
- **Denetimden geçmek** kurallara uymak demektir, metnin kusursuz olduğunu göstermez.
- **Sonuç her seferinde biraz değişiyor.** Kodun önceki hâlleriyle yapılan ölçümlerde uyuşan grup sayısı 25 ile 28 arasında değişti.
- Tazminatı ve koltuğu ajan belirlemediği için bu hatalar yolcunun hakkını değiştirmez.

Senaryolar `olcum/olc.py` içinde. Kabul edilen cevaplar ve geri çevrilenlerin nedeni `olcum/okunacak.md` içinde.

## Nasıl test edildi?
`scripts/kontrol.sh` 243 testi gerçek Oracle'da çalıştırır. Ajanların yerine sahte bir model geçer ve bilerek yanlış cevap da verir.

- **Hesap:** Aynı kurallar Python'da ayrıca yazıldı. 60 rastgele senaryoda PL/SQL ile sonuçları birebir aynı.
- **Aynı koltuğu isteyenler:** 20 bağlantı aynı anda 100 koltuk için 200 istek gönderiyor, bu 20 kez yineleniyor. Her seferinde 100 koltuk veriliyor, hiçbiri iki kişiye gitmiyor.
- **Bu testin bulduğu hata:** `SKIP LOCKED`, veri bloğu dolunca kilitsiz boş koltuğu da atlıyordu. Bir denemede 100 koltuğun 30'u verildi. Artık boş koltuk varken "dolu" denmiyor, kısa aralıklarla yeniden deneniyor.
- **İki plan aynı son koltuklara kalırsa:** Biri tamamen uygulanıyor, öteki hiç uygulanmıyor.
- **Çift tıklama:** Aynı planın onayı aynı anda beş kez geliyor. Biri uygulanıyor, ötekiler reddediliyor, denetim izine tek onay düşüyor.
- **Denetim izi:** Kayıtlar değiştirilmeye ve silinmeye çalışılıyor, Oracle ikisini de reddediyor.
- **Yetki:** API'nin her ucu üç rolle ve girişsiz deneniyor. Yeni bir uç bu listeye eklenmezse test duruyor. Paket doğrudan çağrıldığında da rol soruluyor.
- **Şifre denemek:** Aynı anda 12 yanlış deneme geliyor, yalnızca 5'inde şifreye bakılıyor.
- **Yarıda kalan onay:** Onay sırasında bağlantı kopuyor ya da program kapanıyor. Plan ne kilitleniyor ne de açılışta kendiliğinden onaylanıyor, yeniden amire soruluyor.
- **Bildirim:** Dört işçi aynı kuyruğu boşaltıyor, hiçbir mesaj iki kez alınmıyor. Kuyruğa yazılamazsa onay da geri alınıyor.
- **Yapay zekâ kapalıyken:** Anahtar olmadan 155 yolculu bir iptal denendi (24 Aralık 2026). Plan 0,2 saniyede çıktı, özel yolculara kod baktı, onay tamamlandı. Yalnızca ajanların açıklamaları eksik kaldı.

## Veri ambarı
Raporlar günlük tablolara değil, ayrı özet tablolara bakar. Oracle'ın zamanlayıcısı her gece 02.00'de yeni ve değişen aksamaları aktarır; o saatte kapalıysa açılınca aktarır. Aktarım yinelenirse kayıtlar iki kez sayılmaz. Aynı uçuş iki kez gecikirse yolcunun tazminatı bir kez toplanır.

Dört SQL raporu var: en çok aksayan hatlar, tazminat maliyeti, kurtarılan aktarmalar, bekleme süreleri. Testler sonuçları asıl tablolardan ayrıca hesaplayıp karşılaştırır.

```bash
bash scripts/rapor.sh ornek    # ilk denemede bu: uydurma 60 aksamayla örnek çıktı
bash scripts/rapor.sh          # uygulamanın son aktarılan verisiyle
bash scripts/rapor.sh aktar    # geceyi beklemeden aktarır
```

## Claude'dan soru sorma (MCP)
MCP, yapay zekâ araçlarının bir sisteme bağlanmasını sağlayan ortak standarttır. Claude Code bu klasörde açılınca sunucuyu `.mcp.json` dosyasından bulur. Sorulabilecekler:
- "Yarın HV103 iki saat gecikirse kaç yolcu aktarmasını kaçırır?"
- "Onay bekleyen plan var mı?"
- "En çok hangi hat aksıyor?"

Araçlar yalnızca okur. Gecikme denemesi hesaplanır ve geri alınır. Plan onaylama aracı yoktur, yolcu adları verilmez.

## İzleme
`bash scripts/izle.sh` her ajanın istek sayısını, hatasını, süresini ve token'ını, uygulamanın bugün kaç ücretsiz istek kullandığını (ölçüm hariç) ve denetimin hangi cevapları neden geri çevirdiğini gösterir.

## Çalıştırma
**Yalnızca uygulamayı denemek için** Docker yeter (compose eklentisi ve en az 4 GB bellek gerekir). İlk açılış birkaç dakika sürer:

```bash
bash scripts/docker.sh    # http://localhost:8010, Oracle ve uygulama birlikte açılır
```

**Testler, raporlar, izleme ve MCP için** uygulama bir kez `basla.sh` ile açılmalı. Gerekenler: Python 3.13 ya da üstü, Node.js 22.12 ya da üstü (20.19 da olur), Docker (Mac'te Colima). Oracle ilk açılışta kendisi iner.

```bash
bash basla.sh             # http://localhost:8010
bash scripts/kontrol.sh   # bütün testler ve kontroller, Gemini'ye istek gitmez
bash scripts/olc.sh       # gerçek Gemini ile ölçüm, yaklaşık 100 istek (ücretsiz sınır günde 500)
bash scripts/kapat.sh     # Oracle'ı kapatır, veriler kalır
```

**Deneme hesapları** (`veri/deneme_hesaplari.csv`):

| Kullanıcı adı | Şifre |
|---|---|
| operator | operator-deneme |
| amir | amir-deneme |
| izleyici | izleyici-deneme |

Gemini anahtarı isteğe bağlıdır: anahtarı kopyalayıp `basla.sh`'i çalıştırınca macOS Anahtar Zinciri'ne kaydedilir, dosyaya yazılmaz. `GEMINI_API_KEY` ortam değişkeni de olur, Docker'da ve Linux'ta bu kullanılır.

## Sınırlar
- Hesap açma ve şifre değiştirme ekranı yok. Deneme hesaplarının şifreleri herkese açık, bu hâliyle internete açılmamalı.
- MCP sunucusu giriş istemez; aynı bilgisayarda çalışır ve yalnızca okur.
- Mesaj gönderimi simülasyondur. Tazminat ödemesi ve incelenecek yolcuların takibi yapılmaz.
- Ajan ölçümü küçüktür: 11 senaryo, tek model.
- Uygulama yayında değildir, kendi bilgisayarında çalışır.

## Varsayımlar
- Uçuşlar ve yolcular uydurma: kurulumun ertesi gününden başlayan 5 gün, 380 uçuş, yaklaşık 53 bin yolcu. Havalimanları gerçek, koordinatları yaklaşık.
- İki uçuş arasında en az 60 dakika gerekir.
- Haklar SHY-YOLCU yönetmeliğine göre hesaplanır. Aktarmasını kaçıran yolcunun tazminatı, son varış yerine kaç saat geç vardığına bakılarak hesaplanır (madde 7/3). Yönetmelikte kaçan aktarmanın ayrı maddesi olmadığı için bu yolcular "incelenecek" diye de işaretlenir; incelemenin kendisi bu sistemin dışındadır. Hukuk danışmanlığı değildir.
- Üç gün içinde yer bulunamayan yolcu en az bir gece bekleyecek sayılır, yemek ve otel yazılır.
- İptalde otel ve ikram, haber kaç gün önce verilirse verilsin yazılır; madde 6/1 bir ayrım yapmıyor.
