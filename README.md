# Uçuş aksama sistemi

Hayalî bir havayolunda uçuş gecikince ya da iptal olunca yolcuları yeni uçuşlara yerleştiren, haklarını hesaplayan ve çalışan onaylayınca uygulayan sistem.

![Plan ekranı](belgeler/ekran.png)

[Demo videosu](belgeler/demo.mp4): geciken bir uçuş girilir, plan incelenir ve onaylanır. [Çalıştırma](#çalıştırma) adımları aşağıda.

**Kullanılanlar:** Oracle 26ai Free (PL/SQL, vektör araması, zamanlayıcı), Python, FastAPI, LangGraph, MCP, Gemini, React, TypeScript, Docker.

## Nasıl çalışır?
1. Çalışan bir uçuşu iptal eder ya da kaç dakika gecikeceğini ve nedenini girer.
2. Sistem yerinden olan yolcuları bulur, her birine en erken varan uçuşu arar. Hareket kısıtlı yolcular ve tek başına uçan çocuklar önce yerleşir. Gecikmede aktarmasına yetişen yolcuya dokunulmaz.
3. Her yolcunun hakkını yönetmelik maddesiyle birlikte yazar.
4. Üç ajan aynı anda çalışır: biri özel ihtiyaçlı yolculara bakar (bir planda en çok 8 yolcu), biri hakların dayanağını yönetmelikte arar, biri yolcu mesajlarını yazar.
5. Çalışan isterse bir yolcunun uçuşunu değiştirir, sonra planı onaylar ya da reddeder. Onaylanana kadar hiçbir koltuk değişmez. Onaylanan plan ya tamamen uygulanır ya da hiç uygulanmaz. Reddedilirse iptal ya da gecikme kayıtlı kalır, yolcuların yeri değişmez.

Mesajlar gerçekten gönderilmez, yalnızca ekranda gösterilir.

## Hesabı kod yapar, yapay zekâ açıklar
- Koltuk ve tazminat Oracle'da, PL/SQL ile hesaplanır. Ajanlar bunları değiştiremez.
- Yerleştirme ajanı yalnızca sistemin bulduğu uçuşlardan birini önerebilir. Yolcuyu gece aktarmada bekleten uçuşu, aynı gün varan ve gece bekletmeyen bir seçenek varken kabul edemez.
- Haklar ajanı yalnızca aramada gördüğü maddeyi yazabilir. Kodun dayandığı maddeyi bulamazsa ya da sonuca katılmazsa ekranda "Asistan farklı düşünüyor" yazar.
- Mesaj ajanı rakam yazamaz, `{yeni_kalkış}` gibi boşluklar bırakır; boşlukları kod doldurur.
- Özel ihtiyaçlı yolcu ilk plandan 5 saat ya da daha geç varacaksa ajan bunu yazmak zorundadır.
- Denetimden geçmeyen cevap bir kez düzelttirilir, yine geçmezse gösterilmez.
- Aktarma uçuşu değişen yolcuya, geciken uçuşa yine bineceğini ajan değil kod yazar. Yanlış anlaşılırsa yolcu uçağını kaçırır.
- Gemini kapalıysa plan, haklar ve onay yine çalışır. Açıksa onay, ajanlar işini bitirince verilir.

## Yönetmelikte arama
Yönetmelik 70 fıkraya bölündü. Soruya anlamca en yakın beş fıkra Oracle'ın vektör aramasıyla bulunur, ajana bu fıkraların maddeleri bütün hâlinde verilir. Çünkü bir kural ile istisnası ayrı fıkralarda olabiliyor.

| Soru takımı | Doğru fıkra ilk beşte | Doğru fıkranın maddesi getirildi |
|---|---|---|
| Aramayı ayarlarken kullanılan 24 soru | 23 | 24 |
| Arama ayarlandıktan sonra yazılan 14 soru | 12 | 13 |

Sorular, doğru cevapları ve sonuç `olcum/` klasöründe. Bazı soruların birden çok doğru fıkrası var, biri yeterli sayıldı. Soruları burada ajan değil, ölçüm betiği sorar.

## Ajanların ölçümü
11 iptal ve gecikme senaryosu gerçek Gemini ile çalıştırıldı (`gemini-3.5-flash-lite`, 23 Aralık 2026).

| Ne ölçüldü? | Sonuç |
|---|---|
| Haklar ajanı, kodun dayandığı maddeyi buldu | 28 yolcu grubunun 26'sı |
| Mesaj ajanı, denetimden geçen mesaj yazdı | 28 yolcu grubunun 28'i |
| Yerleştirme ajanı, denetimden geçen cevap verdi | 48 özel ihtiyaçlı yolcunun 47'si |

- **Boş kalan iki hak grubu:** Ajan madde numarasını yanlış biçimde yazdı (7/1-c-3 gibi), denetim iki denemede de kabul etmedi. Ekranda gerekçe görünmez, hesap görünür.
- **Yerleştirme ajanının zayıf yanı:** İki yolcuya geceyi havalimanında geçirtmeyen bir uçuş vardı, ajan yalnızca birinde buldu. Ötekinde denetim yanlış öneriyi göstermedi, uçuşu seçmek çalışana kaldı.
- **Madde nasıl karşılaştırılıyor?** Kod bent de yazdıysa (6/2-3 gibi) ajanın bendi aynı olmalı, yazmadıysa fıkraya (6/2) bakılır. Bu yüzden bir grupta ajanın yazdığı yanlış bent hata sayılmadı.
- **Denetimden geçmek** kurallara uymak demektir, metnin kusursuz olduğunu göstermez.
- **Sonuç her seferinde biraz değişiyor.** Aynı gün, kod son hâlini almadan yapılan üç ölçümde haklar ajanı 28, 25 ve 26 grupta doğru maddeyi buldu. İlk ikisinde yalnızca fıkraya bakılmıştı.
- Tazminatı ve koltuğu ajan belirlemediği için bu hatalar yolcunun hakkını değiştirmez.

Senaryolar `olcum/olc.py` içinde. Kabul edilen cevaplar ve geri çevrilenlerin nedeni `olcum/okunacak.md` içinde.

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

Gemini anahtarı isteğe bağlıdır: anahtarı kopyalayıp `basla.sh`'i çalıştırınca macOS Anahtar Zinciri'ne kaydedilir, dosyaya yazılmaz. `GEMINI_API_KEY` ortam değişkeni de olur, Docker'da ve Linux'ta bu kullanılır.

## Varsayımlar
- Uçuşlar ve yolcular uydurma: kurulumun ertesi gününden başlayan 5 gün, 380 uçuş, yaklaşık 53 bin yolcu. Havalimanları gerçek, koordinatları yaklaşık.
- İki uçuş arasında en az 60 dakika gerekir.
- Haklar SHY-YOLCU yönetmeliğine göre hesaplanır. Aktarmasını kaçıran yolcunun tazminatı, son varış yerine kaç saat geç vardığına bakılarak hesaplanır (madde 7/3). Yönetmelikte kaçan aktarmanın ayrı maddesi olmadığı için bu yolcular "incele" diye de işaretlenir. Hukuk danışmanlığı değildir.
- İptalde otel ve ikram, haber kaç gün önce verilirse verilsin yazılır; madde 6/1 bir ayrım yapmıyor.
