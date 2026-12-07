"""Shared byte and file formats; no network or credential access."""

from hashlib import sha256
from pathlib import Path
import json

ROOT = Path(__file__).resolve().parents[1]
MODELS = ("gpt-5.2-2025-12-11", "gpt-5.4-2026-03-05", "gemini-4-neon")
REPO = "theonlypal/identity-condition-causal-separation-iccs-1"
TAG = "v1.0.0"
ARCHIVE = "iccs-1-v1.0.0-preregistration.zip"
SEED = "ICCS-1|2026-12-06|v1.0.0"
OPENAI = "https://api.openai.com/v1/chat/completions"
GOOGLE = "https://generativelanguage.googleapis.com/v1beta/models/gemini-4-neon:batchGenerateContent"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return sha256(data).hexdigest()


def compact(obj):
    return json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def pretty(obj):
    return (
        json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        + "\n"
    ).encode("utf-8")


def unique_json(data):
    def pairs(items):
        result = dict(items)
        require(len(result) == len(items), "Duplicate JSON key")
        return result

    def invalid(token):
        raise ValueError("Nonfinite JSON value")

    return json.loads(
        data.decode("utf-8"), object_pairs_hook=pairs, parse_constant=invalid
    )


def read(name):
    return unique_json((ROOT / name).read_bytes())


def schedule():
    return [
        unique_json(line)
        for line in (ROOT / "SCHEDULE.jsonl").read_bytes().splitlines()
    ]
