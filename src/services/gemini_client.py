"""
The agent's models: writing, photographs, and checking photographs.

- Text and image checks go to Google's Gemini API, with GEMINI_API_KEY. Each
  model has its own daily allowance, so when the first is used up for the day
  the next takes over (GEMINI_MODELS).
- Nothing else writes (11 Dec 2026, SBI audit AGM-F03): g4f (GPT4Free), which
  sent prompts to unknown free servers, was removed. It had answered nothing
  since 21 Nov 2026.
- Photos come from FLUX.1 on Hugging Face Spaces, called with gradio_client.
  Spaces run on a free daily GPU allowance tied to HF_TOKEN; the Inference API
  that this used to call no longer serves FLUX for free.

Free endpoints come and go, so every call walks a list and the error names
what was tried. The class keeps its old name so the agents need no changes.
"""
import base64
import io
import json
import logging
import os
import re
from typing import List, Optional

import requests

logger = logging.getLogger("gmap_scraper.gemini")


class GeminiError(Exception):
    """A call to a model failed; the message is safe to show a user."""


class ImageUnavailable(GeminiError):
    """
    No image model would take the request — usually the free daily GPU
    allowance is spent. Worth waiting for rather than failing the draft.
    `retry_after` is how many seconds Hugging Face said to wait, if it said.
    """

    def __init__(self, message: str, retry_after: Optional[int] = None):
        super().__init__(message)
        self.retry_after = retry_after


def _retry_after(message: str) -> Optional[int]:
    """Seconds from Hugging Face's "Try again in 1:23:45", when it gives one."""
    m = re.search(r"[Tt]ry again in (\d+):(\d{2}):(\d{2})", message or "")
    if not m:
        return None
    h, mins, s = (int(x) for x in m.groups())
    return h * 3600 + mins * 60 + s


def _json_in(text: str) -> dict:
    """The outermost JSON object in an answer; models wrap it in prose or fences."""
    start, end = (text or "").find("{"), (text or "").rfind("}")
    if start < 0 or end < start:
        raise ValueError(f"no JSON object in the answer: {(text or '')[:80]!r}")
    return json.loads(text[start:end + 1])


GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
# Best first; each has its own free daily allowance. GEMINI_MODELS (comma-separated) overrides.
# The "-latest" names follow Google's newest Flash, so a retired version does not stop the
# Studio: on 21 Nov 2026 a new key could no longer use gemini-2.5-* or 2.0-flash at all.
GEMINI_MODELS = ["gemini-flash-latest", "gemini-3.5-flash-lite", "gemini-flash-lite-latest"]
GEMINI_TIMEOUT = 90


def _gemini_key() -> str:
    return (os.environ.get("GEMINI_API_KEY") or "").strip()


def _gemini_models() -> List[str]:
    named = [m.strip() for m in (os.environ.get("GEMINI_MODELS") or "").split(",") if m.strip()]
    return named or list(GEMINI_MODELS)


def _gemini(model: str, parts: list, temperature: float) -> str:
    """One generateContent call on the free tier: the answer's text, or an error naming why."""
    response = requests.post(
        GEMINI_URL.format(model=model),
        headers={"x-goog-api-key": _gemini_key(), "Content-Type": "application/json"},
        json={"contents": [{"role": "user", "parts": parts}],
              "generationConfig": {"temperature": temperature, "responseMimeType": "application/json"}},
        timeout=GEMINI_TIMEOUT,
    )
    if response.status_code != 200:
        # The key is in a header, never in the URL, so the error is safe to log.
        try:
            why = response.json().get("error", {}).get("message") or response.text
        except ValueError:
            why = response.text
        raise RuntimeError(f"HTTP {response.status_code}: {why[:200]}")
    data = response.json()
    texts = [p.get("text", "") for c in data.get("candidates") or [] for p in (c.get("content") or {}).get("parts") or []]
    if not any(texts):
        reason = ((data.get("candidates") or [{}])[0].get("finishReason")
                  or (data.get("promptFeedback") or {}).get("blockReason") or "empty answer")
        raise RuntimeError(f"no text ({reason})")
    return "".join(texts)


