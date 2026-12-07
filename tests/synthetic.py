"""Synthetic-only provider envelopes and tariff units for offline tests."""

from contextlib import contextmanager
from types import SimpleNamespace
from iccs.common import compact, MODELS

SYNTHETIC = True
ABSENT = object()


def oa(text="", stop="stop", model=MODELS[0], id_="synthetic-observation", **fields):
    msg = {"role": "assistant", **fields}
    if text is not ABSENT:
        msg["content"] = text
    return {
        "model": model,
        "id": id_,
        "choices": [{"finish_reason": stop, "message": msg}],
        "usage": {
            "prompt_tokens": 10,
            "completion_tokens": 2,
            "total_tokens": 12,
            "completion_tokens_details": {"reasoning_tokens": 1},
        },
    }


def gem(parts=(), stop="STOP", id_="synthetic-google"):
    return {
        "modelVersion": MODELS[2],
        "responseId": id_,
        "candidates": [
            {"finishReason": stop, "content": {"parts": list(parts), "role": "model"}}
        ],
        "usageMetadata": {
            "promptTokenCount": 10,
            "candidatesTokenCount": 2,
            "thoughtsTokenCount": 3,
            "totalTokenCount": 15,
        },
    }


def op(items, done=True):
    x = {
        "name": "batches/synthetic-study",
        "metadata": {
            "state": "BATCH_STATE_SUCCEEDED" if done else "BATCH_STATE_RUNNING"
        },
    }
    if done:
        x.update(done=True, response={"inlinedResponses": {"inlinedResponses": items}})
    return x


def manifest(provider):
    models = MODELS[2:] if provider == "google" else MODELS[:2]
    host = (
        "https://ai.google.dev/gemini-api/docs/pricing"
        if provider == "google"
        else "https://openai.com/api/pricing/"
    )
    return {
        "purpose": "synthetic_offline_test",
        "provider": provider,
        "token_cap": 1000000000,
        "usd_cap": "1000",
        "rates": {
            m: {
                "input_nano_usd_per_token": 1,
                "output_nano_usd_per_token": 4,
                "source": host,
            }
            for m in models
        },
    }


class Transport:
    """In-memory stream only. The test suite prohibits network connections."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    @contextmanager
    def stream(self, method, url, content=None):
        self.calls.append((method, url))
        status, body = self.handler(method, url, content)
        data = body if isinstance(body, bytes) else compact(body)
        yield SimpleNamespace(
            status_code=status,
            headers={"x-request-id": "synthetic"},
            iter_raw=lambda: iter((data,)),
        )
