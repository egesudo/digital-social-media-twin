"""Shared test fixtures. No test touches the real network."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from youtube_transcript_api import FetchedTranscript, FetchedTranscriptSnippet

from app.config import Settings
from app.container import build_container
from app.errors import AppError
from app.ingestion.providers.base import RawSegment, RawTranscript
from app.llm.base import LLMRequest, LLMResult, LLMUsage, estimate_cost
from app.main import create_app
from app.rag.embeddings import HashingEmbedder

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


# ---- fakes for youtube-transcript-api ---------------------------------------------------
class FakeTrack:
    """Duck-types youtube_transcript_api.Transcript, returning a *real* FetchedTranscript."""

    def __init__(self, video_id, language_code, language, is_generated, snippets=None, exc=None):
        self.video_id = video_id
        self.language_code = language_code
        self.language = language
        self.is_generated = is_generated
        self._snippets = snippets or [{"text": "hello", "start": 0.0, "duration": 1.0}]
        self._exc = exc

    def fetch(self, preserve_formatting: bool = False) -> FetchedTranscript:
        if self._exc:
            raise self._exc
        return FetchedTranscript(
            snippets=[FetchedTranscriptSnippet(**s) for s in self._snippets],
            video_id=self.video_id, language=self.language,
            language_code=self.language_code, is_generated=self.is_generated)


class FakeYTApi:
    def __init__(self, tracks=None, list_exc=None):
        self.tracks = tracks or []
        self.list_exc = list_exc
        self.calls: list[str] = []

    def list(self, video_id):
        self.calls.append(video_id)
        if self.list_exc:
            raise self.list_exc
        return iter(self.tracks)


def track_from_fixture(name: str) -> FakeTrack:
    d = load_fixture(name)
    return FakeTrack(d["video_id"], d["language_code"], d["language"], d["is_generated"],
                     d["snippets"])


# ---- fake provider for API / worker tests ----------------------------------------------
class FakeProvider:
    name = "youtube_transcript_api"
    source_type = "youtube_caption"

    def __init__(self):
        self.responses: dict[str, list] = {}  # video_id -> queue of RawTranscript | Exception
        self.calls: list[str] = []

    def set(self, video_id: str, *results) -> None:
        self.responses[video_id] = list(results)

    def fetch(self, video_id, languages):
        self.calls.append(video_id)
        queue = self.responses.get(video_id)
        if not queue:
            from app.errors import ErrorCode
            raise AppError(ErrorCode.NO_TRANSCRIPT, "no fake response configured")
        result = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(result, Exception):
            raise result
        return result


def raw_from_fixture(name: str, video_id: str | None = None) -> RawTranscript:
    d = load_fixture(name)
    return RawTranscript(
        video_id=video_id or d["video_id"], language_code=d["language_code"],
        language_name=d["language"], is_generated=d["is_generated"],
        provider="youtube_transcript_api", source_type="youtube_caption",
        segments=[RawSegment(**s) for s in d["snippets"]])


# ---- mocked HTTP (oEmbed + YouTube Data API) ------------------------------------------
class MockHttp:
    """Routes httpx requests to handlers keyed by URL path suffix."""

    def __init__(self):
        self.handlers: dict[str, callable] = {}
        self.requests: list[httpx.Request] = []

    def on(self, path_suffix: str, handler) -> None:
        self.handlers[path_suffix] = handler

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        for suffix, handler in self.handlers.items():
            if request.url.path.endswith(suffix):
                return handler(request)
        return httpx.Response(404, json={"error": "not mocked"})

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


@pytest.fixture
def mock_http() -> MockHttp:
    http = MockHttp()
    http.on("/oembed", lambda req: httpx.Response(200, json={
        "title": "oEmbed title", "author_name": "Test Channel",
        "thumbnail_url": "https://i.ytimg.com/vi/x/hqdefault.jpg"}))
    return http


@pytest.fixture
def fake_provider() -> FakeProvider:
    return FakeProvider()


# ---- fake LLM ----------------------------------------------------------------------------
class FakeLLM:
    """Records requests; answers via `handler(req) -> dict` or raises a queued exception."""

    provider = "fake"

    def __init__(self):
        self.requests: list[LLMRequest] = []
        self.handler = self.default_handler
        self.raise_next: Exception | None = None
        self.configured = True

    @staticmethod
    def default_handler(req: LLMRequest) -> dict:
        if req.purpose == "rewrite":
            return {"query": "rewritten: " + req.messages[-1]["content"].split("Latest message:")[-1].strip()}
        if req.purpose == "classify":
            return {"summary": "The video is about a topic.", "topics": ["General"]}
        return {"answer_language": "en", "abstain": True, "claims": [], "followups": []}

    def complete_json(self, req: LLMRequest) -> LLMResult:
        self.requests.append(req)
        if self.raise_next is not None:
            exc, self.raise_next = self.raise_next, None
            raise exc
        usage = LLMUsage(input_tokens=1200, output_tokens=150, cache_read_tokens=800)
        return LLMResult(data=self.handler(req), model=req.model, usage=usage, latency_ms=7,
                         cost_usd=estimate_cost(req.model, usage), provider="fake")

    def answer_requests(self) -> list[LLMRequest]:
        return [r for r in self.requests if r.purpose == "answer"]


@pytest.fixture
def fake_llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def make_client(tmp_path, fake_provider, mock_http, fake_llm):
    def _make(reranker=None, **settings_overrides):
        opts = {"data_dir": tmp_path, "start_worker": False, "fetch_delay_seconds": 0,
                "youtube_api_key": None, "rerank_model": "", **settings_overrides}
        settings = Settings(_env_file=None, **opts)
        container = build_container(settings, transcript_provider=fake_provider,
                                    http_client=mock_http.client(), sleep=lambda s: None,
                                    embedder=HashingEmbedder(), llm=fake_llm, reranker=reranker)
        app = create_app(settings, container)
        client = TestClient(app)
        client.container = container
        return client
    return _make


@pytest.fixture
def client(make_client):
    return make_client()
