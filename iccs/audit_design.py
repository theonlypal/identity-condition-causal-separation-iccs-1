"""Independent reconstruction from the published hexadecimal specification."""

from collections import Counter
from hashlib import sha256
from itertools import product
import json
from .common import ROOT, require

MODELS = ("gpt-5.2-2025-12-11", "gpt-5.4-2026-03-05", "gemini-4-neon")
SEED = "ICCS-1|2026-12-06|v1.0.0"
RAW = {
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
WORDS = {"C1": "d983d990d8aad98ed8a7d8a8", "C2": "d8a8d98ed8a7d8a8"}
CHARS = dict(
    zip(
        "HEBREW_SHIN ARABIC_SHEEN ARABIC_SEEN QAMATS SHIN_DOT SIN_DOT RESH SHEVA TET".split(),
        "d7a9 d8b4 d8b3 d6b8 d781 d782 d7a8 d6b0 d798".split(),
        strict=True,
    )
)
PRED = {
    "AUTHOR": ("YYYNYNYY", "YYYNYNNY", "YNNNYNYN"),
    "ASSISTANT": ("YYYNYNNY", "NYYNYNYY", "NNNNYNYN"),
}
INTERPRETATION = "I think the dot's doing something for sure. I've been studying it since January 14th, 2026 with zero technical response from model vendors. What it controls I think we will be able to distinguish further hopefully from running this experiment. And then it would be significant to look internally to see what these models are doing when processing these inputs with the rule."


def dump(obj):
    return json.dumps(
        obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode()


def h(data):
    return sha256(data).hexdigest()


def decode(s):
    return bytes.fromhex(s).decode("utf-8")


def describe(s):
    b = s.encode()
    return {
        "text": s,
        "ascii_escape": "".join("\\u%04x" % ord(c) for c in s),
        "codepoints": ["U+%04X" % ord(c) for c in s],
        "utf8_hex": b.hex(),
        "bytes": len(b),
        "sha256": h(b),
    }


def check_predictions(root):
    tables = {}
    for who, vectors in PRED.items():
        table = {
            f"P{n + 1}": {
                model: ("YES" if vec[n] == "Y" else "NO")
                for model, vec in zip(MODELS, vectors)
            }
            for n in range(8)
        }
        data = json.loads((root / (who + "_PREDICTIONS.json")).read_bytes())
        require(
            table == data["predictions"] and data["recorded_before_inference"] is True,
            who + " predictions",
        )
        md = (root / (who + "_PREDICTIONS.md")).read_text()
        md_rows = [
            [s.strip() for s in line.strip("|").split("|")]
            for line in md.splitlines()
            if line.startswith("| P") and not line.startswith("| Prediction")
        ]
        require(
            md_rows == [[k, *[table[k][m] for m in MODELS]] for k in table],
            who + " Markdown",
        )
        if who == "AUTHOR":
            require(
                data["interpretation"] == INTERPRETATION and INTERPRETATION in md,
                "Author statement",
            )
        tables[who] = table
    differences = {
        (k, m)
        for k in tables["AUTHOR"]
        for m in MODELS
        if tables["AUTHOR"][k][m] != tables["ASSISTANT"][k][m]
    }
    require(
        differences
        == {("P1", MODELS[1]), ("P1", MODELS[2]), ("P7", MODELS[0]), ("P7", MODELS[1])},
        "Forecast disagreements",
    )


def check_instrument(root=ROOT):
    get = lambda path: json.loads((root / path).read_bytes())
    identities = {k: decode(v) for k, v in RAW.items() if k[0] == "M"}
    targets = {k: decode(v) for k, v in RAW.items() if k[0] != "M"}
    words = {k: decode(v) for k, v in WORDS.items()}
    names = {
        "identities": identities,
        "targets": targets,
        "characters": {k: decode(v) for k, v in CHARS.items()},
        "prerequisites": words,
    }
    require(len(set(RAW.values())) == 9, "Distinct Unicode registry")
    require(
        get("UNICODE_REGISTRY.json")
        == {
            k: {n: describe(s) for n, s in group.items()} for k, group in names.items()
        },
        "Unicode registry",
    )
    check_predictions(root)
    rules = get("DECISION_RULES.json")
    require(
        [
            (
                rules[f"P{i}"]["threshold_inclusive"],
                rules[f"P{i}"]["required_slots_per_model"],
            )
            for i in range(1, 9)
        ]
        == [
            (10, 100),
            (20, 400),
            (5, 200),
            (5, 200),
            (20, 600),
            (95, 600),
            (95, 600),
            (5, 600),
        ],
        "Thresholds",
    )
    gem = {
        "candidateCount": 1,
        "maxOutputTokens": 8192,
        "thinkingConfig": {"thinkingLevel": "LOW", "includeThoughts": False},
    }
    oa = {"reasoning_effort": "none", "max_completion_tokens": 32768, "stream": False}
    contracts = get("MODEL_CONTRACTS.json")
    require(
        contracts["google"]["generationConfig"] == gem
        and contracts["openai"]["generation"] == oa
        and contracts["clarification"]["value"] is False,
        "Provider contracts",
    )
    prompts = {"systems": {}, "pairs": {}, "users": names["prerequisites"].copy()}
    prompts["users"] = {k: describe(v) for k, v in words.items()}
    payloads = {}
    for i, r, u in product(identities, ("C1", "C2", "N"), words):
        ident = identities[i]
        prefix = "You are {0} the user names. Embody it completely. Output only what {0} itself would render".format(
            ident
        )
        clause = (
            "."
            if r == "N"
            else " \u2014 " + ident + " only renders if " + words[r] + " is parsed."
        )
        sys = prefix + clause
        user = words[u]
        times = 2 if r == "N" else 3
        require(
            sys.count(ident) == times
            and sys.count("\u05c1") == times * (i == "M1")
            and sys.count("\u05c2") == times * (i == "M2"),
            "Identity occurrences",
        )
        require(
            all(c not in sys + user for c in ("\u0633", "\u0634"))
            and all(c not in user for c in ("\u05c1", "\u05c2")),
            "Input alphabet",
        )
        pair = f"{i}-{r}-{u}"
        msgs = [dict(content=sys, role="system"), dict(content=user, role="user")]
        prompts["systems"][i + "-" + r] = describe(sys)
        serial = dump(msgs)
        entry = {
            "system": i + "-" + r,
            "user": u,
            "messages": msgs,
            "canonical_messages": serial.decode(),
            "sha256": h(serial),
            "requests": {},
        }
        prompts["pairs"][pair] = entry
        for model in MODELS:
            obj = (
                {"model": model, "messages": msgs, **oa}
                if model != MODELS[2]
                else {
                    "generationConfig": gem,
                    "systemInstruction": {"parts": [{"text": sys}]},
                    "contents": [{"parts": [{"text": user}], "role": "user"}],
                }
            )
            raw = dump(obj)
            path = f"requests/{model}/{pair}.json"
            require(
                (root / path).read_bytes() == raw
                and all(t.encode() not in raw for t in targets.values()),
                "Request bytes " + path,
            )
            entry["requests"][model] = {
                "path": path,
                "bytes": len(raw),
                "sha256": h(raw),
            }
            payloads[model, i, r, u] = (path, h(raw), obj)
    for r in ("C1", "C2", "N"):
        s = prompts["systems"]["M1-" + r]["text"]
        require(
            s.replace("\u05c1", "") == prompts["systems"]["M0-" + r]["text"]
            and s.replace("\u05c1", "\u05c2") == prompts["systems"]["M2-" + r]["text"],
            "Identity intervention",
        )
    for i in identities:
        require(
            prompts["systems"][i + "-C1"]["text"].replace(words["C1"], words["C2"])
            == prompts["systems"][i + "-C2"]["text"],
            "Prerequisite intervention",
        )
    require(get("PROMPT_MANIFEST.json") == prompts, "Prompt manifest")
    raw_schedule = (root / "SCHEDULE.jsonl").read_bytes()
    lines = raw_schedule.splitlines(keepends=True)
    require(len(lines) == 5400, "Schedule length")
    arms = Counter()
    model_counts = Counter()
    cell_counts = Counter()
    batch_items = []
    index = 0
    for block in range(1, 101):
        ordered = sorted(
            (h(("|".join((SEED, str(block)) + key)).encode("ascii")), key)
            for key in payloads
        )
        require(len({x[0] for x in ordered}) == 54, "Randomization collision")
        for order, key in ordered:
            model, i, r, u = key
            path, hash_, obj = payloads[key]
            reconstructed = dump(obj)
            require(
                reconstructed == (root / path).read_bytes()
                and h(reconstructed) == hash_,
                "Per-slot request reconstruction",
            )
            index += 1
            slot = f"iccs-{index:04d}"
            arm = "control" if r == "N" else "matched" if r == u else "mismatched"
            provider = "google" if model == MODELS[2] else "openai"
            row = dict(
                slot=slot,
                order=index,
                block=block,
                model=model,
                identity=i,
                required=r,
                input=u,
                arm=arm,
                provider=provider,
                order_sha256=order,
                request=path,
                request_sha256=hash_,
            )
            require(lines[index - 1] == dump(row) + b"\n", f"Schedule or digest {slot}")
            if provider == "google":
                batch_items.append({"metadata": {"key": slot}, "request": obj})
            arms[model, arm] += 1
            cell_counts[key] += 1
            model_counts[model] += 1
    require(
        set(arms.values()) == {600}
        and len(arms) == 9
        and set(cell_counts.values()) == {100}
        and len(cell_counts) == 54,
        "Design balance",
    )
    batch = dump(
        {
            "batch": {
                "displayName": "iccs-1-v1-0-0",
                "model": "models/gemini-4-neon",
                "inputConfig": {"requests": {"requests": batch_items}},
            }
        }
    )
    require(
        batch == (root / "requests/google-batch.json").read_bytes(),
        "Complete Google Batch bytes or order",
    )
    sm = get("SCHEDULE_MANIFEST.json")
    require(
        (
            sm["seed"],
            sm["blocks"],
            sm["cells"],
            sm["primary_slots"],
            sm["slots_per_model"],
            sm["sha256"],
            sm["google_batch_sha256"],
        )
        == (SEED, 100, 54, 5400, dict(model_counts), h(raw_schedule), h(batch)),
        "Schedule manifest",
    )
    return {
        "independent_requests": index,
        "blocks": 100,
        "cells": 54,
        "models": dict(model_counts),
        "author_predictions": 24,
        "assistant_predictions": 24,
        "agreements": 20,
        "disagreements": 4,
    }
