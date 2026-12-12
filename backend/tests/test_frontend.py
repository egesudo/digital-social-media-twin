"""Phase 4 UI: served correctly, and its static structure is consistent.

The UI is build-free ES modules, so these checks stand in for a bundler: every import
resolves to a real file, every translation key used in code exists in both languages,
and the server sends the MIME types / headers browsers require.
"""

import json
import re
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
JS_FILES = sorted((FRONTEND / "src").rglob("*.js"))
LOCALES = {lang: json.loads((FRONTEND / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
           for lang in ("tr", "en")}


def test_index_and_modules_served_with_browser_safe_types(client):
    r = client.get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert '<script type="module" src="/src/app.js">' in r.text
    for path, ctype in (("/src/app.js", "text/javascript"), ("/vendor/preact.mjs", "text/javascript"),
                        ("/assets/styles.css", "text/css"), ("/locales/tr.json", "application/json"),
                        ("/assets/fonts/figtree-latin.woff2", "font/woff2"),
                        ("/assets/icon.svg", "image/svg+xml")):
        res = client.get(path)
        assert res.status_code == 200, path
        assert res.headers["content-type"].startswith(ctype), (path, res.headers["content-type"])


def test_ui_gets_csp_but_api_and_docs_do_not(client):
    csp = client.get("/").headers["content-security-policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "unsafe-inline" not in csp
    assert "content-security-policy" not in client.get("/api/v1/health").headers
    assert "content-security-policy" not in client.get("/docs").headers  # Swagger needs its CDN


def test_no_inline_scripts_or_styles_in_index():
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), "inline script would violate the CSP"
    assert "style=" not in html and "<style" not in html


@pytest.mark.parametrize("js", JS_FILES, ids=lambda p: str(p.relative_to(FRONTEND)))
def test_relative_imports_resolve(js):
    src = js.read_text(encoding="utf-8")
    for spec in re.findall(r"""(?:^|\n)\s*(?:import|export)\s[^;]*?from\s+['"]([^'"]+)['"]""", src):
        assert spec.startswith("."), f"bare import {spec!r} in {js.name} (no bundler/import map)"
        assert (js.parent / spec).resolve().exists(), f"{js.name}: {spec} not found"


def test_vendored_hooks_import_vendored_preact():
    hooks = (FRONTEND / "vendor" / "preact-hooks.mjs").read_text(encoding="utf-8")
    assert re.findall(r'from\s*"([^"]+)"', hooks) == ["./preact.mjs"]


def test_locales_have_identical_keys_and_no_empty_strings():
    tr, en = LOCALES["tr"], LOCALES["en"]
    assert set(tr) == set(en), set(tr) ^ set(en)
    assert all(v.strip() for d in (tr, en) for v in d.values())
    for k in tr:  # placeholders must match, or one language shows "{n}" literally
        assert set(re.findall(r"\{(\w+)\}", tr[k])) == set(re.findall(r"\{(\w+)\}", en[k])), k


def test_every_static_translation_key_exists():
    keys = set(LOCALES["tr"])
    bases = {k.rsplit("_", 1)[0] for k in keys if k.endswith(("_one", "_other"))}
    missing = []
    for js in JS_FILES:
        for key in re.findall(r"\bt\(\s*'([a-zA-Z0-9_.]+)'", js.read_text(encoding="utf-8")):
            if key not in keys and key not in bases:
                missing.append(f"{js.name}: {key}")
    assert not missing


def test_every_api_error_code_has_a_message():
    from app.errors import ErrorCode
    keys = set(LOCALES["tr"])
    no_text = [c.value for c in ErrorCode if f"err.{c.value}.title" not in keys]
    # PARSE_ERROR and the YouTube-side codes are shown per video (video.err.*) instead
    per_video = {f"video.err.{c}" for c in ("PARSE_ERROR", "VIDEO_UNAVAILABLE", "AGE_RESTRICTED", "NO_TRANSCRIPT")}
    assert per_video <= keys
    assert set(no_text) <= {"PARSE_ERROR", "VIDEO_UNAVAILABLE", "AGE_RESTRICTED", "NO_TRANSCRIPT"}, no_text
