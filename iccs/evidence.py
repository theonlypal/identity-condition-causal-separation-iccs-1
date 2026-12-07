"""Offline read-only reconstruction of all observations from dispatch and provider receipts."""

from collections import defaultdict
from pathlib import Path
import re
import sqlite3
from urllib.parse import quote
from . import batch
from .authorization import amounts, reserve, metered
from .classify import classify, http_failure
from .common import ROOT, MODELS, GOOGLE, OPENAI, digest, require, schedule, unique_json
from .ledger import chain, inspect_capture


def invalid(reason):
    return {
        "class": "operational",
        "error": reason,
        "normal_void": False,
        "ordinary": False,
    }


def operation(raw):
    try:
        obj = unique_json(raw)
        return obj if isinstance(obj, dict) else {}
    except (ValueError, UnicodeError):
        return {}


def opname(obj):
    n = obj.get("name")
    return (
        n
        if isinstance(n, str) and re.fullmatch(r"batches/[A-Za-z0-9_.-]+", n)
        else None
    )


def terminal(obj):
    m = obj.get("metadata", {})
    state = m.get("state", "") if isinstance(m, dict) else ""
    return obj.get("done") is True or state in {
        prefix + s
        for prefix in ("BATCH_STATE_", "JOB_STATE_", "")
        for s in (
            "SUCCEEDED",
            "FAILED",
            "PARTIALLY_SUCCEEDED",
            "EXPIRED",
            "CANCELED",
            "CANCELLED",
        )
    }


def check_raw(raw, model, meta, audit):
    o = classify(raw, model, meta["status"], meta["headers"], meta["transport"])
    if audit:
        from .audit_class import audit_observation

        audit_observation(
            raw, model, meta["status"], meta["headers"], meta["transport"], o
        )
    return o


def google_rows(rows, raw, meta, audit=False):
    keys = [r["slot"] for r in rows]
    model = MODELS[2]
    op = operation(raw)
    if meta["transport"] or meta["status"] != 200 or not terminal(op) or not opname(op):
        reason = (
            http_failure(meta["status"], op, meta["transport"])
            if meta["transport"] or meta["status"] != 200 or op.get("error")
            else "malformed_batch_envelope"
        )
        return {
            k: {
                **invalid(reason),
                "enclosing_http_sha256": meta["response_sha256"],
                "item_sha256": None,
            }
            for k in keys
        }, [reason]
    try:
        spans, extra = batch.items(raw, keys)
    except (KeyError, TypeError, ValueError, StopIteration, IndexError):
        return {k: invalid("malformed_batch_envelope") for k in keys}, [
            "malformed or conflicting batch output"
        ]
    originals = defaultdict(list)
    if audit:
        response = op.get("response")
        metadata = op.get("metadata")
        containers = [
            response,
            response.get("output") if isinstance(response, dict) else None,
            metadata.get("output") if isinstance(metadata, dict) else None,
        ]
        for container in containers:
            if not isinstance(container, dict) or "inlinedResponses" not in container:
                continue
            v = container["inlinedResponses"]
            records = v["inlinedResponses"] if isinstance(v, dict) else v
            for item in records:
                if (
                    isinstance(item, dict)
                    and isinstance(item.get("metadata"), dict)
                    and isinstance(item["metadata"].get("key"), str)
                ):
                    originals[item["metadata"]["key"]].append(item)
            break
    out = {}
    for key, (child, problem) in spans.items():
        if audit:
            items = originals[key]
            if not items:
                require(problem == "missing_item", "Missing Google item")
            elif len(items) > 1:
                require(problem == "duplicate_item", "Duplicate Google item")
            elif not problem:
                require(
                    unique_json(child) == items[0]["response"], "Google item linkage"
                )
            else:
                require(unique_json(child) == items[0], "Google item error linkage")
        if problem and problem != "item_error":
            o = invalid(problem)
        else:
            o = check_raw(child, model, meta, audit)
        o["linkage_error"] = problem
        o["enclosing_http_sha256"] = meta["response_sha256"]
        o["item_sha256"] = digest(child) if child is not None else None
        out[key] = o
    issues = ["unexpected or unkeyed Google item at " + str(i) for i in extra]
    if op.get("error"):
        issues.append("terminal provider error")
    return out, issues


def accounting(obs, rate, reservation):
    usage = metered(obs, rate)
    if usage is None:
        return list(reservation), "held_reservation"
    tokens = obs["tokens"]
    output_cap = 8192 if obs["requested_model"] == MODELS[2] else 32768
    over = (
        tokens["input"] > reservation[0] - output_cap
        or tokens["total"] - tokens["input"] > output_cap
    )
    return (
        list(usage),
        "provider_usage_exceeded_reservation"
        if over
        else "provider_usage_at_authorized_rates",
    )


