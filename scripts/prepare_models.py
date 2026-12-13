"""One-time setup: download the embedding + reranker models and check Claude credentials.

Run this once after installing, before adding videos. Otherwise the first indexing run
downloads the models (multilingual-e5-large ≈ 2.2 GB, bge-reranker-v2-m3-int8 ≈ 0.6 GB)
in the middle of an upload or the first question.

    .venv\\Scripts\\python scripts\\prepare_models.py
    .venv\\Scripts\\python scripts\\prepare_models.py --claude   (also sends ONE tiny request
                                                              to the fast model; costs < $0.001)
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.config import get_settings  # noqa: E402
from app.errors import AppError  # noqa: E402
from app.llm.base import LLMRequest  # noqa: E402
from app.llm.claude import ClaudeClient  # noqa: E402
from app.rag.embeddings import build_embedder  # noqa: E402
from app.rag.rerank import build_reranker  # noqa: E402


def check_embeddings(settings) -> bool:
    print(f"Embedding backend: {settings.embedding_backend}  model: {settings.embedding_model}")
    print(f"Model cache:       {settings.model_cache_dir}")
    t0 = time.perf_counter()
    try:
        emb = build_embedder(settings)
        q = emb.embed_query("Yapay zeka hakkında ne düşünüyorsun?")
        p = emb.embed_passages(["Bence yapay zeka yazılımcıların işini bitirmeyecek.",
                                "Bugün menemen tarifimi paylaşıyorum."])
    except AppError as exc:
        print(f"  FAILED [{exc.code.value}] {exc.message}")
        return False
    sims = p @ q
    print(f"  OK in {time.perf_counter() - t0:.1f}s, dim={q.shape[0]}, "
          f"similarity relevant={sims[0]:.3f} vs unrelated={sims[1]:.3f}")
    if sims[0] <= sims[1]:
        print("  WARNING: the relevant passage did not score higher; check the model settings")
    return True


def check_reranker(settings) -> bool:
    reranker = build_reranker(settings)
    if reranker is None:
        print("Reranker:          off (RERANK_MODEL is empty)")
        return True
    print(f"Reranker:          {reranker.name}")
    t0 = time.perf_counter()
    try:
        s = reranker.scores("Yapay zeka hakkında ne düşünüyorsun?",
                            ["Bence yapay zeka yazılımcıların işini bitirmeyecek.",
                             "Bugün menemen tarifimi paylaşıyorum."])
    except AppError as exc:
        print(f"  FAILED [{exc.code.value}] {exc.message}")
        return False
    print(f"  OK in {time.perf_counter() - t0:.1f}s, relevant={s[0]:.2f} vs unrelated={s[1]:.2f}")
    return True


def check_claude(settings, call: bool) -> bool:
    key = settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else None
    client = ClaudeClient(key, timeout=30, max_retries=1)
    if not client.configured:
        print("Claude: no credentials. Run `ant auth login` (or set ANTHROPIC_API_KEY in .env).")
        return False
    print("Claude: credentials found (" + ("ANTHROPIC_API_KEY" if key else "SDK profile") + ")")
    if not call:
        return True
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"],
              "additionalProperties": False}
    try:
        res = client.complete_json(LLMRequest(
            purpose="healthcheck", model=settings.llm_fast_model, system="Reply with ok=true.",
            messages=[{"role": "user", "content": "ping"}], schema=schema, max_tokens=1000,
            effort="low", cache_system=False))
    except AppError as exc:
        print(f"  FAILED [{exc.code.value}] {exc.message}")
        return False
    cost = f"${res.cost_usd:.6f}" if res.cost_usd is not None else "unknown"
    print(f"  OK: {res.model} answered {res.data} in {res.latency_ms} ms, cost {cost}")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--claude", action="store_true", help="send one tiny test request to Claude")
    args = ap.parse_args()
    settings = get_settings()
    ok = check_embeddings(settings)
    ok = check_reranker(settings) and ok
    ok = check_claude(settings, args.claude) and ok
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
