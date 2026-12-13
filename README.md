# Digital Social Media Twin

Bir kişinin **yayınlanmış YouTube içeriklerinden** kaynak gösteren bir yapay zekâ persona
asistanı oluşturan platform. Taklit değil: her cevap video + zaman damgası kaynağıyla gelir,
kanıt yoksa "bu konuda konuşmamışım" der.

**Varsayılan kullanım tamamen ücretsizdir:** kredi, kart ya da ücretli API gerekmez.
Yalnızca kanal linkleri için ücretsiz kotalı bir YouTube anahtarı gerekir. Ayrıntılar:
[Ücretsiz kullanım](#ücretsiz-kullanım-faz-7).

> Mimari ve kararlar: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)

## Durum

| Faz | İçerik | Durum |
|---|---|---|
| 1 | Mimari & plan | ✅ |
| 2 | Altyazı alma hattı (URL → altyazı → temizleme → veritabanı) + REST API | ✅ |
| 3 | RAG + persona sohbet (Claude API), kaynak/zaman damgası, doğrulama | ✅ |
| 4 | Arayüz (TR/EN): personalar, persona oluşturma, sohbet, kütüphane, profil | ✅ |
| 4.5 | Arka plan ajanı: kanal linkiyle başla, günlük yeni video kontrolü, konu etiketleri + konuya göre sohbet | ✅ |
| 5 | Değerlendirme & optimizasyon: test seti, ölçümler, ölçülen iyileştirmeler | ✅ |
| 6 | Kurulum: tek tıkla başlatma, anahtarları arayüzden girme, bağlantı testleri | ✅ (gerçek makinede doğrulama bekliyor) |
| 7 | Ücretsiz mod: modelsiz alıntı cevapları, ücretsiz konu etiketleri, isteğe bağlı yerel model (Ollama); Claude yalnızca seçilirse | ✅ |

## Hızlı başlangıç (Windows, önerilen)

