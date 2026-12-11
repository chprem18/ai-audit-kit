"""Minimal HTTP helpers built on urllib (stdlib only)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request

USER_AGENT = "ai-audit-kit/0.1 (+https://example.invalid/ai-audit-kit)"


class FetchResult:
    def __init__(self, url: str, status: int | None, headers: dict, text: str, error: str | None = None):
        self.url = url
        self.status = status
        self.headers = headers or {}
        self.text = text or ""
        self.error = error

    @property
    def ok(self) -> bool:
        return self.status is not None and 200 <= self.status < 300


def fetch(url: str, timeout: float = 15.0) -> FetchResult:
    """GET a URL. Never raises; failures come back as FetchResult.error."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            charset = resp.headers.get_content_charset() or "utf-8"
            return FetchResult(url, resp.status, dict(resp.headers.items()), raw.decode(charset, "replace"))
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", "replace")
        except Exception:
            body = ""
        return FetchResult(url, e.code, dict(e.headers.items()) if e.headers else {}, body)
    except Exception as e:  # DNS, TLS, timeout, etc.
        return FetchResult(url, None, {}, "", error=f"{type(e).__name__}: {e}")


def post_json(url: str, payload: dict, headers: dict | None = None, timeout: float = 60.0) -> dict:
    """POST JSON and return the parsed JSON response. Raises on failure."""
    data = json.dumps(payload).encode("utf-8")
    hdrs = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def chat_completion(base_url: str, model: str, messages: list[dict], api_key: str | None = None,
                    timeout: float = 60.0) -> str:
    """Call an OpenAI-compatible /chat/completions endpoint, return text."""
    url = base_url.rstrip("/") + "/chat/completions"
    headers = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {"model": model, "messages": messages, "temperature": 0}
    data = post_json(url, payload, headers=headers, timeout=timeout)
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"endpoint returned no choices: {str(data)[:300]}")
    return (choices[0].get("message") or {}).get("content") or ""
