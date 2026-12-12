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
| 3 | RAG + persona sohbet (Claude API) | ⏳ |
| 4 | Arayüz (TR/EN) | ⏳ |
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

`.env` dosyasını Not Defteri ile açıp (isteğe bağlı) `YOUTUBE_API_KEY` girin. Anahtar
olmadan tekil video linkleri çalışır; **kanal** linkleri için anahtar gerekir
(Google Cloud Console → *YouTube Data API v3*'ü etkinleştir → *Credentials* → *API key*;
günlük 10.000 birim ücretsiz kota, 50 videoluk sayfa = 1 birim).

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

## 2. Testler

```powershell
.venv\Scripts\python -m pytest
```

Testler internete çıkmaz (YouTube & Google API cevapları taklit edilir).

## 3. Sunucuyu çalıştırma

```powershell
.venv\Scripts\python -m uvicorn app.main:app --app-dir backend --reload
```

Tarayıcıda **http://127.0.0.1:8000/docs** → tüm uç noktaları buradan deneyebilirsiniz
(arayüz Faz 4'te gelecek). Tipik akış:

1. `POST /api/v1/personas` → `{"name": "Ali Veli", "description": "...", "languages": ["tr","en"]}`
2. `POST /api/v1/personas/{id}/sources` → `{"url": "https://youtu.be/..."}` (veya kanal linki)
3. `POST /api/v1/personas/{id}/videos/ingest` → `{}` (keşfedilen tüm videoları çeker)
4. `GET /api/v1/jobs/{job_id}` → ilerleme
5. `GET /api/v1/videos/{video_id}/transcript` → zaman damgalı, temizlenmiş altyazı

Altyazısı olmayan videolar için: `POST /api/v1/personas/{id}/sources/subtitle`
(.srt/.vtt yükleme; YouTube linki eklenirse zaman damgası linkleri çalışır).

Veriler `data/app.db` (SQLite) dosyasında tutulur; silmek her şeyi sıfırlar.

## Proje yapısı

```
backend/app/
  config.py            .env ayarları (gizli anahtarlar SecretStr)
  errors.py            dil-bağımsız hata kodları (arayüz TR/EN'e çevirir)
  db/                  SQLAlchemy modelleri (persona, source, video, transcript, segment, job)
  ingestion/
    urls.py            YouTube URL ayrıştırma (15+ biçim)
    providers/         adaptörler: youtube-transcript-api, SRT/VTT, YouTube Data API, oEmbed
    pipeline.py        temizle → zaman normalize → tekrar ayıkla → dil kontrol → hash
    service.py         iş mantığı (kaynak ekleme, saklama, tekilleştirme)
    worker.py          arka plan iş kuyruğu (tek iş parçacığı, yeniden deneme, nezaket gecikmesi)
  api/                 REST uç noktaları + şemalar
backend/tests/         124 test
scripts/check_youtube.py   makinenizde canlı altyazı çekme testi
```

## Yasal not

`youtube-transcript-api` YouTube'un belgelenmemiş iç uç noktalarını kullanır; bu yüzden
bu yolla alınan altyazılar `permission_status = "unverified"` olarak saklanır ve kişisel /
araştırma amaçlı kullanım içindir. Herkese açık bir yayın için içerik sahibinin izni veya
yetkili bir kaynak (kendi kanalınızdan dışa aktarılan altyazı, lisanslı API) gerekir.
Ayrıntılar: `docs/ARCHITECTURE.md` §9.
