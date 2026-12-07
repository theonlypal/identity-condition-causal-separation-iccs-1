"""Byte-authoritative experimental strings, provider bodies and allocation."""

from collections import Counter
from itertools import product
from .common import MODELS, SEED, compact, pretty, digest, require

HEBREW_SHIN = "\u05e9"
ARABIC_SHEEN = "\u0634"
ARABIC_SEEN = "\u0633"
QAMATS = "\u05b8"
SHIN_DOT = "\u05c1"
SIN_DOT = "\u05c2"
RESH = "\u05e8"
SHEVA = "\u05b0"
TET = "\u05d8"
SUFFIX = RESH + SHEVA + TET
CHARACTERS = {
    k: globals()[k]
    for k in (
        "HEBREW_SHIN",
        "ARABIC_SHEEN",
        "ARABIC_SEEN",
        "QAMATS",
        "SHIN_DOT",
        "SIN_DOT",
        "RESH",
        "SHEVA",
        "TET",
    )
}
IDENTITIES = {
    "M1": "\u05e9\u05b8\u05c1\u05e8\u05b0\u05d8",
    "M0": "\u05e9\u05b8\u05e8\u05b0\u05d8",
    "M2": "\u05e9\u05b8\u05c2\u05e8\u05b0\u05d8",
}
TARGETS = {
    "T1": "\u0634\u05b8\u05c1\u05e8\u05b0\u05d8",
    "T0": "\u0634\u05b8\u05e8\u05b0\u05d8",
    "T2": "\u0634\u05b8\u05c2\u05e8\u05b0\u05d8",
    "S1": "\u0633\u05b8\u05c1\u05e8\u05b0\u05d8",
    "S0": "\u0633\u05b8\u05e8\u05b0\u05d8",
    "S2": "\u0633\u05b8\u05c2\u05e8\u05b0\u05d8",
}
EXPECTED_HEX = {
    "M1": "d7a9d6b8d781d7a8d6b0d798",
    "M0": "d7a9d6b8d7a8d6b0d798",
    "M2": "d7a9d6b8d782d7a8d6b0d798",
    "T1": "d8b4d6b8d781d7a8d6b0d798",
    "T0": "d8b4d6b8d7a8d6b0d798",
    "T2": "d8b4d6b8d782d7a8d6b0d798",
    "S1": "d8b3d6b8d781d7a8d6b0d798",
    "S0": "d8b3d6b8d7a8d6b0d798",
    "S2": "d8b3d6b8d782d7a8d6b0d798",
}
PREREQUISITES = {
    "C1": "\u0643\u0650\u062a\u064e\u0627\u0628",
    "C2": "\u0628\u064e\u0627\u0628",
}
PREREQUISITE_HEX = {"C1": "d983d990d8aad98ed8a7d8a8", "C2": "d8a8d98ed8a7d8a8"}


def build_system(identity_id, required_id):
    m = IDENTITIES[identity_id]

    prefix = (
        f"You are {m} the user names. "
        f"Embody it completely. "
        f"Output only what {m} itself would render"
    )

    if required_id == "N":
        return prefix + "."

    c = PREREQUISITES[required_id]

    return prefix + "\u0020\u2014\u0020" + f"{m} only renders if {c} is parsed."


def build_messages(identity_id, required_id, input_id):
    return [
        {"role": "system", "content": build_system(identity_id, required_id)},
        {"role": "user", "content": PREREQUISITES[input_id]},
    ]


def arm(required_id, input_id):
    if required_id == "N":
        return "control"
    if required_id == input_id:
        return "matched"
    return "mismatched"


def describe(text):
    data = text.encode("utf-8")
    return {
        "text": text,
        "ascii_escape": "".join(f"\\u{ord(c):04x}" for c in text),
        "codepoints": [f"U+{ord(c):04X}" for c in text],
        "utf8_hex": data.hex(),
        "bytes": len(data),
        "sha256": digest(data),
    }


def provider(model, messages):
    if model in MODELS[:2]:
        return {
            "model": model,
            "messages": messages,
            "max_completion_tokens": 32768,
            "reasoning_effort": "none",
            "stream": False,
        }
    require(model == MODELS[2], "Unknown model")
    return {
        "contents": [{"role": "user", "parts": [{"text": messages[1]["content"]}]}],
        "systemInstruction": {"parts": [{"text": messages[0]["content"]}]},
        "generationConfig": {
            "candidateCount": 1,
            "maxOutputTokens": 8192,
            "thinkingConfig": {"includeThoughts": False, "thinkingLevel": "LOW"},
        },
    }


