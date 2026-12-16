"""Minimal streaming client for llama.cpp `llama-server` (OpenAI-compatible /v1/chat/completions).

Text prompts go to the text endpoint; Inspect prompts carry images as base64 data URLs, which
llama-server accepts when it was started with a multimodal projector (--mmproj)."""
from __future__ import annotations

import base64
import io
import json
import urllib.error
import urllib.request
from typing import Callable, Iterator

import numpy as np

from .config import Endpoint


class LLMError(RuntimeError):
    pass


THINKING = ("the model is thinking before it answers, which is too slow for narration; "
            "start llama-server with --reasoning off")


def image_part(img: np.ndarray, max_side: int = 1024, quality: int = 88) -> dict:
    """RGB array -> OpenAI image_url content part (JPEG data URL, downscaled to max_side)."""
    from PIL import Image

    im = Image.fromarray(img.astype(np.uint8), "RGB")
    if max(im.size) > max_side:
        im.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}


class ChatClient:
    def __init__(self, endpoint: Endpoint):
        self.ep = endpoint
        self.last_stats: dict = {}  # llama-server's "timings" and "usage" from the last stream, if sent

    @property
    def url(self) -> str:
        base = self.ep.url.rstrip("/")
        return base if base.endswith("/chat/completions") else base + "/v1/chat/completions"

    def health(self) -> bool:
        base = self.ep.url.rstrip("/").removesuffix("/v1/chat/completions")
        try:
            with urllib.request.urlopen(base + "/health", timeout=3) as r:
                return r.status == 200
        except Exception:
            return False

    def stream(self, messages: list[dict], cancelled: Callable[[], bool] = lambda: False,
               max_tokens: int | None = None, **overrides) -> Iterator[str]:
        """Yield content tokens as they arrive. Raises LLMError on HTTP or protocol errors.

        `max_tokens` is the reply's own budget; the endpoint's max_tokens is a ceiling on it. Thinking
        is switched off through the chat template (Gemma 4, Qwen 3 and others). A server that thinks
        anyway streams reasoning_content first, which would spend the budget before any answer: the
        stream stops at the first thinking token and raises LLMError, so the caller shows its fallback
        at once instead of waiting for a blank reply."""
        self.last_stats = {}
        cap = self.ep.max_tokens if max_tokens is None else min(max_tokens, self.ep.max_tokens)
        body = {"model": self.ep.model, "messages": messages, "stream": True, "max_tokens": cap,
                "temperature": self.ep.temperature,
                "chat_template_kwargs": {"enable_thinking": False}, **overrides}
        req = urllib.request.Request(self.url, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "Accept": "text/event-stream"})
        try:
            resp = urllib.request.urlopen(req, timeout=self.ep.timeout)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise LLMError(f"{exc.code} from {self.url}: {detail}") from exc
        except (urllib.error.URLError, OSError) as exc:
            raise LLMError(f"cannot reach {self.url}: {exc}") from exc
        with resp:
            yield from self._read(resp, cancelled)

    def _read(self, resp, cancelled: Callable[[], bool]) -> Iterator[str]:
        ctype = resp.headers.get("Content-Type", "")
        if "text/event-stream" not in ctype:
            # Server ignored stream=true: return the whole message at once.
            data = json.loads(resp.read())
            self.last_stats = {k: data[k] for k in ("timings", "usage") if data.get(k)}
            msg = data["choices"][0]["message"]
            text = msg.get("content") or ""
            if not text and msg.get("reasoning_content"):
                raise LLMError(THINKING)
            if text:
                yield text
            return
        for raw in resp:
            if cancelled():
                return
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                return
            try:
                chunk = json.loads(payload)
            except json.JSONDecodeError:
                continue
            if "error" in chunk:
                raise LLMError(str(chunk["error"]))
            for k in ("timings", "usage"):
                if chunk.get(k):
                    self.last_stats[k] = chunk[k]
            for choice in chunk.get("choices", []):
                delta = choice.get("delta") or {}
                if delta.get("reasoning_content"):
                    raise LLMError(THINKING)
                tok = delta.get("content")
                if tok:
                    yield tok

    def complete(self, messages: list[dict], **overrides) -> str:
        return "".join(self.stream(messages, **overrides))