class GeminiClient:
    # Dev draws lettering and faces better; Schnell is the quicker fallback
    # when Dev's queue or the day's GPU allowance runs out.
    IMAGE_SPACES = [
        ("black-forest-labs/FLUX.1-dev", {"guidance_scale": 3.5, "num_inference_steps": 28}),
        ("black-forest-labs/FLUX.1-schnell", {"num_inference_steps": 4}),
    ]

    def __init__(self):
        self.last_used_text_model = (_gemini_models() or ["gemini"])[0]
        self.last_used_image_model = self.IMAGE_SPACES[0][0]
        self.last_text_via = "Gemini API"

    def is_configured(self) -> bool:
        return bool(_gemini_key())

    def text_model(self) -> str:
        return f"{self.last_used_text_model} (via {self.last_text_via})"

    def generate_json(self, prompt: str, temperature: float = 1.0) -> dict:
        """Runs a prompt that must answer with one JSON object, trying each model."""
        ask = prompt + "\n\nReply ONLY with valid JSON, no markdown or explanation."
        tried = []
        if _gemini_key():
            for model in _gemini_models():
                tried.append(model)
                try:
                    answer = _json_in(_gemini(model, [{"text": ask}], temperature))
                    self.last_used_text_model, self.last_text_via = model, "Gemini API"
                    return answer
                except Exception as e:
                    logger.warning(f"gemini event=GEMINI_API_FAILED model={model} reason={str(e)[:200]}")

        # No made-up draft: a stand-in English one once reached the Studio as
        # if the agent had written it. The round fails and says why instead.
        raise GeminiError(f"No text model answered (tried: {', '.join(tried) or 'none'}). "
                          + ("Try again in a few minutes; if the free daily allowance is used up, tomorrow."
                             if _gemini_key() else "GEMINI_API_KEY is not set on the server."))

    def generate_image(self, prompt: str, seed: Optional[int] = None) -> bytes:
        """One square image as JPEG bytes, from the first FLUX Space that answers."""
        from gradio_client import Client
        from PIL import Image

        token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGINGFACE_API_KEY")
        # The account's daily GPU allowance first, then the anonymous one,
        # which is counted separately (per address) once the account's is spent.
        callers = [token, None] if token else [None]
        tried, waits = [], []
        for (space, params), caller in ((s, c) for c in callers for s in self.IMAGE_SPACES):
            try:
                out = Client(space, token=caller, verbose=False).predict(
                    prompt=prompt, seed=seed or 0, randomize_seed=seed is None,
                    width=1024, height=1024, api_name="/infer", **params,
                )
                path = out[0] if isinstance(out, (list, tuple)) else out
                path = path.get("path") if isinstance(path, dict) else path
                buffer = io.BytesIO()
                # Spaces return WebP, which Meta does not take as a header.
                Image.open(path).convert("RGB").save(buffer, "JPEG", quality=92)
                self.last_used_image_model = space
                return buffer.getvalue()
            except Exception as e:
                tried.append(space.split("/")[-1] + ("" if caller else " (anonymous)"))
                wait = _retry_after(str(e))
                if wait:
                    waits.append(wait)
                logger.warning(f"gemini event=IMAGE_SPACE_FAILED space={space} "
                               f"anonymous={caller is None} reason={str(e)[:160]}")
        # The soonest any of them said it would take requests again.
        raise ImageUnavailable(
            f"No free image model answered (tried: {', '.join(tried)}). The Hugging Face "
            "Spaces may be busy, or the free daily GPU allowance used up.",
            retry_after=min(waits) if waits else None,
        )

    # Vision answers sometimes stop part-way through the JSON. Reading an
    # image costs none of the photo allowance, so it is simply asked again.
    VISION_TRIES = 2

    def inspect_image(self, image: bytes, mime_type: str, question: str) -> dict:
        """Asks a vision model a question about an image; answers with JSON."""
        ask = (question + "\n\nReply with the JSON object only, on a single line, no code fence. "
               "Keep every string short.")
        if _gemini_key():
            parts = [{"inline_data": {"mime_type": mime_type, "data": base64.b64encode(image).decode()}},
                     {"text": ask}]
            for model in _gemini_models():
                for attempt in range(1, self.VISION_TRIES + 1):
                    try:
                        return _json_in(_gemini(model, parts, 0.2))
                    except Exception as e:
                        logger.warning(f"gemini event=GEMINI_API_VISION_FAILED model={model} attempt={attempt} "
                                       f"reason={str(e)[:200]}")
        raise GeminiError("the vision model's answer could not be read")