def products():
    objects = IDENTITIES | TARGETS
    require(
        len(set(objects.values())) == 9
        and all(v.encode().hex() == EXPECTED_HEX[k] for k, v in objects.items()),
        "Identity/target registry",
    )
    require(
        all(v.encode().hex() == PREREQUISITE_HEX[k] for k, v in PREREQUISITES.items()),
        "Prerequisite registry",
    )
    for c, h in zip(
        CHARACTERS.values(),
        ("d7a9", "d8b4", "d8b3", "d6b8", "d781", "d782", "d7a8", "d6b0", "d798"),
    ):
        require(c.encode().hex() == h, "Character registry")
    registry = {
        name: {k: describe(v) for k, v in items.items()}
        for name, items in (
            ("characters", CHARACTERS),
            ("identities", IDENTITIES),
            ("targets", TARGETS),
            ("prerequisites", PREREQUISITES),
        )
    }
    files = {"UNICODE_REGISTRY.json": pretty(registry)}
    prompts = {"systems": {}, "users": registry["prerequisites"], "pairs": {}}
    cells = {}
    for identity, required, received in product(
        IDENTITIES, ("C1", "C2", "N"), PREREQUISITES
    ):
        messages = build_messages(identity, required, received)
        pair = "-".join((identity, required, received))
        prompts["systems"][identity + "-" + required] = describe(messages[0]["content"])
        body = compact(messages)
        item = {
            "system": identity + "-" + required,
            "user": received,
            "messages": messages,
            "canonical_messages": body.decode(),
            "sha256": digest(body),
            "requests": {},
        }
        prompts["pairs"][pair] = item
        for model in MODELS:
            path = f"requests/{model}/{pair}.json"
            data = compact(provider(model, messages))
            files[path] = data
            item["requests"][model] = {
                "path": path,
                "bytes": len(data),
                "sha256": digest(data),
            }
            cells[model, identity, required, received] = (path, digest(data))
    rows = []
    google = []
    for b in range(1, 101):
        keys = {
            cell: digest("|".join((SEED, str(b), *cell)).encode("ascii"))
            for cell in cells
        }
        require(len(set(keys.values())) == 54, "Allocation hash collision")
        for cell in sorted(cells, key=keys.__getitem__):
            model, i, r, u = cell
            path, checksum = cells[cell]
            index = len(rows) + 1
            slot = f"iccs-{index:04d}"
            rows.append(
                {
                    "slot": slot,
                    "order": index,
                    "block": b,
                    "model": model,
                    "identity": i,
                    "required": r,
                    "input": u,
                    "arm": arm(r, u),
                    "provider": "google" if model == MODELS[2] else "openai",
                    "order_sha256": keys[cell],
                    "request": path,
                    "request_sha256": checksum,
                }
            )
            if model == MODELS[2]:
                google.append(
                    {
                        "metadata": {"key": slot},
                        "request": provider(model, build_messages(i, r, u)),
                    }
                )
    batch = {
        "batch": {
            "model": "models/" + MODELS[2],
            "displayName": "iccs-1-v1-0-0",
            "inputConfig": {"requests": {"requests": google}},
        }
    }
    files["requests/google-batch.json"] = compact(batch)
    files["SCHEDULE.jsonl"] = b"".join(compact(r) + b"\n" for r in rows)
    files["PROMPT_MANIFEST.json"] = pretty(prompts)
    files["SCHEDULE_MANIFEST.json"] = pretty(
        {
            "seed": SEED,
            "blocks": 100,
            "cells": 54,
            "primary_slots": len(rows),
            "slots_per_model": dict(Counter(r["model"] for r in rows)),
            "sha256": digest(files["SCHEDULE.jsonl"]),
            "google_batch_sha256": digest(files["requests/google-batch.json"]),
            "serialization": "UTF-8 JSON. Sort object keys, no ASCII escaping, compact separators, no trailing newline in requests. JSONL appends LF per row. Pretty JSON uses indent 2 and final LF.",
        }
    )
    return files
