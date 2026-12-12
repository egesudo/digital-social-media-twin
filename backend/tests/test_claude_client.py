"""ClaudeClient against a fake SDK object: request shape, parsing, errors, cost.

The fake records the exact kwargs passed to `messages.create`, so these tests pin the
request format the claude-api skill prescribes (structured outputs via
output_config.format, explicit effort, cached system prompt, fallbacks on Opus only).
"""

import json
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from app.errors import AppError, ErrorCode
from app.llm.base import LLMRequest, LLMUsage, estimate_cost
from app.llm.claude import FALLBACK_BETA, ClaudeClient, map_anthropic_error

SCHEMA = {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"],
          "additionalProperties": False}


def _response(text='{"q": "ok"}', stop="end_turn", model="claude-opus-5-5", **usage):
    u = {"input_tokens": 1000, "output_tokens": 200, "cache_read_input_tokens": 0,
         "cache_creation_input_tokens": 0, **usage}
    return SimpleNamespace(stop_reason=stop, stop_details=None, model=model,
                           content=[SimpleNamespace(type="thinking", thinking=""),
                                    SimpleNamespace(type="text", text=text)],
                           usage=SimpleNamespace(**u))


class FakeSDK:
    def __init__(self, response=None, exc=None):
        self.calls: list[tuple[str, dict]] = []
        self._response, self._exc = response or _response(), exc
        self.messages = SimpleNamespace(create=self._make("messages"))
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._make("beta")))

    def _make(self, kind):
        def create(**kwargs):
            self.calls.append((kind, kwargs))
            if self._exc:
                raise self._exc
            return self._response
        return create


def _req(**kw):
    base = dict(purpose="answer", model="claude-opus-5-5", system="SYS",
                messages=[{"role": "user", "content": "hi"}], schema=SCHEMA, effort="medium",
                allow_fallback=True)
    return LLMRequest(**{**base, **kw})


def test_answer_request_shape_on_opus():
    sdk = FakeSDK()
    res = ClaudeClient("k", client=sdk).complete_json(_req())
    kind, params = sdk.calls[0]
    assert kind == "beta"  # fallbacks need the beta endpoint
    assert params["betas"] == [FALLBACK_BETA] and params["fallbacks"] == "default"
    assert params["model"] == "claude-opus-5-5" and params["max_tokens"] == 16000
    assert params["system"] == [{"type": "text", "text": "SYS", "cache_control": {"type": "ephemeral"}}]
    assert params["output_config"] == {"format": {"type": "json_schema", "schema": SCHEMA},
                                       "effort": "medium"}
    assert "thinking" not in params        # Opus 5.5: always adaptive, can't be disabled
    assert "temperature" not in params     # rejected on current models
    assert res.data == {"q": "ok"} and res.model == "claude-opus-5-5"


def test_rewrite_on_haiku_uses_plain_endpoint_without_fallbacks():
    sdk = FakeSDK(response=_response(model="claude-haiku-5-5"))
    ClaudeClient("k", client=sdk).complete_json(
        _req(purpose="rewrite", model="claude-haiku-5-5", effort="low", cache_system=False))
    kind, params = sdk.calls[0]
    assert kind == "messages" and "fallbacks" not in params and "betas" not in params
    assert "cache_control" not in params["system"][0]


def test_fallbacks_can_be_disabled():
    sdk = FakeSDK()
    ClaudeClient("k", client=sdk, enable_fallbacks=False).complete_json(_req())
    assert sdk.calls[0][0] == "messages"


def test_usage_and_cost_use_the_model_that_served():
    sdk = FakeSDK(response=_response(model="claude-opus-4-8", cache_read_input_tokens=5000))
    res = ClaudeClient("k", client=sdk).complete_json(_req())
    assert res.model == "claude-opus-4-8"
    assert res.usage == LLMUsage(1000, 200, 5000, 0)
    assert res.cost_usd == estimate_cost("claude-opus-4-8", res.usage)


def test_cost_formula():
    # Opus 5.5: $4 in, $20 out, $0.20 cache read, 1.25x input for cache writes (per 1M)
    u = LLMUsage(input_tokens=1_000_000, output_tokens=100_000, cache_read_tokens=1_000_000,
                 cache_write_tokens=1_000_000)
    assert estimate_cost("claude-opus-5-5", u) == pytest.approx(4 + 2 + 0.2 + 5)
    assert estimate_cost("unknown-model", u) is None


@pytest.mark.parametrize("response,code", [
    (_response(stop="refusal"), ErrorCode.LLM_REFUSED),
    (_response(stop="max_tokens"), ErrorCode.LLM_TRUNCATED),
    (_response(text="not json"), ErrorCode.LLM_BAD_OUTPUT),
])
def test_bad_responses(response, code):
    with pytest.raises(AppError) as ei:
        ClaudeClient("k", client=FakeSDK(response=response)).complete_json(_req())
    assert ei.value.code == code


def test_no_credentials_means_not_configured():
    c = ClaudeClient(None, sdk_credentials=False)
    assert not c.configured
    with pytest.raises(AppError) as ei:
        c.complete_json(_req())
    assert ei.value.code == ErrorCode.LLM_NOT_CONFIGURED
    assert "ant auth login" in ei.value.message


def test_credentials_source(monkeypatch):
    made = []
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: made.append(kw) or FakeSDK())
    # `ant auth login` profile: zero-credential constructor, the SDK resolves it
    c = ClaudeClient(None, sdk_credentials=True, timeout=5, max_retries=1)
    assert c.configured
    c.complete_json(_req())
    assert made[-1] == {"timeout": 5, "max_retries": 1}
    # an explicit key wins and is passed through
    ClaudeClient("sk-test", timeout=5, max_retries=1).complete_json(_req())
    assert made[-1] == {"api_key": "sk-test", "timeout": 5, "max_retries": 1}


def test_profile_detection_never_crashes(monkeypatch):
    import anthropic.lib.credentials as creds

    def boom():
        raise ValueError("corrupt profile")
    monkeypatch.setattr(creds, "default_credentials", boom)
    assert ClaudeClient(None).configured is False


REQ = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def _status(cls, code):
    return cls(f"err {code}", response=httpx2.Response(code, request=REQ), body=None)


@pytest.mark.parametrize("exc,code", [
    (_status(anthropic.AuthenticationError, 401), ErrorCode.LLM_AUTH),
    (_status(anthropic.PermissionDeniedError, 403), ErrorCode.LLM_AUTH),
    (_status(anthropic.RateLimitError, 429), ErrorCode.LLM_RATE_LIMITED),
    (_status(anthropic.BadRequestError, 400), ErrorCode.LLM_ERROR),
    (_status(anthropic.NotFoundError, 404), ErrorCode.LLM_ERROR),
    (_status(anthropic.InternalServerError, 500), ErrorCode.LLM_UNAVAILABLE),
    (anthropic.APITimeoutError(request=REQ), ErrorCode.LLM_UNAVAILABLE),
    (anthropic.APIConnectionError(request=REQ), ErrorCode.LLM_UNAVAILABLE),
])
def test_error_mapping(exc, code):
    assert map_anthropic_error(exc).code == code
    with pytest.raises(AppError) as ei:
        ClaudeClient("k", client=FakeSDK(exc=exc)).complete_json(_req())
    assert ei.value.code == code


def test_schema_is_serialisable():
    from app.rag.prompts import ANSWER_SCHEMA, REWRITE_SCHEMA
    for schema in (ANSWER_SCHEMA, REWRITE_SCHEMA):
        json.dumps(schema)
        assert schema["additionalProperties"] is False
