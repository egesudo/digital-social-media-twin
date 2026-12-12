# Digital Social Media Twin

Bir kişinin **yayınlanmış YouTube içeriklerinden** kaynak gösteren bir yapay zekâ persona
asistanı oluşturan platform. Taklit değil: her cevap video + zaman damgası kaynağıyla gelir,
kanıt yoksa "bu konuda konuşmamışım" der.

> Mimari ve kararlar: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)

## Durum

| Faz | İçerik | Durum |
|---|---|---|
| 1 | Mimari & plan | ✅ |
| 2 | Altyazı alma hattı (URL → altyazı → temizleme → veritabanı) + REST API | ✅ |
| 3 | RAG + persona sohbet (Claude API), kaynak/zaman damgası, doğrulama | ✅ |
| 4 | Arayüz (TR/EN): personalar, persona oluşturma, sohbet, kütüphane, profil | ✅ |
| 4.5 | Arka plan ajanı: kanal linkiyle başla, günlük yeni video kontrolü, konu etiketleri + konuya göre sohbet | ✅ |
| 5 | Değerlendirme & optimizasyon | ⏳ |

## Kurulum (Windows / PowerShell)

Gerekenler: **Python 3.12 veya 3.13** ([python.org](https://www.python.org/downloads/),
kurulumda *"Add python.exe to PATH"* işaretli) ve **Git**.

```powershell
git clone https://github.com/<kullanici>/<repo>.git
cd <repo>
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
copy .env.example .env
```

### Claude API erişimi (sohbet için gerekli)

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
→ anahtar oluşturun ve `.env` içine `ANTHROPIC_API_KEY=...` yazın. Anahtar yalnızca sunucuda
kalır, tarayıcıya hiç gönderilmez. İkisinden birini yaptıktan sonra sunucuyu yeniden başlatın.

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

`intfloat/multilingual-e5-large` modelini (~2,2 GB, Türkçe + İngilizce) `data/models`
klasörüne indirir ve test eder; internet ve disk durumuna göre birkaç dakika sürer.
`--claude` eklerseniz Claude erişimini de tek, çok küçük bir istekle (< 0,001 $) dener.
Diskiniz kısıtlıysa `.env` içinde daha küçük bir model seçebilirsiniz (bkz. `.env.example`);
model değiştirince `POST /api/v1/personas/{id}/reindex` çalıştırın.

### YouTube Data API (isteğe bağlı)

`.env` dosyasını Not Defteri ile açıp `YOUTUBE_API_KEY` girin. Anahtar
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
sonra Claude Haiku 5.5 ile her videoya konu etiketi ve özet üretir. Her adım ✓/✗ ile
raporlanır; çıkış kodu 0 ise kanal linki bu makinede baştan sona çalışıyor demektir.
`YOUTUBE_API_KEY` gerekir; konu etiketleri için `ANTHROPIC_API_KEY` (5 video < 1 sent).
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

Tarayıcıda **http://127.0.0.1:8000** adresini açın. Arayüz Türkçe açılır; sağ üstten
İngilizceye geçebilirsiniz.

1. **Yeni persona**: YouTube **kanal linkini** yapıştırın; isim boş bırakılırsa kanalın adı
   kullanılır. Kanalın tüm videoları (en fazla 500, en yeniden eskiye) arka planda toplanır.
2. **Kütüphane**: altyazılar arka planda alınır; ilerleme çubuğu kaç videonun hazır
   olduğunu gösterir. **Kanallar** bölümünde kanal her gün yeni videolar için kendiliğinden
   kontrol edilir ("Her gün kontrol et" anahtarı); "Şimdi kontrol et" beklemeden bakar.
   Hazır olan her videoya Claude Haiku 5.5 ile 1–5 **konu etiketi** ve tek cümlelik bir
   **yapay zekâ özeti** eklenir (video başına ≈ 0,001 $); etikete tıklamak listeyi süzer. Sorunlu videolarda nedeni ve ne yapılacağı yazar (tekrar dene /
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
    retrieval.py       hibrit arama (RRF), filtreler, video çeşitliliği, kanıt blokları
    prompts.py         persona sistem istemi + JSON cevap şeması
    validation.py      iddia/kaynak/alıntı doğrulaması (uydurma alıntıyı yakalar)
    chat.py            soru → yeniden yazım → arama → cevap → doğrulama → kayıt
  llm/                 Claude istemcisi (yapılandırılmış çıktı, önbellek, maliyet)
  api/                 REST uç noktaları + şemalar
backend/tests/         240 test
scripts/check_youtube.py    makinenizde canlı altyazı çekme testi
scripts/check_channel.py    kanal linki → altyazı → dizin → konu etiketi, uçtan uca kontrol
scripts/prepare_models.py   gömme modelini indirir, Claude erişimini dener
```

## Yasal not

`youtube-transcript-api` YouTube'un belgelenmemiş iç uç noktalarını kullanır; bu yüzden
bu yolla alınan altyazılar `permission_status = "unverified"` olarak saklanır ve kişisel /
araştırma amaçlı kullanım içindir. Herkese açık bir yayın için içerik sahibinin izni veya
yetkili bir kaynak (kendi kanalınızdan dışa aktarılan altyazı, lisanslı API) gerekir.
Ayrıntılar: `docs/ARCHITECTURE.md` §9.
