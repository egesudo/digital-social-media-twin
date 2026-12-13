# Digital Social Media Twin — Architecture & Plan

> Status: **DRAFT for review** · Phase 1 deliverable · No application code yet.
> Positioning: a **source-grounded knowledge & perspective assistant** built on a person's
> published content — not a clone, not an impersonation.

---

## 0. Environment inspection (facts, not assumptions)

| Item | Finding | Consequence |
|---|---|---|
| Python | 3.13.18, pip, venv available | Backend target: Python 3.12+ (3.13 OK) |
| Node | v22, npm 10 | Not required — frontend is vanilla JS; Node only optional for tooling |
| Hardware | 4 vCPU, 15 GB RAM, no GPU | CPU embedding models only; local LLMs (7B+) would be slow here |
| Project dir | `/home/user` was empty — greenfield | No existing code to protect |
| `youtube-transcript-api` | Cloned to `/home/user/vendor/youtube-transcript-api`, **v1.2.6** (commit `4658ea5`, 2026-12-03). Installed into `digital-twin/.venv`. Its test suite: **79 passed, 5 skipped, 1 failed** (the failure is a CLI test that shells out to the `poetry` binary, which isn't installed — not a library defect). | Library works offline; API verified from source (see §5.3) |
| Network: `www.youtube.com` | **Blocked** by this cloud container's network policy. A live `fetch()` raised a raw `requests` `ProxyError` (not a library exception). | Live transcript fetching **cannot be tested in this container**. Development uses fixtures; real fetching runs on your local machine. |
| Network: `www.googleapis.com` | Reachable | YouTube Data API v3 (official) is usable from here with an API key |
| Even when YouTube is reachable | The library's own docs warn that YouTube blocks most **cloud-provider IPs** (`RequestBlocked` / `IpBlocked`) | A deployed server will need either residential proxies (paid) or a different authorized source. Local-first dev on a home connection is the realistic path. |

### What `youtube-transcript-api` can and cannot do (verified from source)
- ✅ `YouTubeTranscriptApi().fetch(video_id, languages=["tr","en"])` → `FetchedTranscript`
  (`snippets[{text, start, duration}]`, `language`, `language_code`, `is_generated`).
- ✅ `.list(video_id)` → `TranscriptList` with `find_manually_created_transcript()`,
  `find_generated_transcript()`, `translate()`.
- ⚠️ `duration` is *on-screen time*, **snippets can overlap** → we must normalize `end`.
- ⚠️ Instances are **not thread-safe** (one `requests.Session` each) → one instance per worker.
- ⚠️ Network errors (proxy/DNS/timeouts) surface as raw `requests` exceptions, not
  `CouldNotRetrieveTranscript` → the adapter must catch both.
- ❌ **Cannot list a channel's videos.** It is per-video only. Channel → video list needs
  the YouTube Data API v3 (or a scraper like yt-dlp, which we avoid for policy reasons).
- ❌ It uses YouTube's **undocumented internal endpoints**. Per your own rule (§3B), it is an
  *experimentation provider*, never the sole production dependency.

---

## 1. Product architecture

### 1.1 Core concepts
```
Persona ──< Source (youtube_channel | youtube_video | file_upload)
   │            └──< Video ──< Transcript ──< Segment (raw, timestamped)
   │                                └──< Chunk (retrieval unit, timestamp range) ── Embedding
   └──< Conversation ──< Message ──< Citation → Chunk
```
- **Persona** = an isolated knowledge base + display identity. Everything below it carries
  `persona_id`, and every query is hard-filtered on it (no cross-persona leakage).
- **Source** = *how* content entered (a channel URL, a single video, an uploaded SRT/VTT).
- **Transcript** = one language version of one video from one provider, with provenance
  (`provider`, `is_generated`, `permission_status`).
- **Chunk** = what the RAG engine retrieves: a group of consecutive segments (≈45–90 s)
  with a precise `[start, end]` for deep-linking `youtube.com/watch?v=ID&t=123s`.

### 1.2 Answer taxonomy (the product's core promise)
Every answer is split into labelled claims:

| Label | Meaning | Must have |
|---|---|---|
| `DIRECT` | The person explicitly said this | ≥1 citation + verbatim excerpt that **exists** in the cited chunk |
| `INTERPRETATION` | Content suggests it, not stated explicitly | ≥1 citation, phrased as "Based on X, they seem to…" |
| `GENERAL` | Model's own background knowledge | No citation; visually distinct; optional (can be disabled per persona) |
| *Abstain* | Not enough evidence | "I couldn't find this in the indexed content" + closest related topics |

Server-side validation (deterministic, not trusting the LLM) enforces these rules before
the answer reaches the UI.

---

## 2. System architecture

**Shape: a modular monolith.** One FastAPI process, clearly separated Python packages,
one SQLite file, one on-disk vector index per persona, and a lightweight background worker
(in-process task queue) for ingestion. No microservices, no message broker, no agent framework.

```mermaid
flowchart LR
  subgraph Client["Browser (vanilla JS PWA)"]
    UI[Dashboard · Create · Profile · Chat · Library]
  end

  subgraph API["FastAPI app (single process)"]
    R[REST routers] --> SVC[Service layer]
    SVC --> ING[Ingestion module]
    SVC --> RAG[RAG engine]
    SVC --> EVAL[Evaluation module]
    ING --> Q[(Job queue<br/>in-process worker)]
    subgraph Providers["Provider adapters"]
      P1[YouTubeTranscriptApiProvider]
      P2[SubtitleFileProvider SRT/VTT]
      P3[YouTubeDataApiMetadata]
      P4[WhisperProvider - later]
    end
    ING --> Providers
    ING --> PROC[Processing pipeline<br/>clean→lang→normalize→segment→dedup→enrich]
    PROC --> EMB[Embedder interface]
    RAG --> EMB
    RAG --> LLM[LLM interface]
  end

  subgraph Data["Local data (./data)"]
    DB[(SQLite<br/>+ FTS5 keyword index)]
    VEC[(Vector index per persona<br/>FAISS / numpy)]
  end

  UI <-->|JSON / SSE| R
  PROC --> DB
  EMB --> VEC
  RAG --> DB
  RAG --> VEC
  P1 -.->|HTTPS| YT[(YouTube)]
  P3 -.->|HTTPS + API key| YTAPI[(YouTube Data API v3)]
  LLM -.->|HTTPS or localhost| LLMP[(LLM provider<br/>configurable)]
```

### 2.1 Proposed repository layout
```
digital-twin/
├── backend/
│   ├── app/
│   │   ├── main.py              # FastAPI app factory, static file mount
│   │   ├── config.py            # pydantic-settings, reads .env
│   │   ├── db/                  # SQLAlchemy models, session, migrations (Alembic later)
│   │   ├── api/                 # routers: personas, sources, videos, chat, eval, jobs
│   │   ├── ingestion/
│   │   │   ├── urls.py          # URL parsing & video-ID extraction
│   │   │   ├── providers/       # base.py + one file per provider adapter
│   │   │   ├── pipeline.py      # processing stages (pure functions, testable)
│   │   │   └── worker.py        # background job runner
│   │   ├── rag/
│   │   │   ├── chunking.py  embeddings.py  index.py  retrieval.py
│   │   │   ├── rerank.py    context.py     prompts/  generation.py  validation.py
│   │   ├── llm/                 # LLMClient protocol + provider implementations
│   │   └── eval/                # datasets, metrics (deterministic + judge), runner
│   └── tests/                   # pytest; fixtures = real-shaped recorded transcripts
├── frontend/                    # index.html, css/, js/ (ES modules), manifest.json, sw.js
├── data/                        # gitignored: app.db, indexes/, uploads/
├── docs/ARCHITECTURE.md
├── .env.example  requirements.txt  README.md
```

---

## 3. Recommended technology stack

| Layer | Choice | Why | Cost |
|---|---|---|---|
| API | **FastAPI + Uvicorn** | Your preference; async, typed, auto OpenAPI docs | Free |
| Validation | **Pydantic v2** (+ pydantic-settings) | Same models for API contracts and config | Free |
| ORM / DB | **SQLAlchemy 2.0 + SQLite** (WAL mode) → PostgreSQL later | One-line URL change to migrate; Alembic for migrations | Free |
| Keyword search | **SQLite FTS5** (built into Python's sqlite3) | BM25 keyword retrieval with zero extra dependencies; handles exact names/terms embeddings miss | Free |
| Vector search | **FAISS `IndexFlatIP` per persona** (or plain numpy below ~50k chunks) | Exact search, no server, tiny per-persona files. Chroma is heavier and duplicates what SQLite already stores. | Free |
| Embeddings | **Multilingual local model** — candidates: `intfloat/multilingual-e5-small` (fast, CPU) or `BAAI/bge-m3` (better, heavier). Behind an `Embedder` interface. | Turkish + English in **one** vector space → a Turkish question can find an English passage. Must verify exact model behaviour at implementation time. | Free (CPU); ~0.5–2 GB download |
| Reranker (Phase 5) | Multilingual cross-encoder (e.g. `BAAI/bge-reranker-v2-m3`), optional | Biggest precision gain per effort; measured before adopting | Free, CPU-slow |
| LLM | **`LLMClient` interface**; provider chosen by you (see Questions) | Generation quality matters most for faithfulness + Turkish fluency | Varies |
| Transcript (dev) | **youtube-transcript-api 1.2.6**, pinned | Your request; best free option for experimentation | Free |
| Channel listing | **YouTube Data API v3** (`channels.list` → uploads playlist → `playlistItems.list`) | Official, documented; 1 quota unit per 50 videos; 10,000 units/day free | Free (API key) |
| Frontend | **Vanilla HTML/CSS/JS (ES modules)**, no build step | The UI is 5 screens; a framework adds tooling without solving a real problem yet | Free |
| Streaming | **Server-Sent Events** for chat + job progress | Simpler than WebSockets for one-way streams | Free |
| Tests | **pytest** + `responses`/fixtures; no live network in CI | Deterministic, fast | Free |

**Deliberately *not* included:** LangChain/LlamaIndex (hide the concepts you want to learn),
agent frameworks, Redis/Celery, Docker (optional later), any paid API without your OK.

---

## 4. Database schema (SQLite, Postgres-compatible)

```sql
personas(
  id TEXT PK, name TEXT NOT NULL, slug TEXT UNIQUE, description TEXT,
  avatar_path TEXT, default_languages TEXT,          -- JSON e.g. ["tr","en"]
  allow_general_knowledge BOOL DEFAULT 1,
  disclaimer_ack BOOL,                                -- creator confirmed lawful use
  created_at, updated_at, last_used_at)

sources(
  id TEXT PK, persona_id FK, type TEXT,               -- youtube_channel|youtube_video|subtitle_file|audio_file
  url TEXT, external_id TEXT,                         -- channel ID / video ID
  title TEXT, auto_sync BOOL DEFAULT 0, last_synced_at,
  UNIQUE(persona_id, type, external_id))

videos(
  id TEXT PK, persona_id FK, source_id FK,
  youtube_video_id TEXT, title TEXT, channel_title TEXT,
  published_at, duration_s INT, thumbnail_url TEXT, description TEXT,
  status TEXT,                                        -- discovered|queued|fetching|processed|failed  (Phase 3 adds: indexed)
  error_code TEXT, error_detail TEXT,
  UNIQUE(persona_id, youtube_video_id))               -- duplicate-video guard (per persona)

transcripts(
  id TEXT PK, video_id FK, language_code TEXT, language_name TEXT,
  is_generated BOOL, provider TEXT,                   -- youtube_transcript_api|subtitle_file|whisper|…
  source_type TEXT,                                   -- youtube_caption|uploaded_srt|asr
  permission_status TEXT,                             -- unverified|user_attested|verified|revoked
  content_hash TEXT,                                  -- sha256 of normalized text → re-fetch dedup
  raw_json TEXT,                                      -- provider output, for re-processing
  fetched_at, processing_status TEXT, UNIQUE(video_id, language_code, provider))

segments(
  id INTEGER PK, transcript_id FK, idx INT,
  start_s REAL, end_s REAL, text TEXT, text_hash TEXT)

chunks(
  id TEXT PK, persona_id FK, video_id FK, transcript_id FK,
  seq INT, start_s REAL, end_s REAL, text TEXT, token_count INT,
  language_code TEXT, published_at,                   -- denormalized for metadata filters
  embedding_model TEXT, embedded_at)
chunks_fts  -- FTS5 virtual table over chunks.text (persona_id UNINDEXED)

ingestion_jobs(
  id TEXT PK, persona_id FK, source_id FK, kind TEXT, -- discover|fetch|process|embed|reindex
  status TEXT, progress INT, total INT, error TEXT, created_at, started_at, finished_at)

conversations(id TEXT PK, persona_id FK, title TEXT, created_at, updated_at)
messages(
  id TEXT PK, conversation_id FK, role TEXT, content TEXT,
  answer_json TEXT,                                   -- structured claims/labels
  abstained BOOL, retrieval_debug TEXT,               -- retrieved ids + scores (evidence inspector)
  created_at)
citations(id PK, message_id FK, chunk_id FK, label TEXT, excerpt TEXT,
          excerpt_verified BOOL, start_s REAL, end_s REAL)

llm_calls(id PK, message_id FK NULL, purpose TEXT, provider TEXT, model TEXT,
          input_tokens INT, output_tokens INT, latency_ms INT, cost_usd REAL, created_at)

eval_cases(id PK, persona_id FK, question TEXT, expected_chunk_ids TEXT,
           expected_video_ids TEXT, expected_behavior TEXT,  -- answer|abstain
           must_mention TEXT, must_not_mention TEXT)
eval_runs(id PK, config_json TEXT, created_at)
eval_results(id PK, run_id FK, case_id FK, metrics_json TEXT, answer_json TEXT)
```

**Isolation rule:** `persona_id` is on `chunks` itself and on the FTS row; the vector index
is a *separate file per persona* (`data/indexes/{persona_id}.faiss`). Leakage would require
a bug in two independent places.

**Dedup:**
1. *Video level* — `UNIQUE(persona_id, youtube_video_id)`.
2. *Transcript level* — `content_hash`; a re-fetch with the same hash is a no-op.
3. *Segment level* — auto-captions repeat lines in rolling windows; we drop a segment whose
   normalized text equals or is contained in the previous one (and merge its time range).

---

## 5. Transcript ingestion architecture

### 5.1 Flow
```
URL input
 → urls.parse()                     # watch?v=, youtu.be/, shorts/, embed/, live/, @handle, /channel/UC…
 → Source row created
 → [channel]  MetadataProvider.list_videos(channel)   (YouTube Data API v3)
   [video]    MetadataProvider.get_video(id)          (Data API if key, else oEmbed-free fallback / title from user)
 → Video rows (status=discovered)  ← user can select/deselect before fetching
 → Job queue: for each video → TranscriptProvider.fetch(video_id, languages)
 → Processing pipeline (pure functions):
     clean → detect language → normalize timestamps → dedup segments
     → enrich metadata → store segments → chunk → embed → index
 → video.status = indexed | failed(error_code)
```

### 5.2 Provider interface (adapter pattern)
```python
class TranscriptProvider(Protocol):
    name: str                         # "youtube_transcript_api"
    source_type: str                  # "youtube_caption"
    def available_languages(self, video_id: str) -> list[TranscriptTrackInfo]: ...
    def fetch(self, video_id: str, languages: list[str]) -> RawTranscript: ...

@dataclass
class RawTranscript:                  # the unified format every provider must return
    video_id: str; language_code: str; language_name: str
    is_generated: bool; provider: str; source_type: str
    segments: list[RawSegment]        # {text, start, duration|end}
```
Every provider maps its own errors to **our** error codes, so the UI and retries never depend
on library internals:

| Our code | From `youtube-transcript-api` | Retry? | User message |
|---|---|---|---|
| `NO_TRANSCRIPT` | `NoTranscriptFound`, `TranscriptsDisabled` | No | "No captions in TR/EN — upload an SRT/VTT instead" |
| `VIDEO_UNAVAILABLE` | `VideoUnavailable`, `VideoUnplayable`, `InvalidVideoId` | No | "Video is private, deleted, or invalid" |
| `AGE_RESTRICTED` | `AgeRestricted` | No | "Age-restricted video — captions unavailable" |
| `BLOCKED` | `RequestBlocked`, `IpBlocked`, `PoTokenRequired` | Backoff, then stop batch | "YouTube is rate-limiting this network" |
| `NETWORK` | raw `requests.exceptions.*` | Yes (×3, backoff) | "Network error" |
| `PARSE_ERROR` | `YouTubeDataUnparsable` | No | "YouTube changed its format; library may need updating" |

Language strategy: prefer **manual** captions in the persona's languages, then **auto-generated**
in the original spoken language. We do **not** machine-translate transcripts at ingestion;
translation would put words in the person's mouth. Cross-language search is handled by the
multilingual embedder instead.

### 5.3 Processing pipeline details
| Stage | What it does | Why it matters |
|---|---|---|
| Clean | Unescape HTML, strip `[Music]`/`[Müzik]`/`[Applause]`, collapse whitespace, drop empty | Noise hurts embeddings and wastes tokens |
| Language detect | Trust provider's `language_code`; sanity-check with a tiny detector | Auto-captions are sometimes mislabeled |
| Timestamp normalize | `end = min(start+duration, next.start)`; enforce monotonic; round to 0.01 s | Library docs: snippets overlap |
| Dedup | Rolling-caption repeat removal (see §4) | Prevents near-duplicate chunks dominating retrieval |
| Segment → Chunk | Greedy merge of consecutive segments to ~200–350 tokens / ≤90 s, 1-segment overlap, prefer sentence-ending boundaries | Retrieval unit size is the #1 RAG quality lever; we'll measure it in Phase 5 |
| Enrich | Attach title, published_at, language, `persona_id`; prepend title to embedding text (not display text) | Title context improves retrieval of short chunks |

---

## 6. RAG pipeline design

> As built in Phase 3, with the deviations listed in §14.

```
User query (+ last N turns)
 1. Query understanding   – rewrite follow-ups into a standalone query ("what about juniors?" →
                            "AI impact on junior software engineers"); detect language.
                            Cheap LLM call, skipped for first-turn questions.
 2. Query embedding       – same multilingual embedder (with e5 "query:" prefix if e5)
 3. Hybrid retrieval      – dense top-30 (FAISS, persona file only)
                          + BM25 top-30 (FTS5 WHERE persona_id = ?)
                          → Reciprocal Rank Fusion (k=60)
 4. Metadata filtering    – video_ids, language, published_at range (pre-filter where possible)
 5. Diversity / dedup     – MMR or "max 2 chunks per video", merge adjacent chunks of same video
 6. Reranking (Phase 5)   – cross-encoder top-30 → top-6; only if eval shows it helps
 7. Evidence gate         – if best score < threshold → ABSTAIN path (no generation of claims)
 8. Context assembly      – numbered evidence blocks:
                              [S1] "Video title" (2024-03-01) 12:05–13:20
                              <chunk text>
                            token budget (e.g. 3–4k), order by relevance
 9. Generation            – system prompt: persona framing + rules + JSON output schema
                            {claims:[{text, label, source_ids[], quote?}], abstain, followups[]}
10. Validation (deterministic, server-side)
                          – every source_id ∈ provided set, else drop claim
                          – every DIRECT quote must fuzzy-match (≥0.9) text in cited chunk,
                            else downgrade to INTERPRETATION + flag
                          – claims with no citations must be GENERAL
                          – persist retrieval_debug for the evidence inspector
11. Response              – streamed answer + source cards (title, thumbnail, mm:ss link, excerpt)
```

**Why this order:** most "hallucinations" in RAG are actually retrieval failures. Logging
retrieval results separately (`retrieval_debug`) is what lets the eval module tell you
*where* a failure came from.

**Voice & framing — DECIDED: first person, labelled.** The persona answers as "I" because
that is the product experience you want, but with guardrails that keep the three claim types visible:

| Claim label | First-person phrasing pattern | UI treatment |
|---|---|---|
| `DIRECT` | "I've said that … [S2 · 12:05]" — paraphrase + verified quote in the source card | Solid citation chip |
| `INTERPRETATION` | "I haven't addressed this directly, but based on what I said about … I'd lean towards …" | Dashed chip + "interpretation" tag |
| `GENERAL` | "This isn't from my content — generally speaking, …" | Grey block, no chip |
| Abstain | "I haven't talked about this in the videos indexed here." | Suggests related topics |

Hard rules: the persona never invents personal experiences, never claims to be the real person,
and a persistent banner reads *"AI persona based on X's published videos — not X, not affiliated."*
The validator (step 10) is the same for both voices; voice only changes the prompt template.

---

## 7. API endpoint proposal (REST, JSON, prefix `/api/v1`)

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Liveness + config sanity (LLM/embedder reachable) |
| GET / POST | `/personas` | List (with KB stats) / create (multipart: name, description, avatar) |
| GET / PATCH / DELETE | `/personas/{id}` | Profile, edit, delete (cascades index file) |
| POST | `/personas/{id}/sources` | Add source: `{url}` or uploaded SRT/VTT → returns discovered videos |
| GET | `/personas/{id}/sources` | List sources |
| POST | `/sources/{id}/sync` | Discover new videos for a channel (Knowledge Evolution) |
| GET | `/personas/{id}/videos?status=&q=` | Knowledge library |
| POST | `/personas/{id}/videos/ingest` | `{video_ids[]}` → queue fetch+process jobs |
| POST | `/videos/{id}/reindex` · DELETE `/videos/{id}` | Re-run pipeline / remove from KB |
| GET | `/videos/{id}/transcript` | Segments with timestamps (evidence inspector) |
| GET | `/jobs/{id}` · GET `/jobs/{id}/events` (SSE) | Ingestion progress |
| POST / GET | `/personas/{id}/conversations` | New / list chats |
| GET / DELETE | `/conversations/{id}` | Messages with citations |
| POST | `/conversations/{id}/messages` (SSE stream) | Ask a question → stream answer then sources |
| GET | `/messages/{id}/evidence` | Retrieved chunks + scores + validation flags |
| GET | `/personas/{id}/suggested-questions` | From KB topics (generated once at index time, cached) |
| POST | `/eval/runs` · GET `/eval/runs/{id}` | Run eval set, view metrics |
| GET | `/stats/usage` | Tokens, latency, cost per day/persona |

Frontend is served by the same FastAPI app (`/` → `frontend/`), so no CORS and API keys stay
server-side.

---

## 8. MVP feature prioritization (MoSCoW)

| Must (MVP) | Should (MVP+) | Could (later) | Won't (now) |
|---|---|---|---|
| Persona CRUD (name, avatar, description) | Channel discovery via YouTube Data API | Whisper ASR provider for authorized audio | Multi-persona comparison |
| Single-video URL ingestion via youtube-transcript-api | Reranker | Auto-sync new videos (scheduled) | Autonomous agents |
| SRT/VTT upload provider (works offline, fully authorized) | Query rewriting for follow-ups | Topic/theme map | Opinion-change tracking |
| TR + EN, timestamps preserved | Suggested questions | PWA offline shell | User accounts / multi-tenant auth |
| Hybrid retrieval, per-persona isolation | Date/language filters in UI | PostgreSQL + pgvector | Voice / avatar video |
| Labelled answers + citations + abstention | Cost/latency dashboard | | Public sharing of personas |
| Evidence inspector, conversation history | | | |
| Deterministic eval suite (small dataset) | LLM-judge metrics | | |

---

## 9. Technical and legal risks

### Technical
| Risk | Likelihood | Mitigation |
|---|---|---|
| YouTube blocks requests (cloud IP / rate limit / `PoTokenRequired`) | **High** on servers, low-medium at home | Run ingestion locally; throttle (1–2 s between videos); SRT upload fallback; provider abstraction |
| Library breaks when YouTube changes internals | Medium (it has happened repeatedly) | Pin version; error code `PARSE_ERROR`; raw transcripts stored so re-processing never needs re-fetching |
| Auto-caption quality in Turkish (no punctuation, mis-hearings) | High | Chunk by time not sentences; BM25 + dense hybrid; quote-match is fuzzy |
| Cross-lingual retrieval weaker than mono-lingual | Medium | Multilingual embedder; eval set has TR→EN cases |
| Local LLM too weak for strict JSON + citations | Medium-high on CPU | Provider abstraction; constrained JSON output; validation layer catches failures |
| Embedding model download size / first-run latency | Medium | Small model default; cached in `data/models` |
| SQLite write contention with background worker | Low | WAL mode, single writer worker |

### Legal / policy (not legal advice — confirm with a lawyer before any public launch)
| Risk | Notes | Mitigation in design |
|---|---|---|
| **YouTube Terms of Service** | YouTube's ToS restrict accessing content by automated means outside YouTube's documented APIs without permission. `youtube-transcript-api` uses undocumented endpoints. The official `captions.download` endpoint only works for videos you own or are authorized to edit (OAuth by the channel owner). | Treat the library as a **personal/research tool**; `permission_status` on every transcript; production path = creator-authorized OAuth or uploaded files |
| **Copyright** in transcripts | Spoken content is the creator's work; storing and showing long excerpts ≠ automatically fair use | Show short excerpts + link to the original timestamp (sends traffic to the creator); no bulk transcript export |
| **Personality rights / impersonation** (e.g. Turkish Civil Code art. 24, publicity rights elsewhere) | A chatbot "speaking as" a real person can mislead or harm reputation | Third-person default; persistent "AI assistant based on published content — not affiliated with X" banner; never fabricate quotes (enforced by validator) |
| **Personal data (KVKK / GDPR)** | Public figures' statements are still personal data | Store only published content; deletion endpoint per persona/video; no private data ingestion |
| **AI transparency rules** (e.g. EU AI Act transparency obligations for chatbots) | Users must know they're talking to an AI | UI labelling of AI-generated vs. source evidence is already a core requirement |

---

## 10. Development roadmap

| Phase | Scope | Exit criteria (tests that must pass) | Rough effort |
|---|---|---|---|
| **1** ✅ | This document + your answers to open questions (§11) | You approve | — |
| **2** ✅ Ingestion | Project skeleton, config, DB models, URL parser, `YouTubeTranscriptApiProvider`, `SubtitleFileProvider`, processing pipeline, job worker, minimal API | URL parser covers ~15 URL shapes; pipeline unit tests on recorded TR/EN fixtures; error mapping tests; a real fetch works **on your machine** | 1–2 sessions |
| **3** RAG + chat | Chunking, embeddings, FAISS + FTS5 hybrid, prompt, LLM client, validation, abstention, conversation history (API only) | Isolation test (persona A can never retrieve B); citation-validator unit tests; end-to-end answer on fixture persona | 2 sessions |
| **4** UI | 5 screens, SSE streaming, source cards, evidence drawer, responsive layout | Manual walkthrough on desktop + mobile widths; Playwright smoke test | 1–2 sessions |
| **5** Eval + optimize | 30–50 case dataset, deterministic metrics, optional LLM judge, latency/cost tracking, chunk-size/top-k/reranker experiments | Report with before/after numbers | 1–2 sessions |

### Evaluation module preview (Phase 5, designed now so Phase 3 logs the right data)
| Metric | How | Deterministic? |
|---|---|---|
| Retrieval relevance / Recall@k / MRR | Expected chunk/video IDs vs retrieved | ✅ |
| Context precision | Fraction of context chunks cited or labelled relevant | ✅ (+judge optional) |
| Citation accuracy | Cited IDs ⊆ provided IDs; DIRECT quotes found in chunk | ✅ |
| Timestamp accuracy | Cited [start,end] overlaps expected range | ✅ |
| Abstention accuracy | `expected_behavior=abstain` cases → did it abstain? | ✅ |
| Faithfulness / hallucination rate | Claim-level NLI or LLM judge vs. cited text | ⚠️ judge |
| Answer relevance | must_mention / must_not_mention keywords + judge | partly |
| Latency, tokens, cost | From `llm_calls` table | ✅ |

Failure attribution: *retrieval miss* (expected chunk not in top-k) → *context miss* (retrieved
but cut by budget) → *generation miss* (in context but not used/misused). Each case is tagged
with the first stage that failed.

---

## 11. Decisions log (answered 2026-12-12)
| Question | Decision | Effect on design |
|---|---|---|
| Where does it run? | **User's own computer** | Dev/tests here with recorded fixtures; real fetching on your machine; README covers local setup |
| LLM provider | **Claude API** | `ClaudeClient` behind `LLMClient`; small/cheap model for query rewrite, stronger model for answers; prompt caching for the system prompt; `ANTHROPIC_API_KEY` in `.env` only |
| Channel video listing | **YouTube Data API v3 key** | `YouTubeDataApiMetadataProvider`; `YOUTUBE_API_KEY` in `.env`; without a key, channel URLs show a clear "add key" message and single-video URLs still work |
| Answer voice | **First person, labelled** | See §6 voice table; banner + validator mandatory |
| Code delivery | **GitHub repo, one commit per phase** | `.gitignore` excludes `.venv/`, `data/`, `.env`, `vendor/` |
| User's OS | **Windows** | README uses PowerShell; paths via `pathlib`; no POSIX-only tooling; SQLite/FAISS wheels available on Windows |
| UI language | **Turkish + English**, default Turkish | `frontend/js/i18n.js` dictionary; language switcher in header; API error codes are language-neutral, UI translates them |
| Phase 1 approval | **Approved** — Phase 2 started | — |

## 12. Critical assumptions to confirm
1. MVP is **single-user, local** (no login, no multi-tenant), run on your own computer.
2. Transcripts via `youtube-transcript-api` are for **personal/research use**; public launch
   requires an authorized source.
3. Answers are in the **language of the question** (TR question → TR answer, even if sources are EN).
4. Scale for MVP: ≤ 10 personas × ≤ 300 videos each (≈ 50k chunks total) — brute-force/flat
   vector search is sufficient.
5. ~~Third-person answer voice by default.~~ → first person, labelled (see §11).

---

## 13. Phase 2 implementation notes (2026-12-12)
- Implemented as designed in §4–§5 with these concrete choices:
  - Video statuses: `discovered → queued → fetching → processed | failed`. `indexed` arrives with Phase 3.
  - Worker: one daemon thread + DB-persisted jobs (recovered on restart); `NETWORK` errors retried with
    exponential backoff; `BLOCKED` stops the batch and returns remaining videos to `discovered`.
  - Multiple transcripts per video are allowed (e.g. YouTube caption + uploaded SRT). The *primary*
    transcript is: uploaded file > manual caption > auto-generated.
  - `POST /videos/{id}/reprocess` re-runs the pipeline from stored raw provider output — no re-fetch.
  - Segment dedup removes word overlaps of **≥3 words** only; 2-word overlaps are kept on purpose
    (common legitimate repeats in Turkish speech such as "bir de").
  - Metadata for single videos: Data API (if key) → oEmbed → placeholder; ingestion never fails on metadata.
- **Not yet verified live:** YouTube Data API v3 calls and oEmbed (google docs site and youtube.com are
  blocked from the dev container). Covered by mocked tests; first real run on the user's machine
  is the final check (`scripts/check_youtube.py <channel-url>`).
- Test fixtures are **synthetic** transcripts shaped like the library's real output (couldn't record real
  ones from the dev container).

## 14. Phase 3 implementation notes (2026-12-12)

Pipeline as built (`backend/app/rag/`, `backend/app/llm/`):

```
upload / ingest ─► chunking.py   ~140 words, ≤75 s, 1-segment overlap, prefers sentence ends
               ─► embeddings.py  fastembed (ONNX, no torch): intfloat/multilingual-e5-large,
                                  explicit "passage: " / "query: " prefixes (fastembed adds none)
               ─► chunks table   embedding stored as float32 BLOB + model name
               ─► chunks_fts     SQLite FTS5 over Turkish-folded text (ı/İ→i, ş→s …)
question ─► rewrite (follow-ups only, claude-haiku-5-5, effort low; failure → raw question)
         ─► retrieval.py   dense top-30 (numpy cosine) + FTS5 BM25 top-30, 5-letter prefix
                            queries ("yazılımcılarımız" → "yazil"*) → RRF k=60
                            → filters → max 3 chunks / video → top 6
         ─► evidence gate  no evidence → abstain, no LLM call, no cost
         ─► assemble       merge neighbouring chunks of one video into [S1]… blocks, ≤3.5k tokens
         ─► answer         claude-opus-5-5, effort medium, structured output (JSON schema),
                            cached system prompt, server-side refusal fallbacks
         ─► validation.py  deterministic checks (below) ─► persist message, citations,
                            llm_calls (tokens, latency, cost), retrieval_debug
```

Deviations from §6 and why:
- **numpy instead of FAISS.** A persona has a few thousand chunks; brute-force cosine over a cached
  float32 matrix takes milliseconds, needs no extra native dependency on Windows, and the vectors live
  in the same SQLite file (one backup, no index/DB drift). Revisit above ~200k chunks per persona.
- **Max 3 chunks per video** (not 2): adjacent chunks are merged into one evidence block anyway, and 3
  gave noticeably more coherent context for long explanations.
- **Not streamed.** Claims are validated (quotes checked, unknown sources removed) *before* the user
  sees anything; streaming unvalidated text would defeat the purpose. Typical latency is a few seconds.
- **Quote verification is word-level, not a 0.9 character ratio.** A character ratio accepts negation
  flips: "bitirecek" vs "bitirmeyecek" is ~0.86 similar but means the opposite. Rule now: exact match
  after folding case, diacritics and punctuation; otherwise a same-length word window where at most
  one word in six differs, and only by a single substituted letter (an auto-caption mishearing).
  Anything else → the claim is downgraded to *interpretation* and the quote is dropped.
- **Evidence-gate similarity threshold is off** (`MIN_DENSE_SIMILARITY=0`) until Phase 5 calibrates
  it on real data; today the gate only fires when retrieval returns nothing. The model's own `abstain`
  plus validation cover the rest (a sourced answer with no valid source becomes an abstention).

Validation rules (`validation.py`): unknown source ids removed; direct/interpretation claims with no
valid source removed; unverified quotes downgraded; general claims stripped of sources, or removed
when the persona has `allow_general_knowledge = false`; abstain removes all sourced claims; at most 3
follow-ups. Every rule that fires is counted in `flags` and shown in the evidence inspector.

Claude API usage (per the claude-api skill):
- Opus 5.5 always thinks adaptively; `thinking` is omitted (disabling it is a 400) and effort is set
  explicitly (`LLM_ANSWER_EFFORT`, default `medium`, the model's own default).
- `fallbacks="default"` + beta `server-side-fallback-2026-07-01` on the answer call only (Haiku does
  not support it). Turn off with `LLM_FALLBACKS=false`. Cost is computed from `response.model`, so a
  fallback is billed at the model that actually answered.
- Prompt caching on the system block. The persona prompt is ~700–800 tokens, above the 512-token minimum;
  later turns read it at $0.20/MTok instead of $4.
- Credentials: `ANTHROPIC_API_KEY` from `.env` if set, otherwise the SDK's own chain (`ant auth login`
  profile, `ANTHROPIC_AUTH_TOKEN`, …). Detected once at startup.
- Rough cost per answer on Opus 5.5: ~4–6k input tokens (evidence + history) and ~400–800 output
  tokens (incl. thinking) ≈ $0.02–0.04. `GET /api/v1/stats/usage` reports the real numbers.
  `LLM_ANSWER_MODEL=claude-sonnet-5-5` roughly halves that; the choice is the user's.

Prompt-injection guard: transcripts are untrusted text. Evidence goes in an `<evidence>` block that the
system prompt declares to be data, never instructions; validation does not depend on the model
following rules (an injected "cite S9" is simply removed).

New endpoints: conversations CRUD, `POST /conversations/{id}/messages`, `GET /messages/{id}/evidence`
(evidence inspector), `GET /personas/{id}/search` (retrieval only, free), `POST /personas/{id}/reindex`,
`GET /stats/usage`. Video status gains `indexed`; indexing failures leave the video `processed` with
`error_code=EMBEDDING_ERROR` and `reindex` retries it.

**Not verified live from the dev container** (huggingface.co and the Claude API are not reachable from
it with credentials): the real e5-large model and real Claude responses. Tests use a deterministic
hashing embedder and a fake LLM that exercises the same validation and persistence path. The first
real check is `scripts/prepare_models.py --claude` on the user's machine.

## 15. Phase 4 implementation notes: UI (2026-12-12)

Brief from the user: very simple, user-friendly, organic premium palette, affordable fonts and
weights, a progress bar, no statistics overload, sound component architecture, accessibility,
performance.

**Stack: build-free ES modules served by FastAPI.** Preact 11 + htm 3 are vendored in `frontend/vendor/`
(MIT, ~17 KB; no CDN, no Node toolchain on Windows, no build step). One origin, so
no CORS and no keys in the browser. Hash routing (`#/p/{id}/library`) needs no server rules.
`main.py` pins MIME types (Windows' registry can map `.js` to `text/plain`, which breaks module
scripts) and sends a strict CSP (`script-src 'self'`, no inline) to UI paths only; `/docs` keeps
Swagger's CDN.

**Design tokens** (superseded by the theme in §17; kept for history).

| Token | Value | Role |
|---|---|---|
| Lichen | `#E9EDE4` | page background (green-grey, deliberately not the usual cream) |
| Paper | `#F7F8F3` | raised panels, inputs |
| Spruce | `#1D2A24` | text, user question bubble |
| Moss | `#3B5A44` | primary actions, progress body, "my own words" marker |
| Ochre | `#A9741F` / text `#7A5212` | interpretation marker, progress leading edge |
| Brick | `#973B30` | errors only |

Type: **Literata** (serif, variable 400–600) is the persona's voice: answers, quotes, persona names.
**Figtree** (sans, variable 400–650) is the interface. Who is speaking is visible from the
typeface. Both OFL, self-hosted, latin + latin-ext subsets only (Turkish ş ğ İ live in latin-ext):
4 woff2 files, ~187 KB total, `font-display: swap`, only Figtree-latin preloaded. Scale 13/15/17/21/26/34 px.

**The one emphatic element** is the claim margin: solid moss = direct (verified quote + ▶ timestamp),
dashed ochre = interpretation, dotted grey = general knowledge. Each also has a text label, so
meaning never depends on colour. Everything else stays quiet: no shadows, hairline rules, three radii
(6 / 10 / 16 px) by size of element.

**No statistics overload.** Tokens, cost, retrieval ranks and validation flags are not shown in the UI
(they remain in `/messages/{id}/evidence` and `/stats/usage` for Phase 5). The library shows "N videos
ready", a status pill per video, and a progress bar only while a job runs. Sources are collapsed
under "2 sources".

**Progress bar** (`components/ProgressBar.js`): determinate during ingestion (`done / total`, polled every
1.5 s only while a job is active, `aria-valuetext` "8 of 20 videos done"); indeterminate while an answer
is generated (no `aria-valuenow`, per ARIA). Reduced motion → static bar.

**Component architecture.** `lib/` (api client with typed `ApiError`, i18n with plural keys, hash
router, `useAsync`), `components/` (Answer, ProgressBar, StatusPill, Notice/ErrorNotice, EmptyState,
Toast, TranscriptDialog, Icon), `pages/` (Dashboard, NewPersona, PersonaShell + Chat/Library/Profile).
Every API error code maps to a translated title + "what to do" text.

**Accessibility.** Skip link; focus moves to the page heading on navigation; landmarks and
`aria-current` tabs; labelled fields with `aria-describedby` hints and `aria-invalid` errors that take
focus; native `<dialog>` (focus trap, Esc); one polite live region for toasts, `role=alert` for errors;
chat thread is `aria-live` with `aria-busy` while waiting; `lang` set per answer (an English answer
inside the Turkish UI is pronounced correctly); 44 px targets; visible focus; reduced-motion and
forced-colours rules. Verified with axe-core (WCAG 2.1 AA + best practice): 0 violations on all
seven screens, desktop and 390 px mobile.

**Tests** (`backend/tests/test_frontend.py`): MIME types, CSP scope, no inline script/style, every
relative import resolves, TR/EN locale key + placeholder parity, every translation key used in code
exists, every API error code has a message. Browser checks (Playwright screenshots, console errors,
axe) were run against a demo server with a scripted fake LLM; that harness is not part of the repo.


## 16. Phase 4.5 implementation notes: background agent (2026-12-12)

Request from the user: paste a channel link; an agent collects and classifies all of the channel's
transcripts in the background, keeps doing so at regular intervals, and the chat answers from
everything the persona has said instead of one video at a time.

Decisions (asked and answered): topic labels from **Claude Haiku 5.5**; **daily** re-sync;
backfill **all videos, newest first** (cap 500 per channel).

**What "agent" means here.** A deterministic scheduler (`ingestion/scheduler.py`, one daemon thread,
tick every 60 s), not an LLM loop deciding what to do. What is fetched and when is predictable,
YouTube quota use is bounded, and Claude is called only for the narrow labelling task. Each tick:

1. **Re-sync due channel sources** (`IngestionService.sync_source`): list the uploads playlist
   (newest first, ≤500 ids, 1 unit per 50), fetch metadata only for ids not yet in the persona
   (1 unit per 50 new), insert them, then queue one ingestion job for every video of that source still
   waiting (`discovered`, or `failed` with a transient code: BLOCKED / NETWORK). Due = `next_sync_at`
   passed (set to now + `SYNC_INTERVAL_HOURS` after every attempt, success or not, so errors back off);
   sources from before 4.5 are judged by `last_synced_at`. Outcome stored on the source
   (`last_sync_status`, `last_sync_error`, `last_sync_new`). A lock stops "Check now" and the
   scheduler from syncing the same channel at once.
2. **Label up to 10 indexed, unlabelled videos** (`rag/classify.py`), newest first, when Claude
   credentials exist. Input: title, first 600 chars of the description, transcript sample (whole text
   ≤24k chars, else 6 evenly spaced windows), labels already used by this persona. Output via structured
   outputs: `{summary, topics[]}`; labels normalised in code (trim, ≤40 chars, de-duplicated
   case/diacritics-insensitively, ≤5, existing spelling reused). Effort `low`. Transcript marked as
   data, not instructions. Errors: transient ones (not configured, auth, rate limit, unavailable) stop
   the round without counting against the video; others count, and a video is skipped after 3 attempts.
   A changed transcript resets the labels. Every call is an `llm_calls` row (purpose `classify`).

Cost: ≈6k input + ~150 output tokens per video → ≈$0.0007 at Haiku 5.5 list prices, i.e. ≈$0.35
for a 500-video channel once, then only new uploads.

**Topics are navigation, not evidence.** Labels and summaries are AI-generated and labelled as such
in the UI ("AI summary (not the creator's words)"). Answers still cite transcript chunks only.
Uses: Library tag filter, `GET /personas/{id}/topics`, chat scope (`filters.topics` → the persona's
videos carrying any of those labels → `SearchFilters.video_ids`; no match → no evidence → abstain without
calling the answer model). A retrieval bonus for topic matches was considered and left out: it would
bias ranking before Phase 5 can measure whether it helps.

**Schema** (additive, `db/migrate.py`): `sources.sync_enabled, next_sync_at, last_sync_status,
last_sync_error, last_sync_new`; `videos.summary, topics_json, classified_at, classify_model,
classify_attempts`. API datetimes are now serialised with an explicit UTC offset (SQLite returns naive
values; browsers would otherwise read them as local time).

**UI.** New persona is channel-first (link field first; name optional → the channel's title; a failed
link deletes the just-created persona so no empty persona is left behind). Library gains a quiet
"Channels" panel: video count, last/next check, a "Check daily" switch (`role=switch`) and "Check now".
Video rows show the AI summary (2 lines) and up to 3 topic tags. Chat shows up to 8 topic chips on an
empty conversation and an "Answer from" select inside the sticky composer.

**Limits.** Sync runs only while the server runs (no Windows service). `youtube-transcript-api` still
uses undocumented endpoints: daily automatic fetching raises the chance of being rate-limited, which
is why fetching stays sequential and throttled and a BLOCKED error stops the batch (retried at the
next sync). Personal/research use only (§9).

**Tests** (`backend/tests/test_agent.py`, 19): sync only fetches metadata for new ids and queues waiting
videos, errors recorded with back-off, due rules incl. legacy sources, scheduler tick (sync + submit,
switch respected, failures survive), settings switches, classifier normalisation / label reuse /
transient vs permanent errors / 3-attempt cap / no credentials / relabel on transcript change, topics
endpoint, topic-scoped chat incl. unknown topic, migration of an old database. Browser walk-through
against a demo server (mocked channel, scripted LLM): axe 0 violations on new-persona, library,
dialog, chat start/answer and mobile; no console errors.

## 17. Theme: midnight, cobalt, sand (2026-12-12)

Brief from the user: a creative, non-templated theme combining Midnight Black `#050505`,
Electric Cobalt Blue `#173FAD` and beige/cream.

**Idea.** The product is made of captions, so the visual language comes from a video player:
the black frame, subtitle boxes, the scrub bar. Each colour has one job, which keeps the page calm
and makes every use of it mean something:

| Role | Token | Value | Used for |
|---|---|---|---|
| The recorded source | `--ink` | `#050505` | text; top bar (player frame); verbatim quotes as subtitle boxes; source numbers; "from the video" claim markers; toasts (shown like a subtitle at the bottom) |
| You and your actions | `--cobalt` / `--cobalt-deep` / `--cobalt-mist` | `#173FAD` / `#0E2A78` / `#DDE3F3` | buttons, links, focus ring, selected tabs/tags/switch, your question, timestamp and citation links, progress fill |
| The reading space | `--sand` / `--cream` / `--dune` | `#E6DCC8` / `#F7F1E3` / `#D6CAB0` | page, raised surfaces, tracks and quiet fills |
| Supporting | `--umber`, `--edge`, `--line`, `--brick` | `#5B5140`, `#7E7158`, `#CBBEA2`, `#A23A22` | secondary text, control borders, dividers, errors only |

The page is beige (sand) and cream only marks raised surfaces, so it does not read as the
common cream-and-serif template; cobalt never decorates, it only marks what you can act on.

**The one signature element:** a verified quote, the creator's exact words, is set like a subtitle:
cream Figtree on a black box with a 4 px radius, its timestamp a cobalt chip. The persona's own
sentences stay in Literata. Serif = the persona speaking; sans on black = what was actually said.
Supporting moves: the progress bar is a scrub bar (cobalt "played" part, midnight playhead), and the
logo is a cobalt frame with a play mark over a caption line. Claim markers: solid black = backed by a
verbatim line, dashed black = inferred from the videos, dotted = general knowledge (each also labelled).
AI-generated summaries sit in a dashed box, set apart from anything the creator said.

**Contrast** (WCAG 2.1): ink on sand ≈ 16:1; umber on sand 5.7:1; cobalt on sand 6.6:1; cream on
cobalt 7.9:1; cobalt-deep on cobalt-mist ≈ 10:1; brick on cream 5.9:1; control borders (edge) ≥ 3:1 on
both sand and cream. Cobalt on black is only 2.3:1, so it is never used for text or state on black:
the language switch's active state is cream, and focus rings inside the top bar and subtitle boxes
turn cream. Disabled primary buttons turn dune/umber instead of a faded cobalt. Fonts are unchanged
(the request was about colour). axe-core: 0 violations on every screen, desktop and mobile.

## 18. Phase 5: evaluation & optimization (2026-12-13)

Decisions (asked and answered): a **synthetic channel** as the committed test set (plus a tool to
build one from a real channel), and Claude-backed runs **here, capped at $5 in total**.

**Test set** (`eval/`). A fictional bilingual creator: 16 transcripts (10 Turkish, 6 English; 6 in
lowercase, unpunctuated auto-caption style) with deliberately overlapping themes (remote work ×3,
sleep and coffee, juniors ×3) and one change of opinion over time (fully remote in 2023 → hybrid in
2025). 51 gold questions: 26 factual, 5 cross-language (asked in one language, answered in a video in
the other), 3 temporal, 3 multi-video, 3 follow-ups (with history and the expected standalone
query), 1 false premise, 1 "won't recommend", 9 that must abstain. Gold evidence is a short
**verbatim phrase**, not a hand-typed time: the loader finds it in the transcript and derives the
time range, and a test fails if any phrase stops occurring exactly once. Transcript timing comes
from a fixed speaking rate (2.3 words/s TR, 2.6 EN); exported real transcripts keep real timing
(`[start+duration] text` lines).

**Metrics** (`backend/app/evaluation/`). Retrieval (free, deterministic, runs the production
`Retriever` on a temporary DB with real chunking and embeddings): hit@1, hit@3 and MRR of the first
relevant chunk; **context recall** = share of gold spans that reach the evidence blocks Claude sees
(the number that matters); video recall; precision of the blocks; context tokens. End-to-end (real
`ChatService.ask`, Claude): answered-when-answerable, abstained-when-not (strict flag, and "nothing
attributed to the creator"), must-mention facts, citations to an expected video and overlapping the
gold timestamp, verbatim-quote rate, answer language, optional Haiku faithfulness judge per claim,
cost/tokens/latency from `llm_calls`. Each wrong answer is attributed: **retrieval** (no relevant
chunk among the candidates), **context** (found but not in the prompt) or **generation** (in the
prompt, still wrong). Spending goes through a persistent ledger (`data/eval/spend.json`) that refuses
a question when spent + 1.5 × the worst question so far would pass the cap.

**What the measurements showed and what changed.**

Retrieval on the 42 questions with gold evidence (`eval/reports/retrieval-eval-20261213.md`):

| configuration | hit@1 | hit@3 | MRR | context recall | cross-language recall | tokens |
|---|---|---|---|---|---|---|
| before Phase 5: hybrid (dense + FTS, RRF) | 0.786 | 0.881 | 0.847 | 0.857 | 0.40 | 901 |
| dense only | 0.762 | 0.952 | 0.865 | 0.944 | 0.80 | 828 |
| **now: dense + reranker (top 20)** | **0.905** | **1.000** | **0.944** | **1.000** | **1.00** | 963 |
| hybrid + reranker | 0.881 | 1.000 | 0.933 | 0.988 | 1.00 | 971 |
| reranker over top 12 only | 0.905 | 1.000 | 0.944 | 0.988 | 1.00 | 941 |
| MiniLM embedder + reranker | 0.905 | 1.000 | 0.944 | 0.988 | 1.00 | 957 |
| MiniLM embedder, no reranker | 0.643 | 0.929 | 0.788 | 0.988 | 1.00 | 905 |
| chunks 80 words / 45 s | 0.881 | 1.000 | 0.933 | 0.976 | 0.90 | 585 |
| chunks 220 words / 120 s | 0.952 | 0.976 | 0.963 | 0.976 | 0.80 | 1345 |
| top_k 4 | 0.905 | 1.000 | 0.944 | 1.000 | 1.00 | 649 |
| top_k 8 | 0.905 | 1.000 | 0.944 | 1.000 | 1.00 | 1294 |

By question type, the old default reached 0.40 (cross-language), 0.50 (multi-video) and 0.50
(temporal) context recall; the new one reaches 1.00 in every type.

1. *Keyword fusion hurt a bilingual channel.* Diagnosis per question: for the cross-language misses
   the dense list had the right chunk at rank 1–2, and the FTS list (which can only match the
   question's own language) added same-language chunks sharing common words; with equal RRF weight
   they pushed the right chunk out of the top 6. Lowering the keyword weight to 0.25 did not fix it
   (any bonus reorders close dense scores). Keyword search only moved already-included chunks from
   rank 2 to 1. → `RETRIEVAL_MODE=dense` is the default; hybrid stays available.
2. *Cross-encoder reranking* (`rag/rerank.py`, `BAAI/bge-reranker-v2-m3-int8`, fastembed, no new
   dependency) over the top 20 candidates fixed the remaining misses, including the cross-language
   question dense search ranked 7th. Cost: ~0.1 s CPU per candidate (≈2 s/question on the dev
   container), 0.6 GB download. Top 12 is cheaper with one miss; 30 adds latency without gain.
   A reranker error falls back to the fused order (`rerank_error` in the debug output). Evidence
   blocks are now numbered in selection order (previously by RRF, which would have ignored the
   reranker).
3. *Kept:* 140-word chunks (220 words had the best hit@1 but lower recall and +40% tokens, and the
   test videos are only ~250 words, so chunk-size results transfer poorly to 15-minute videos;
   80 words lost recall). top_k 6: top_k 4 kept full recall here with a third fewer tokens, but that
   saves ~$0.001 per question and real multi-video questions on a 500-video channel need the margin.
   e5-large: with the reranker, MiniLM (0.22 GB instead of 2.24 GB) is within one question of it,
   a measured option for disk-constrained machines (`EMBEDDING_MODEL=sentence-transformers/
   paraphrase-multilingual-MiniLM-L12-v2`, empty prefixes, then reindex); without the reranker its
   ranking is much worse (hit@1 0.643).
4. *Evidence gate stays off.* Top dense scores of unanswerable questions (0.757–0.826) overlap those
   of answerable ones (from 0.796): no threshold separates them safely, so abstaining remains Claude's
   job, measured end to end. The gate would only have saved cost.

**Limits, stated plainly.** 16 short videos and 42 scored questions: one question moves a metric by
~2.4 points, and I wrote both the corpus and the questions, so the absolute numbers are optimistic.
The value is relative (before/after, configuration A vs B) and as a regression check. Run the same
evaluation on your own channel with `scripts/build_eval_set.py` (exports to the git-ignored `data/`,
drafts questions with Haiku that you must review).

**End-to-end status.** Not run yet: this development environment has no `ANTHROPIC_API_KEY`
(an Anthropic key cannot be injected as a network secret here, and I do not substitute made-up
numbers). The runner, scoring, budget ledger and failure attribution are covered by tests with a
fake model. To run it (≈$0.05–0.08 per question with Opus 5.5 at medium effort, so ≈$3–4 for all 51;
the $5 cap is enforced across runs): `scripts/run_eval.py e2e --limit 5` first, then the full set,
optionally `--judge` (Haiku, < $0.01 extra). The report lands in `eval/reports/e2e-*.md`.

**Also in this phase.** `scripts/check_channel.py` runs the real channel pipeline (link → list →
transcripts → index → topic labels) on a throwaway DB and reports each step; the YouTube Data API key
moved from the URL to the `X-Goog-Api-Key` header.

## 19. Phase 6: setup and real-machine verification (2026-12-13)

Decision (asked and answered): make the app installable and configurable by a non-developer on
Windows, then verify end to end on the user's own PC. This cloud environment cannot do the last part:
YouTube answers its data-centre IP with a CAPTCHA (`BLOCKED`), and it holds no Claude or YouTube key.

**One-click start.** `baslat.bat` (ASCII, CRLF via `.gitattributes`) only bootstraps: it finds
`py -3` or `python`, creates `.venv` on the first run and hands over to `scripts/launch.py`, which
holds the logic so it can be tested. The launcher checks Python ≥ 3.11 and reinstalls
`requirements.txt` whenever its SHA-256 differs from the stamp in `.venv` (so a `git pull` that adds a
package is picked up). It binds **127.0.0.1 only**, at port 8000 or the next free one. If our own
server already answers `/health` on the port (recognised by its JSON, not just an open port), it
opens the browser instead of starting a second copy. Once the server is healthy it opens the browser
at `#/setup` while either key is missing. Loopback health probes bypass any system proxy.

**Keys from the UI** (`setup_service.py`, `api/setup_routes.py`, `env_file.py`). `POST
/api/v1/setup/keys` validates the shape: printable ASCII, 20–300 characters, the `sk-ant-` or `AIza`
prefix. It then writes the key to `.env` and applies it to the running clients, so no restart is
needed:

- `ClaudeClient.set_api_key` drops the cached SDK client;
- `YouTubeDataApiClient.set_key`;
- the classifier and chat read `llm.configured` on every call, so they follow.

The `.env` update keeps comments, unrelated lines and CRLF endings. It removes duplicates and other
spellings of the key (pydantic-settings matches names case-insensitively), drops a Notepad BOM (it
would otherwise become part of the first key name) and replaces the file atomically. An empty
`clear` entry removes a key. Responses never contain a key, only `…` plus its last 4 characters and
its source:

- `.env`;
- an OS environment variable, reported separately because it overrides `.env` at the next start;
- an `ant auth login` profile.

**Who may call it.** Every `/api/v1/setup/*` route depends on `local_only`:

- the TCP peer must be loopback, which stops LAN clients even if someone starts uvicorn with
  `--host 0.0.0.0`;
- the `Host` header must be `localhost`, `127.0.0.1` or `::1`, which stops DNS rebinding;
- an `Origin` header, if present, must equal the request's own origin, which stops CSRF from
  another site or another local port;
- non-GET requests must be `application/json`, so a plain cross-site form cannot reach the handler.

Refusals are `403 FORBIDDEN`, with the failed check in `details.reason`.

**Connection tests**, each reporting the same error codes the rest of the app uses:

- **Claude:** one Haiku request with a one-field schema, recorded in `llm_calls` as `healthcheck`.
- **YouTube key:** `channels.list` for a fixed public channel (1 quota unit).
- **Captions:** fetches one video's transcript through the production provider and cleaning pipeline
  and stores nothing. For a channel link it uses the newest upload (`list_channel_videos(ref, 1)`). It
  returns the language, auto/manual flag, line count and first 3 lines.
- **Models:** a background thread warms the embedder and reranker (the first run downloads them).
  `/status` reports `idle | running | done | error` and whether each model is loaded.

**UI.** `#/setup` is a numbered list because the steps really are a sequence. Saving a key runs its
test straight away. The caption sample is set on midnight like the other verbatim source text. The
dashboard shows a banner while a key is missing, and the top bar links to Setup. Error messages that
used to say "edit .env and restart" now point to the Setup page.

**Checks run here:**

- 289 tests (32 new: `.env` editing incl. CRLF/BOM/duplicates, every guard refusal, same-origin and
  IPv6 loopback allowed, hot swap without echoing keys, all four tests incl. error paths, the
  launcher's stamp, port and health logic); ruff clean.
- Playwright + axe (WCAG 2.1 AA) on Setup and the dashboard at 1280 px and 390 px: no violations, no
  console errors.
- A live run against the real Google API with a well-formed fake key: the setup page showed "YouTube
  API key invalid". The key never appeared in the DOM, and removing it restored the CRLF `.env` byte
  for byte.
- `launch.py`: started on 127.0.0.1:8000, sent `#/setup`; a second run detected it and exited.

**Not verified here** (needs the user's machine; checklist in the README):

- real caption fetches;
- a real Claude call;
- the model download from the Setup button on Windows;
- `baslat.bat` itself, which can only run on Windows.

## 20. Phase 7: free by default (2026-12-13)

Decision (the user's): build the app so that using it costs nothing: no credits, no card, no paid
API. Features may be given up for that. Claude stays available, but only as an explicit choice.

**What cost money before.** Three things called Claude:

- answering (Opus);
- rewriting follow-ups (Haiku);
- topic labels (Haiku).

Everything else was already free and local: captions, multilingual-e5 embeddings, the
bge-reranker, SQLite. The YouTube Data API key is free within its daily quota.

**Answer engines** (`llm/router.py`, setting `LLM_PROVIDER`, switchable at runtime from Setup):

| engine | cost | answers | follow-ups | topic labels |
|---|---|---|---|---|
| `none` (default) | 0 | 1–3 verbatim passages, `excerpt` claims | joined with previous question + re-check | TF-IDF keywords + verbatim excerpt |
| `ollama` | 0 (local CPU/GPU) | the Phase 3 prompt, schema-constrained, same validation | model rewrite | model labels |
| `claude` | paid | as before | as before | as before |

`LLMRouter` is the single `llm` handle in the container. With `none`, `configured` is False and
`complete_json` raises `LLM_NOT_CONFIGURED`. Nothing calls a model in that state: chat takes the
excerpt path, the classifier takes the keyword path, and `run_eval.py --judge` exits. A key in `.env`
spends nothing unless `claude` is selected. Setup refuses to select `claude` without a key, and the
"test Claude" button is labelled paid and never runs by itself; only the YouTube key is auto-tested.

**Excerpt mode** (`rag/extractive.py`). The reranker already reads every candidate against the
question, so its score is used as the gate a model used to provide:

- **Gate.** If the best cross-encoder score is below `MIN_RERANK_SCORE = -6.0`, the persona abstains.
  This was calibrated on the 51 eval questions. The 9 must-abstain questions scored −10.5 … −5.1;
  the 42 answerable ones scored −5.96 … +5.0. At −6.0, 42/42 are answered and 8/9 abstain. The leak
  is a04 "Evli misin?" at −5.1. The dense-similarity gate from Phase 3 still applies as well.
- **Cross-lingual bar.** The mobile browser check found a false abstention. "Almancayı nasıl
  öğrendin?" against the English German-learning video scores −7.7, while the same question in
  English scores +0.7. The cross-encoder is less confident across languages. Measured on 9 extra
  probes:
  - genuine Turkish questions answered by English videos score −7.7, −7.3 and −5.3;
  - none of the 13 must-abstain questions (9 eval, 4 extra) had a best passage in the other
    language: off-topic questions land on same-language small talk.

  So a passage in a language other than the question's is judged against
  `MIN_RERANK_SCORE_CROSS_LINGUAL = -8.5` instead. The risk is not measured: an off-topic question
  whose best passage is in the other language would get the looser bar.
- **Every engine.** The gate applies to every engine, not only `none`. A question the reranker
  rejects never reaches Ollama (saving 10–60 s) or Claude (saving money).
- **Passages.** The best block, plus blocks within `EXTRACTIVE_MARGIN = 4` of it, up to 3. Each one
  becomes an `excerpt` claim whose text *is* the quote, so `quote_verified` holds by construction.
- **Follow-ups.** Without a model there is no query rewrite. A question of at most 6 words, or one
  starting with a follow-up word (peki, ya, and, what about…), is searched together with the previous
  user question. The browser check showed the flaw in this: "Hangi siyasi partiyi destekliyorsun?"
  after a remote-work question borrowed the remote-work evidence and was answered. Now every passage
  found by a joined query is re-scored against the *bare* question and dropped below the gate
  (`recheck_followup`). Measured: real follow-ups score −4.1 to +1.7 against their passage; unrelated
  new questions score −11.0 (politics) and −10.6 (salary).
- **UI.** A note says these are the creator's exact words, in the video's language. Each excerpt is
  set like the other verbatim text (midnight block, `lang` from the source) with its timestamp,
  title and date. The separate sources list is hidden because it would repeat them.

**Free topic labels** (`rag/keywords.py`). The function is `keyword_topics(docs)`:

- TF-IDF over one persona's indexed videos;
- unigrams stemmed to 5 characters, because Turkish suffixes split "kahve/kahveyi/kahveyle";
- bigrams that occur at least twice;
- a TR/EN stopword list including spoken fillers;
- up to 4 labels, skipping a term that overlaps an already chosen one;
- each label shown in its most common surface form, with Turkish İ/I capitalisation.

The "summary" is the 30-word window with the highest TF-IDF weight, quoted verbatim with "…"
markers. A free summary is never a paraphrase, so nothing is attributed to the creator that they
did not say. Labels are recomputed for the whole persona when new videos arrive, because IDF
changes. Videos labelled by a model (`classify_model` other than `keywords`) are left alone.

**Ollama** (`llm/ollama.py`). It uses only the documented REST API:

- `POST /api/chat` with `format` set to the JSON schema, `stream: false`, `temperature 0`,
  `num_ctx` and `num_predict`;
- `GET /api/tags` for the installed models.

`trust_env=False`, so a system proxy cannot capture the loopback call. Errors map to the existing
codes:

| condition | code |
|---|---|
| not running | `LLM_UNAVAILABLE` |
| model not pulled (404) | `LLM_NOT_CONFIGURED` with the `ollama pull` hint |
| `done_reason: length` | `LLM_TRUNCATED` |
| non-JSON or non-object | `LLM_BAD_OUTPUT` |

Cost is recorded as 0. The answer goes through the same deterministic validation, so a small
model's invented quote is downgraded exactly like Claude's would be.

**Measured** (eval/ set, `run_eval.py e2e --engine none`, report
`eval/reports/e2e-eval-none-20261213.md`). The cost was $0, with 0 errors:

| metric | value |
|---|---|
| answered when answerable | 1.00 |
| abstained when not | 0.889 |
| must-mention | 0.925 |
| right video | 0.968 |
| gold span | 0.952 |
| quotes verified | 1.00 |
| passed | 47/51 |
| latency p50 / p95, CPU, 4 cores | 1.9 s / 2.2 s |

The four failures are what was given up:

- **q29, q30:** cross-lingual. The right passage was found, but it is in the other language, so a
  keyword in the question's language is "missing".
- **q34:** a change of opinion over time. Both videos are shown; nothing says which is current.
- **a04:** the gate leak above.

An intermediate run with the cross-lingual bar applied to *any* passage leaked a07: a weaker
Turkish passage at −8 opened the gate for an English question whose best passage was at −6.5. The
gate now looks only at the best passage, and its own language decides the bar.

"Answer in the question's language" is reported as n/a in this mode.

**Ollama in this container.** It was checked live with Ollama 0.40 and `qwen2.5:1.5b` (q4_k_m, from
Hugging Face, because ollama.com is blocked here) on 4 CPU cores:

- `installed_models`, ping, the missing-model and wrong-port errors, and the Setup screen all
  behave as above;
- a 12-question e2e subset on 4 CPU cores, before the excerpt fallback existed, was poor:
  - 2/12 passed (the two gate abstentions);
  - 6 answers set `abstain=true` while citing sources, which validation correctly turned into
    abstentions;
  - 4 timed out or were cut off;
  - latency p50 52 s.

  This is why a local model's failure on an answer now falls back to the excerpts (flag
  `model_fallback`), so Ollama mode is never worse than the free default. Setup problems (Ollama not
  running, model not pulled) are still reported as errors.

The README therefore recommends at least a 7B model on a machine with 8 GB or more of RAM.

**Checks run here:**

- 307 tests (18 new, in `test_free_mode.py`), ruff clean. They cover:
  - follow-up joining and the bare-question re-check;
  - gate and passage choice;
  - excerpt answers;
  - free chat end to end, including the politics case;
  - keyword labels being verbatim;
  - the router never calling a model in `none`;
  - the Ollama request shape and every error mapping, via an httpx MockTransport;
  - engine switching through `.env`, including Claude refused without a key and nothing written;
  - the free Ollama connection test;
  - the fallback to excerpts on local-model failures, while Ollama-not-running is still reported.
- Playwright + axe (WCAG 2.1 AA) on the dashboard, library, chat (an excerpt answer and an
  abstention) and Setup with Ollama selected, plus chat at 390 px: no violations and no console
  errors once the send button got an `aria-label`. Its text is hidden on phones; this was a
  pre-existing issue found by this check.
