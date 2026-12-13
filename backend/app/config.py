"""Application settings, loaded from environment variables / `.env`.

Secrets are typed as `SecretStr` so they never appear in logs or reprs by accident.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/config.py -> project root is two levels above `app`
PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- storage ---
    data_dir: Path = PROJECT_ROOT / "data"
    env_path: Path = PROJECT_ROOT / ".env"  # where the setup screen stores API keys
    database_url: str | None = None  # default: sqlite file inside data_dir

    # --- credentials (server-side only, never sent to the frontend) ---
    youtube_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None  # used from Phase 3

    # --- ingestion behaviour ---
    transcript_languages: str = "tr,en"  # priority order, comma separated
    fetch_delay_seconds: float = 1.5  # politeness delay between YouTube requests
    network_retries: int = 3
    max_channel_videos: int = 500  # newest first; hard cap 500 per channel
    max_upload_mb: int = 5
    start_worker: bool = True  # tests disable the background thread

    # --- background agent (Phase 4.5): channel re-sync + topic labelling ---
    sync_enabled: bool = True          # re-check channel sources for new uploads
    sync_interval_hours: float = 24.0  # per source; runs only while the server runs
    scheduler_tick_seconds: float = 60.0
    classify_enabled: bool = True      # topic labels + one-line summary per video
    llm_classify_model: str = "claude-haiku-5-5"
    classify_batch_size: int = 10      # videos per scheduler tick
    classify_sample_chars: int = 24000  # transcript excerpt sent per video (≈6k tokens)

    # --- embeddings (Phase 3) ---
    embedding_backend: str = "fastembed"  # fastembed | hashing (offline, lexical-only fallback)
    embedding_model: str = "intfloat/multilingual-e5-large"
    embedding_query_prefix: str = "query: "      # e5 models are trained with these prefixes
    embedding_passage_prefix: str = "passage: "
    embedding_threads: int | None = None

    # --- answer engine (Phase 7: free by default) ---
    # none   = free excerpt mode: no language model; answers are verbatim transcript excerpts
    # ollama = free local model (https://ollama.com) on this computer
    # claude = paid Claude API; used only when chosen here, a key alone never spends money
    llm_provider: Literal["none", "ollama", "claude"] = "none"
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = ""             # e.g. qwen2.5:7b; must be pulled with `ollama pull`
    ollama_num_ctx: int = 8192         # Ollama's default window would cut off the rules
    ollama_timeout_seconds: float = 300.0
    # Abstention without a model: the top reranker score (bge-reranker-v2-m3) of the best
    # candidate. On the 51-question eval set −6.0 kept all 42 answerable questions and
    # stopped 8 of 9 unanswerable ones. Applies in every mode (it also saves model calls).
    min_rerank_score: float = -6.0
    min_rerank_score_cross_lingual: float = -8.5  # passage in the other language than the question
    extractive_max_passages: int = 3
    extractive_margin: float = 4.0     # show further passages only within this of the best

    # --- Claude (Phase 3) ---
    llm_answer_model: str = "claude-opus-5-5"
    llm_answer_effort: str = "medium"  # low | medium | high | xhigh | max
    llm_fast_model: str = "claude-haiku-5-5"  # follow-up question rewriting
    llm_fallbacks: bool = True  # server-side refusal fallback (Opus/Sonnet/Fable only)
    llm_timeout_seconds: float = 90.0
    llm_max_retries: int = 2

    # --- chunking & retrieval (Phase 3; tuned in Phase 5) ---
    chunk_target_words: int = 140
    chunk_max_seconds: float = 75.0
    chunk_overlap_segments: int = 1
    retrieval_candidates: int = 30   # per retriever (dense and keyword) before fusion
    retrieval_top_k: int = 6         # evidence blocks given to the LLM
    retrieval_max_per_video: int = 3
    # Phase 5: dense-only beat hybrid on the eval set (context recall 0.857 → 0.944,
    # cross-language 0.40 → 0.80); keyword fusion pushed other-language evidence out.
    retrieval_mode: Literal["hybrid", "dense", "keyword"] = "dense"
    keyword_weight: float = 1.0      # weight of the keyword list in rank fusion (dense = 1)
    # Phase 5: cross-encoder reranking of the top N fused candidates; "" turns it off.
    rerank_model: str = "BAAI/bge-reranker-v2-m3-int8"
    rerank_candidates: int = 20
    context_token_budget: int = 3500
    history_turns: int = 4
    min_dense_similarity: float = 0.0  # 0 = gate disabled; calibrate per model in Phase 5

    log_level: str = "INFO"

    @property
    def model_cache_dir(self) -> Path:
        return self.data_dir / "models"

    @property
    def language_list(self) -> list[str]:
        return [c.strip().lower() for c in self.transcript_languages.split(",") if c.strip()]

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{(self.data_dir / 'app.db').as_posix()}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