1. **Python 3.12 veya 3.13** kurun ([python.org](https://www.python.org/downloads/));
   kurulumun ilk ekranında *"Add python.exe to PATH"* kutusunu işaretleyin.
2. Projeyi indirin: `git clone https://github.com/<kullanici>/<repo>.git`
   (ya da GitHub'da *Code → Download ZIP* ve zip'i bir klasöre açın).
3. Klasördeki **`baslat.bat`** dosyasına çift tıklayın. İlk seferde sanal ortamı kurar ve
   paketleri indirir (birkaç dakika); sonraki açılışlar birkaç saniyedir. Tarayıcı kendiliğinden
   açılır. Kapatmak için siyah pencerede `Ctrl+C` ya da pencereyi kapatın.
4. İlk açılışta **Kurulum** sayfası gelir (sonra sağ üstteki *Kurulum* bağlantısı):
   1. **YouTube Data API anahtarı** → *Kaydet* (ücretsiz; otomatik olarak denenir);
   2. **Altyazı erişimi**: bir kanal linki verip *Altyazıyı al* (hiçbir şey kaydedilmez);
   3. **Arama modelleri**: *İndir ve hazırla* (tek seferlik ~2,5 GB, ücretsiz);
   4. **Cevap motoru**: varsayılan *Ücretsiz alıntı modu*. Hiçbir şey seçmeniz gerekmez.
5. Ana sayfada **Yeni persona** → kanal linki. Videolar arka planda alınır, sonra sohbet
   sekmesinden soru sorun.

Anahtarlar yalnızca bu klasördeki `.env` dosyasına yazılır ve hemen devreye girer (yeniden
başlatma gerekmez). Tarayıcıya geri gönderilmez; sayfada yalnızca son 4 karakter görünür.
Kurulum uç noktaları yalnızca **bu bilgisayardan** gelen isteklere cevap verir: ağdaki başka
bir cihaz, başka bir web sitesi (CSRF) ya da alan adını 127.0.0.1'e yönlendiren bir site
(DNS rebinding) anahtar okuyamaz veya yazamaz. `baslat.bat` sunucuyu yalnızca `127.0.0.1`
üzerinde açar; 8000 portu doluysa sıradaki boş portu kullanır, uygulama zaten açıksa ikinci
kopyayı başlatmaz.

### Gerçek makinede doğrulama (Faz 6 kontrol listesi)

Bu proje bulut ortamında geliştirildi; YouTube veri merkezi IP'lerinden altyazı isteklerini
engellediği ve oradaki ortamda API anahtarı olmadığı için aşağıdakiler **sizin
bilgisayarınızda** yapılmalı. Her adımın sonucunu (✓/✗ ve hata mesajı) not edin:

| # | Adım | Beklenen |
|---|---|---|
| 1 | `baslat.bat` | Tarayıcı `#/setup` ile açılır |
| 2 | Kurulum → Cevap motoru | "Şu an: Ücretsiz alıntı modu" (para harcayan hiçbir adım yok) |
| 3 | YouTube anahtarını kaydet | "Anahtar çalışıyor" + deneme kanalının adı |
| 4 | Altyazı erişimi: kendi seçtiğiniz kanal linki | Dil, satır sayısı, ilk 3 satır |
| 5 | Arama modelleri: *İndir ve hazırla* | "Modeller … sn içinde hazırlandı" |
| 6 | `.venv\Scripts\python scripts\check_channel.py "KANAL_LINKI" --max-videos 5` | Tüm adımlar ✓, çıkış kodu 0 |
| 7 | Arayüzde *Yeni persona* → aynı kanal linki | Kütüphanede videolar "hazır" olur, anahtar kelime etiketleri + alıntı özet gelir |
| 8 | 3–5 soru sorun (biri kanalın hiç değinmediği bir konu) | Videodan birebir alıntılar + zaman damgası; değinilmeyen konuda "konuşmamışım" |
| 9 | `.venv\Scripts\python scripts\build_eval_set.py PERSONA_ID --name kanalim` (+ `--draft 2` yalnızca Ollama seçiliyse: ücretsiz taslak sorular), sonra `run_eval.py --dataset data\eval\kanalim retrieval` | Gerçek kanalda arama ölçümleri |
| 10 | `run_eval.py --dataset data\eval\kanalim e2e` | Ücretsiz alıntı modunda uçtan uca puanlar (0 $) |

Kanal altyazıları ve ölçüm dosyaları `data/` altında kalır (git'e girmez). Sonuçları
paylaşırken altyazı metnini değil, yalnızca sayıları ve hata kodlarını paylaşın.

## Ücretsiz kullanım (Faz 7)

Cevabı kimin yazacağını **Kurulum → Cevap motoru** belirler (`.env`: `LLM_PROVIDER`):

| Motor | Maliyet | Ne yapar | Gerekenler |
|---|---|---|---|
| **Ücretsiz alıntı modu** (varsayılan, `none`) | 0 | En uygun 1–3 pasajı **videodan birebir** gösterir, her biri tıklanabilir zaman damgasıyla. Kanıt yetersizse "konuşmamışım" der. | Hiçbir şey (internetsiz çalışır) |
| **Yerel model** (`ollama`) | 0 | Pasajlardan akıcı, alıntı doğrulamalı cevap yazar; yorum (`interpretation`) da yapabilir. | [Ollama](https://ollama.com) kurulumu + `ollama pull qwen2.5:7b` (~4,7 GB), en az 8 GB RAM; cevap 10–60 sn |
| **Claude** (`claude`) | Ücretli (önceden yüklenen kredi) | En iyi kalite | Console hesabı + kredi. **Yalnızca burada seçilirse** kullanılır; `.env`'de duran bir anahtar tek başına para harcatmaz. |

Ücretsiz alıntı modunda, model yerine yerel yeniden sıralayıcı (cross-encoder) karar verir.
En iyi pasajın puanı eşiğin (`MIN_RERANK_SCORE=-6`) altındaysa persona cevap vermez.
Sorunun dilinden farklı dildeki pasajlar için eşik daha düşüktür (`-8,5`), çünkü sıralayıcı
diller arası eşleşmeye daha düşük puan verir. Kısa
takip soruları ("peki gençler için?") önceki soruyla birlikte aranır. Bulunan pasajlar,
sorunun yalın hâline göre de eşiği geçmek zorundadır. Böylece "Hangi partiyi
destekliyorsun?" gibi yeni bir konu, önceki konunun kanıtına yaslanamaz. Video konu
etiketleri ücretsiz modda TF-IDF anahtar kelimeleridir, özet de videodan birebir bir
alıntıdır (uydurma özet yok).

**Ücretsiz modda vazgeçilenler** (Ollama ya da Claude seçilince geri gelir):

- Cevap, alıntıların sentezi değil, alıntıların kendisidir. Uzun bir pasaj uzun görünür.
- Alıntı **videonun dilindedir**: İngilizce videodan Türkçe soruya İngilizce alıntı gelir.
- "Önceden şöyle düşünüyordum, sonra fikrim değişti" gibi zaman içindeki değişimi
  yorumlayamaz; ilgili iki pasajı yan yana gösterir.
- Önerilen takip soruları ve `interpretation` iddiaları yoktur.

Ölçülen sonuçlar (eval/ test seti, 51 soru, 0 $, soru başına ~1,9 sn): cevaplanabilir
soruların %100'ü cevaplandı, cevaplanmaması gerekenlerin 8/9'unda cevap verilmedi, doğru
video %97, doğru pasaj %95, alıntı doğrulama %100. 51 sorudan 47'si geçti. Ayrıntılar ve kalan hatalar:
[`eval/reports/e2e-eval-none-20261213.md`](eval/reports/e2e-eval-none-20261213.md),
ARCHITECTURE §20.

### Ücretsiz yerel model (Ollama, isteğe bağlı)

1. [ollama.com/download](https://ollama.com/download) adresinden Windows yükleyicisini kurun
   (arka planda çalışır, `127.0.0.1:11434`).
2. Bir komut penceresinde: `ollama pull qwen2.5:7b` (Türkçe + İngilizce için iyi bir başlangıç;
   zayıf bilgisayarda `qwen2.5:3b`).
3. **Kurulum → Cevap motoru → Ücretsiz yerel model** → modeli seçin → *Bağlantıyı dene* →
   *Bu motoru kullan*.

Küçük modeller hızlıdır ama talimatlara daha az uyar. Uydurma alıntılar yine de
doğrulamada yakalanır ve "yorum" olarak işaretlenir. Konu etiketleri de bu modelle yazılır.

## Elle kurulum (geliştiriciler)

Gerekenler: **Python 3.12 veya 3.13** ([python.org](https://www.python.org/downloads/),
kurulumda *"Add python.exe to PATH"* işaretli) ve **Git**.

```powershell
git clone https://github.com/<kullanici>/<repo>.git
cd <repo>
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
copy .env.example .env
```

### Claude API erişimi (isteğe bağlı, ücretli)

Ücretsiz kullanımda bu bölümü atlayın. Claude yalnızca **Kurulum → Cevap motoru → Claude**
seçildiğinde kullanılır. Kredi önceden yüklenir; otomatik yeniden yükleme siz açmadıkça
kapalıdır. Kurulum sayfasındaki *Bağlantıyı dene (ücretli)* düğmesi dışında hiçbir şey
kendiliğinden istek atmaz.


**Önerilen: tarayıcıyla giriş** (anahtar oluşturmak gerekmez). Anthropic CLI (`ant`) gerekir.
Windows'ta hazır yükleyicisi yok:
[github.com/anthropics/anthropic-cli/releases](https://github.com/anthropics/anthropic-cli/releases)
sayfasındaki Windows zip'ini açıp `ant.exe`'yi PATH'e koyun (ya da Go kuruluysa
`go install github.com/anthropics/anthropic-cli/v2/cmd/ant@latest`). Sonra:

```powershell
ant auth login
```

Açılan sekmede Console hesabınızla (claude.ai hesabından ayrıdır, ayrı faturalanır) onaylayın.

**Alternatif: API anahtarı.** [platform.claude.com/keys/api-keys](https://platform.claude.com/keys/api-keys)
→ anahtar oluşturun ve **Kurulum** sayfasından girin (ya da `.env` içine `ANTHROPIC_API_KEY=...`
yazıp sunucuyu yeniden başlatın). Anahtar yalnızca sunucuda kalır, tarayıcıya hiç gönderilmez.
`ant auth login` yaptıysanız sunucuyu bir kez yeniden başlatın.

> Claude Code kullanıyorsanız: Claude Code kendi `/login` oturumunun süresinin dolduğunu
> söylerse önce `/login` yapın; aksi halde `ant auth login` ile girdiğiniz Console hesabına
> geçip konuşmayı o hesaptan faturalayabilir.

Varsayılan cevap modeli **Claude Opus 5.5** (≈ 0,02–0,04 $ / cevap). Daha ucuz seçenek:
`.env` içinde `LLM_ANSWER_MODEL=claude-sonnet-5-5` (≈ yarı maliyet). Takip sorularını arama
sorgusuna çevirmek için çok ucuz **Haiku 5.5** kullanılır. Gerçek maliyet:
`GET /api/v1/stats/usage`.

### Gömme (embedding) modeli: tek seferlik indirme

```powershell
.venv\Scripts\python scripts\prepare_models.py
```

`intfloat/multilingual-e5-large` gömme modelini (~2,2 GB, Türkçe + İngilizce) ve
`BAAI/bge-reranker-v2-m3-int8` yeniden sıralama modelini (~0,6 GB) `data/models`
klasörüne indirir ve test eder; internet ve disk durumuna göre birkaç dakika sürer.
Yeniden sıralayıcı her soruda en iyi 20 adayı yeniden okur (işlemciye göre ~1–2 sn);
yavaş bir bilgisayarda `.env` içinde `RERANK_MODEL=` (boş) ile kapatabilirsiniz.
`--claude` eklerseniz Claude erişimini de tek, çok küçük bir istekle (< 0,001 $) dener.
Diskiniz kısıtlıysa `.env` içinde daha küçük bir model seçebilirsiniz (bkz. `.env.example`);
model değiştirince `POST /api/v1/personas/{id}/reindex` çalıştırın.

### YouTube Data API (isteğe bağlı)

**Kurulum** sayfasından girin (ya da `.env` dosyasında `YOUTUBE_API_KEY`). Anahtar
olmadan tekil video linkleri çalışır; **kanal** linkleri için anahtar gerekir
(Google Cloud Console → *YouTube Data API v3*'ü etkinleştir → *Credentials* → *API key*;
günlük 10.000 birim ücretsiz kota, 50 videoluk sayfa = 1 birim). Günlük otomatik kontrol,
500 videoluk bir kanal için günde yaklaşık 11 birim harcar (yalnızca *yeni* videoların
bilgisi ayrıca istenir).

> `venv` aktive etmeye gerek yok: komutlar doğrudan `.venv\Scripts\python` ile çalışır.
> (Aktive etmek isterseniz ve PowerShell izin vermezse:
> `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`)

## 1. Bilgisayarınız YouTube altyazısı çekebiliyor mu?

```powershell
.venv\Scripts\python scripts\check_youtube.py "https://www.youtube.com/watch?v=VIDEO_ID"
```

Beklenen çıktı: mevcut altyazı dilleri, seçilen dil, temizleme istatistikleri ve ilk
satırlar zaman damgalarıyla. `BLOCKED` görürseniz YouTube o ağı geçici olarak engelliyor
demektir (bir süre bekleyin / başka ağ deneyin).

### Kanal linkinden uçtan uca kontrol (altyazı + konu etiketleri)

```powershell
.venv\Scripts\python scripts\check_channel.py "https://www.youtube.com/@kanal" --max-videos 5
```

Uygulamanın kendi işlem hattını geçici bir veritabanında çalıştırır (gerçek `data/app.db`
değişmez): kanalın en yeni videolarını listeler, altyazıları çeker, parçalayıp dizinler,
sonra her videoya konu etiketi ve özet üretir (ücretsiz modda anahtar kelimeler ve videodan
birebir bir alıntı; seçili motor Ollama/Claude ise o model). Her adım ✓/✗ ile raporlanır;
çıkış kodu 0 ise kanal linki bu makinede baştan sona çalışıyor demektir. `YOUTUBE_API_KEY`
gerekir.
Etiketlemeyi atlamak için `--no-classify`.

> Bulut sunucularından (veri merkezi IP'leri) YouTube altyazı isteklerini genelde
> `BLOCKED` ile reddeder; bu kontrolü kendi bilgisayarınızda/ev bağlantınızda çalıştırın.

## 2. Testler

```powershell
.venv\Scripts\python -m pytest
```

Testler internete çıkmaz (YouTube, Google API ve Claude cevapları taklit edilir; gömme için
deterministik bir test modeli kullanılır).

## 3. Sunucuyu çalıştırma

```powershell
.venv\Scripts\python -m uvicorn app.main:app --app-dir backend --reload
```

(Ya da `baslat.bat`: aynı sunucuyu `--reload` olmadan başlatır ve tarayıcıyı açar.)

Tarayıcıda **http://127.0.0.1:8000** adresini açın. Arayüz Türkçe açılır; sağ üstten
İngilizceye geçebilirsiniz.

1. **Yeni persona**: YouTube **kanal linkini** yapıştırın; isim boş bırakılırsa kanalın adı
   kullanılır. Kanalın tüm videoları (en fazla 500, en yeniden eskiye) arka planda toplanır.
2. **Kütüphane**: altyazılar arka planda alınır; ilerleme çubuğu kaç videonun hazır
   olduğunu gösterir. **Kanallar** bölümünde kanal her gün yeni videolar için kendiliğinden
   kontrol edilir ("Her gün kontrol et" anahtarı); "Şimdi kontrol et" beklemeden bakar.
   Hazır olan her videoya 1–4 **konu etiketi** ve bir **özet** eklenir: ücretsiz modda
   anahtar kelimeler ve videodan birebir bir alıntı (tırnak içinde), Ollama/Claude seçiliyse
   modelin yazdığı etiketler ve tek cümlelik özet. Etikete tıklamak listeyi süzer. Sorunlu videolarda nedeni ve ne yapılacağı yazar (tekrar dene /
   altyazı dosyası yükle). Satırdaki belge simgesi altyazıyı zaman damgalarıyla açar.
3. **Sohbet**: her cümlenin solunda türü yazar. Düz siyah çizgi = *kendi sözü*; doğrulanmış
   alıntısı videodaki altyazı gibi siyah kutuda gösterilir. Kesikli siyah = *videolarından yorum*,
   noktalı = *genel bilgi*. Numaralar ve ▶ zaman etiketleri YouTube'da ilgili saniyeyi açar.
   Soru kutusunun üstündeki **Cevabın kaynağı** seçimiyle cevabı tek bir konudaki
   videolarla sınırlayabilirsiniz (ör. yalnızca "Kariyer" videoları).
4. **Profil**: isim, açıklama, diller, genel bilgi izni; personayı silme.

**Arka plan ajanı ne zaman çalışır?** Yalnızca sunucu açıkken (dakikada bir bakar).
Bilgisayar kapalıyken kaçırılan günlük kontrol, sunucu açıldıktan kısa süre sonra yapılır.
Kapatmak için `.env`: `SYNC_ENABLED=false` (yeni video kontrolü) ve/veya
`CLASSIFY_ENABLED=false` (konu etiketleri). Konu etiketleri gezinme amaçlıdır; cevaplar
her zaman altyazı alıntılarına dayanır, etiketlere değil.

Arayüz internete bağlanmaz (yazı tipleri ve kütüphaneler projede); yalnızca YouTube
küçük resimleri `i.ytimg.com`'dan yüklenir.

### API (geliştiriciler için)

**http://127.0.0.1:8000/docs** → tüm uç noktaları buradan deneyebilirsiniz. Tipik akış:

1. `POST /api/v1/personas` → `{"name": "Ali Veli", "description": "...", "languages": ["tr","en"]}`
2. `POST /api/v1/personas/{id}/sources` → `{"url": "https://youtu.be/..."}` (veya kanal linki)
3. `POST /api/v1/personas/{id}/videos/ingest` → `{}` (keşfedilen tüm videoları çeker)
4. `GET /api/v1/jobs/{job_id}` → ilerleme
5. `GET /api/v1/videos/{video_id}/transcript` → zaman damgalı, temizlenmiş altyazı

Altyazısı olmayan videolar için: `POST /api/v1/personas/{id}/sources/subtitle`
(.srt/.vtt yükleme; YouTube linki eklenirse zaman damgası linkleri çalışır).

Altyazısı alınan her video otomatik olarak parçalanır ve indekslenir (durum: `indexed`).
Faz 2'de eklenmiş videolar için bir kez `POST /api/v1/personas/{id}/reindex` çalıştırın.
Sohbet:

6. `POST /api/v1/personas/{id}/conversations` → `{}`
7. `POST /api/v1/conversations/{conv_id}/messages` → `{"content": "Yapay zeka hakkında ne düşünüyorsun?"}`
   Cevap; her iddia için etiket (`direct` = kendi sözü, alıntı doğrulandı · `interpretation` =
   içeriğinden çıkarım · `general` = genel bilgi, içeriğinden değil), kaynak kartları
   (video, `youtube.com/watch?v=…&t=…` linki, alıntı) ve takip soruları içerir. Kanıt yoksa
   persona "bu konuda konuşmamışım" der.
8. `GET /api/v1/messages/{message_id}/evidence` → modelin gördüğü alıntılar, arama
   sıralamaları, doğrulama işaretleri, token ve maliyet (kanıt denetçisi)

Kanal ve konular (Faz 4.5):

9. `POST /api/v1/sources/{source_id}/sync` → kanalı şimdi kontrol et (yeni videolar ve
   bekleyenler sıraya alınır); `PATCH /api/v1/sources/{source_id}` → `{"sync_enabled": false}`
10. `GET /api/v1/personas/{id}/topics` → `[{"label": "Kariyer", "videos": 12}, …]`
11. Konuya göre sohbet: `{"content": "...", "filters": {"topics": ["Kariyer"]}}`

Ücretsiz arama testi (LLM çağırmaz): `GET /api/v1/personas/{id}/search?q=...`

Veriler `data/app.db` (SQLite) dosyasında tutulur; silmek her şeyi sıfırlar.

## 4. Değerlendirme (Faz 5)

`eval/` klasöründe hayali, iki dilli bir içerik üreticisinin 16 videoluk test kanalı ve 51
altın soru var: olgusal, diller arası (Türkçe soru → İngilizce video ve tersi), zamanla değişen
görüş, birden çok video, takip sorusu, yanlış öncül ve cevapsız kalması gereken 9 soru.

```powershell
# Arama kalitesi: ücretsiz, API anahtarı gerekmez (~1 dk; --grid ile tüm deneyler ~20 dk)
.venv\Scripts\python scripts\run_eval.py retrieval
.venv\Scripts\python scripts\run_eval.py retrieval --grid

# Uçtan uca, ücretsiz alıntı modu (varsayılan, 0 $, ~2 dk)
.venv\Scripts\python scripts\run_eval.py e2e
# Uçtan uca, yerel model (0 $, yavaş)
.venv\Scripts\python scripts\run_eval.py e2e --engine ollama --ollama-model qwen2.5:7b
# Uçtan uca, Claude (ÜCRETLİ, yalnızca açıkça seçilirse): toplam harcama sınırı 5 $ (data/eval/spend.json)
.venv\Scripts\python scripts\run_eval.py e2e --engine claude --limit 5
```

Raporlar `eval/reports/` altına yazılır. Ölçülen sonuç ve yapılan değişiklikler:

| Ayar (42 kanıtlı soru) | İlk sırada doğru | Kanıtın cevaba ulaşma oranı | Diller arası |
|---|---|---|---|
| Faz 5 öncesi: hibrit arama | 0,786 | 0,857 | 0,40 |
| Yalnız anlamsal arama | 0,762 | 0,944 | 0,80 |
| **Şimdi: anlamsal arama + yeniden sıralayıcı** | **0,905** | **1,000** | **1,00** |

Anahtar kelime araması yalnızca sorunun dilindeki videoları bulabildiği için, Türkçe sorulan
bir sorunun İngilizce videodaki cevabını bağlamdan itiyordu; bu yüzden varsayılan artık anlamsal
arama (`RETRIEVAL_MODE=dense`). Set küçük (16 kısa video) ve soruları ben yazdım; mutlak sayılar
iyimserdir, değeri karşılaştırmadadır. Ücretsiz alıntı modunun uçtan uca sonucu yukarıda
([Ücretsiz kullanım](#ücretsiz-kullanım-faz-7)); Claude ile uçtan uca ölçüm ücretli olduğu için
çalıştırılmadı. Ayrıntılar: `eval/reports/` ve `docs/ARCHITECTURE.md` §18.

Kendi kanalınızla ölçmek için (önce kanalı uygulamaya ekleyip indirin):

```powershell
.venv\Scripts\python scripts\build_eval_set.py --list
.venv\Scripts\python scripts\build_eval_set.py PERSONA_ID --name kanalim --draft 2
.venv\Scripts\python scripts\run_eval.py --dataset data\eval\kanalim retrieval --grid
```

`--draft` taslak soruları seçili cevap motoruyla yazar (Ollama: ücretsiz; Claude: ücretli;
alıntı modunda kullanılamaz, `questions.json` elle yazılır). Taslaklar yalnızca kanıt cümlesi
altyazıda birebir geçiyorsa tutulur; yine de her soruyu siz kontrol etmelisiniz. Gerçek altyazılar içerik üreticisine aittir:
bu set `data/` altında kalır (git'e girmez).

## Proje yapısı

```
frontend/              arayüz (derleme adımı yok, FastAPI doğrudan sunar)
  index.html
  src/app.js           kabuk, yönlendirme, dil
  src/pages/           Personalar, YeniPersona, Sohbet, Kütüphane, Profil
  src/components/      Cevap (iddia + kaynak), İlerleme çubuğu, Bildirim, Altyazı penceresi …
  src/lib/             API istemcisi, i18n, hash yönlendirici
  locales/tr.json, en.json   tüm metinler
  assets/              styles.css, yazı tipleri (Literata, Figtree; OFL)
  vendor/              Preact + htm (MIT, ~17 KB)
backend/app/
  config.py            .env ayarları (gizli anahtarlar SecretStr)
  errors.py            dil-bağımsız hata kodları (arayüz TR/EN'e çevirir)
  db/                  SQLAlchemy modelleri (persona … segment, chunk, conversation, message,
                       citation, llm_call) + basit şema yükseltme
  ingestion/
    urls.py            YouTube URL ayrıştırma (15+ biçim)
    providers/         adaptörler: youtube-transcript-api, SRT/VTT, YouTube Data API, oEmbed
    pipeline.py        temizle → zaman normalize → tekrar ayıkla → dil kontrol → hash
    service.py         iş mantığı (kaynak ekleme, saklama, tekilleştirme)
    worker.py          arka plan iş kuyruğu (tek iş parçacığı, yeniden deneme, nezaket gecikmesi)
  rag/
    chunking.py        altyazıyı ~140 kelimelik, zaman damgalı parçalara böler
    embeddings.py      fastembed (multilingual-e5-large) + test için hashing modeli
    vector_index.py    persona başına kosinüs benzerliği araması (numpy)
    keyword_index.py   SQLite FTS5, Türkçe ekler için 5 harflik önek araması
    retrieval.py       anlamsal arama (+ isteğe bağlı hibrit), filtreler, çeşitlilik, kanıt blokları
    rerank.py          çapraz kodlayıcı ile yeniden sıralama (bge-reranker-v2-m3)
    extractive.py      ücretsiz alıntı modu: eşik kapısı, takip sorusu, birebir alıntı cevap
    keywords.py        ücretsiz konu etiketleri (TF-IDF) + videodan birebir özet alıntı
    prompts.py         persona sistem istemi + JSON cevap şeması
    validation.py      iddia/kaynak/alıntı doğrulaması (uydurma alıntıyı yakalar)
    chat.py            soru → yeniden yazım → arama → cevap → doğrulama → kayıt
  llm/                 router.py (none | ollama | claude), Ollama istemcisi (yerel, ücretsiz),
                       Claude istemcisi (yapılandırılmış çıktı, önbellek, maliyet)
  api/                 REST uç noktaları + şemalar
  evaluation/          Faz 5: test seti yükleyici, ölçümler, deneyler, bütçeli uçtan uca test
  diagnostics.py       kanal linki uçtan uca kontrolü
  setup_service.py     Kurulum sayfası: anahtar durumu/kaydı, bağlantı testleri, model hazırlama
  env_file.py          .env dosyasını bozmadan güncelleme (atomik yazma)
eval/                  sentetik iki dilli test kanalı (16 video) + 51 altın soru + raporlar
backend/tests/         307 test
baslat.bat                  Windows: çift tıkla başlat (ilk seferde kurar)
scripts/launch.py           baslat.bat'ın işi: paketler, boş port, sunucu, tarayıcı
scripts/check_youtube.py    makinenizde canlı altyazı çekme testi
scripts/check_channel.py    kanal linki → altyazı → dizin → konu etiketi, uçtan uca kontrol
scripts/prepare_models.py   gömme + yeniden sıralama modellerini indirir, Claude'u dener
scripts/run_eval.py         değerlendirme: arama ölçümleri ve uçtan uca (ücretsiz; Claude yalnızca seçilirse, bütçeli)
scripts/build_eval_set.py   gerçek bir kanaldan değerlendirme seti çıkarır (data/eval/)
```

## Yasal not

`youtube-transcript-api` YouTube'un belgelenmemiş iç uç noktalarını kullanır; bu yüzden
bu yolla alınan altyazılar `permission_status = "unverified"` olarak saklanır ve kişisel /
araştırma amaçlı kullanım içindir. Herkese açık bir yayın için içerik sahibinin izni veya
yetkili bir kaynak (kendi kanalınızdan dışa aktarılan altyazı, lisanslı API) gerekir.
Ayrıntılar: `docs/ARCHITECTURE.md` §9.