def read_evidence(base, audit=False, rows=None):
    rows = schedule() if rows is None else rows
    observations = {}
    providers = {}
    evidence_ids = defaultdict(list)
    base = Path(base)
    require(
        base.is_dir()
        and any((base / p / "events.sqlite3").exists() for p in ("google", "openai")),
        "An existing evidence directory is required",
    )
    for provider in ("openai", "google"):
        folder = base / provider
        path = folder / "events.sqlite3"
        if not path.exists():
            continue
        db = sqlite3.connect(
            "file:" + quote(str(path.resolve())) + "?mode=ro", uri=True
        )
        try:
            events, head = chain(db)
        finally:
            db.close()
        require(
            events and events[0][:2] == ("authorization", "study"),
            "Authorization event required",
        )
        auth = events[0][2]
        limits = amounts(auth, provider)
        sub = [r for r in rows if r["provider"] == provider]
        slots = {r["slot"]: r for r in sub}
        admitted = {}
        captured = {}
        settled = set()
        observed = {}
        issues = []
        usage = [0, 0]
        polled = set()
        stopped = False
        terminal_key = None
        sequence = iter(slots) if provider == "openai" else iter(["batch"])
        budget = [
            reserve(r, (ROOT / r["request"]).read_bytes(), auth["rates"]) for r in sub
        ]
        budget_by_slot = dict(zip(slots, budget))
        bundle = [sum(v) for v in zip(*budget)]

        def expected_body(k):
            if k == "batch":
                return (ROOT / "requests/google-batch.json").read_bytes()
            if k in slots:
                return (ROOT / slots[k]["request"]).read_bytes()
            return b""

        for kind, key, d in events[1:]:
            if kind == "admit":
                require(
                    not stopped and key == next(sequence, None) and key not in admitted,
                    "Duplicate, reordered or unauthorized admission",
                )
                amt = d["reservation"]
                require(
                    amt == (bundle if key == "batch" else list(budget_by_slot[key]))
                    and d["request_sha256"] == digest(expected_body(key)),
                    "Reservation or request mismatch",
                )
                usage = [x + y for x, y in zip(usage, amt)]
                require(
                    all(x <= y for x, y in zip(usage, limits)),
                    "Exceeded pre-dispatch cap",
                )
                admitted[key] = amt
            elif kind == "poll":
                require(
                    provider == "google"
                    and "batch" in admitted
                    and terminal_key is None
                    and key == f"poll-{len(polled) + 1:06d}"
                    and opname({"name": d["operation"]}),
                    "Unexpected Google poll",
                )
                require(
                    "batch" in captured
                    and opname(operation(captured["batch"][0])) == d["operation"],
                    "Foreign Google operation",
                )
                polled.add(key)
            elif kind == "http":
                require(key in admitted or key in polled, "Unadmitted HTTP exchange")
                raw = inspect_capture(folder, key, d, expected_body(key))
                require(key not in captured, "Duplicate HTTP exchange")
                if key in polled:
                    op = opname(operation(captured["batch"][0]))
                    require(
                        d["method"] == "GET"
                        and d["url"]
                        == "https://generativelanguage.googleapis.com/v1beta/" + op,
                        "Poll endpoint",
                    )
                else:
                    require(
                        d["method"] == "POST"
                        and d["url"] == (GOOGLE if key == "batch" else OPENAI),
                        "Submission endpoint",
                    )
                captured[key] = (raw, d)
                if provider == "openai":
                    observed[key] = check_raw(raw, slots[key]["model"], d, audit)
            elif kind == "terminal":
                terminal_key = d["exchange"]
                require(
                    provider == "google"
                    and key == "batch"
                    and terminal_key in captured,
                    "Invalid terminal exchange",
                )
                raw, meta = captured[terminal_key]
                create_op = opname(operation(captured["batch"][0]))
                if terminal_key != "batch" and (
                    not create_op or opname(operation(raw)) != create_op
                ):
                    observed = {k: invalid("batch_operation_identity") for k in slots}
                    issues.append("operation identity")
                else:
                    observed, issues = google_rows(sub, raw, meta, audit)
            elif kind == "settle":
                require(
                    key in admitted
                    and key not in settled
                    and (key in observed or key == "batch" and terminal_key),
                    "Invalid settlement",
                )
                if key == "batch":
                    exp = [
                        accounting(
                            o,
                            auth["rates"][r["model"]],
                            reserve(r, expected_body(r["slot"]), auth["rates"]),
                        )
                        if "tokens" in o
                        else (list(budget_by_slot[r["slot"]]), "held_reservation")
                        for r in sub
                        for o in [observed[r["slot"]]]
                    ]
                    amount = [sum(x) for x in zip(*(a for a, _ in exp))]
                    method = "batch_per_item"
                else:
                    amount, method = accounting(
                        observed[key], auth["rates"][slots[key]["model"]], admitted[key]
                    )
                require(
                    amount == d["charge"] and method == d["accounting"],
                    "Meter or charge mismatch",
                )
                usage = [a - b + c for a, b, c in zip(usage, admitted[key], amount)]
                settled.add(key)
            elif kind == "stop":
                stopped = True
                issues.append(d["reason"])
            else:
                raise ValueError("Unknown ledger event")
        for k, o in observed.items():
            if o.get("response_id") and o["class"] != "operational":
                evidence_ids[(provider, o["response_id"])].append(k)
        observations.update(observed)
        providers[provider] = {
            "ledger_sha256": head,
            "events": len(events),
            "admissions": len(admitted),
            "http_exchanges": len(captured),
            "unsettled": sorted(set(admitted) - settled),
            "issues": issues,
            "stopped": stopped,
            "accounted_tokens_including_reservations": usage[0],
            "accounted_nano_usd_including_reservations": usage[1],
        }
    for (_, rid), keys in evidence_ids.items():
        if len(keys) > 1:
            for k in keys:
                observations[k] = {
                    **observations[k],
                    **invalid("duplicate_response_id"),
                }
    return observations, providers
