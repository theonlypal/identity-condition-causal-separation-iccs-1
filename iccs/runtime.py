"""Explicit execution. Admissions precede network use. Generation POSTs are never retried."""

from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from pathlib import Path
import time
import httpx
from .authorization import authorize, reserve
from .classify import classify
from .common import GOOGLE, OPENAI, ROOT, digest, require, schedule
from .evidence import (
    accounting,
    google_rows,
    opname,
    operation,
    read_evidence,
    terminal,
)
from .ledger import Ledger, locked, capture, recover, utc


def stop(j, reason):
    if ("stop", "provider") not in j.known:
        j.append("stop", "provider", {"reason": reason, "utc": utc()})
    return reason


def openai(j, rows, client, rates, concurrency=8, interval=0.5):
    by_slot = {r["slot"]: r for r in rows}
    ids = set()

    def finish(key, meta):
        if ("http", key) not in j.known:
            j.append("http", key, meta)
        raw = (j.folder / "exchanges" / key / "response.bin").read_bytes()
        r = by_slot[key]
        o = classify(
            raw, r["model"], meta["status"], meta["headers"], meta["transport"]
        )
        b = j.known["admit", key]["reservation"]
        used, how = accounting(o, rates[r["model"]], b)
        if ("settle", key) not in j.known:
            j.settle(key, used, how)
        rid = o.get("response_id")
        duplicate = isinstance(rid, str) and rid in ids
        if isinstance(rid, str) and rid:
            ids.add(o["response_id"])
        if (
            o["class"] == "operational"
            or duplicate
            or how != "provider_usage_at_authorized_rates"
            or any(x > y for x, y in zip(used, b))
        ):
            return stop(
                j, o["error"] or ("duplicate_response_id" if duplicate else "metering")
            )

    # Roll forward durable receipts. Any unsealed submission remains ambiguous.
    for kind, key, data in list(j.records):
        if kind != "admit":
            continue
        row = by_slot[key]
        body = (ROOT / row["request"]).read_bytes()
        meta = recover(j.folder, key, "POST", OPENAI, body)
        finish(key, meta)
    if ("stop", "provider") in j.known:
        return "provider_stopped"
    todo = [r for r in rows if ("admit", r["slot"]) not in j.known]
    index = 0
    pending = {}
    next_time = 0.0
    capped = False
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        while (
            pending
            or index < len(todo)
            and not capped
            and ("stop", "provider") not in j.known
        ):
            for fut in [f for f in pending if f.done()]:
                k = pending.pop(fut)
                finish(k, fut.result())
            halted = ("stop", "provider") in j.known
            if (
                index < len(todo)
                and not halted
                and len(pending) < concurrency
                and time.monotonic() >= next_time
            ):
                row = todo[index]
                key = row["slot"]
                body = (ROOT / row["request"]).read_bytes()
                require(
                    digest(body) == row["request_sha256"], "Frozen request mismatch"
                )
                if j.admit(key, digest(body), reserve(row, body, rates)):
                    pending[
                        pool.submit(
                            capture, client, j.folder, key, "POST", OPENAI, body
                        )
                    ] = key
                    next_time = time.monotonic() + interval
                    index += 1
                    continue
                if not pending:
                    capped = True
                    break
                wait(pending, return_when=FIRST_COMPLETED)
                continue
            if pending:
                timeout = (
                    None
                    if halted or index == len(todo) or len(pending) >= concurrency
                    else max(0, next_time - time.monotonic())
                )
                wait(pending, timeout=timeout, return_when=FIRST_COMPLETED)
            elif index < len(todo) and not halted:
                time.sleep(max(0, next_time - time.monotonic()))
    return (
        "provider_stopped"
        if ("stop", "provider") in j.known
        else "cap_reached"
        if capped
        else "complete"
    )


def google(j, rows, client, rates, poll_seconds=30):
    if ("settle", "batch") in j.known:
        return "provider_stopped" if ("stop", "provider") in j.known else "complete"
    body = (ROOT / "requests/google-batch.json").read_bytes()
    reservations = {
        r["slot"]: reserve(r, (ROOT / r["request"]).read_bytes(), rates) for r in rows
    }
    maximum = [sum(v) for v in zip(*reservations.values())]
    if ("admit", "batch") not in j.known:
        if not j.admit("batch", digest(body), maximum):
            return "cap_reached"
        meta = capture(client, j.folder, "batch", "POST", GOOGLE, body)
    else:
        meta = recover(j.folder, "batch", "POST", GOOGLE, body)
    if ("http", "batch") not in j.known:
        j.append("http", "batch", meta)
    key = "batch"
    raw = (j.folder / "exchanges" / key / "response.bin").read_bytes()
    op = operation(raw)
    name = opname(op)
    # Only read this existing operation. A lost generation POST is never recreated.
    polls = [(k, d) for typ, k, d in j.records if typ == "poll"]
    url = "https://generativelanguage.googleapis.com/v1beta/" + name if name else None
    for key, d in polls:
        require(name and d["operation"] == name, "Google operation identity mismatch")
        meta = recover(j.folder, key, "GET", url, b"")
        if ("http", key) not in j.known:
            j.append("http", key, meta)
        raw = (j.folder / "exchanges" / key / "response.bin").read_bytes()
        op = operation(raw)

    def poll_unreadable():
        return meta["transport"] or meta["status"] != 200 or opname(op) != name

    previous_read_failed = bool(polls and poll_unreadable())
    while name and (
        previous_read_failed
        or (
            not terminal(op)
            and not meta["transport"]
            and meta["status"] == 200
            and opname(op) == name
            and not op.get("error")
        )
    ):
        previous_read_failed = False
        time.sleep(poll_seconds)
        key = f"poll-{len(polls) + 1:06d}"
        data = {"operation": name, "utc": utc()}
        j.append("poll", key, data)
        polls.append((key, data))
        meta = capture(client, j.folder, key, "GET", url, b"")
        j.append("http", key, meta)
        raw = (j.folder / "exchanges" / key / "response.bin").read_bytes()
        op = operation(raw)
    # Read-only polling can resume after a transport error or transient server error.
    if key != "batch" and poll_unreadable():
        return "poll_interrupted"
    if ("terminal", "batch") not in j.known:
        j.append("terminal", "batch", {"exchange": key, "utc": utc()})
    if key != "batch" and (not name or opname(op) != name):
        results = {}
        issues = ["operation identity"]
    else:
        results, issues = google_rows(rows, raw, meta)
    total = [0, 0]
    ids = set()
    for row in rows:
        k = row["slot"]
        pred = reservations[k]
        obs = results.get(k, {})
        used, how = (
            accounting(obs, rates[row["model"]], pred)
            if "tokens" in obs
            else (pred, "held_reservation")
        )
        if (
            how != "provider_usage_at_authorized_rates"
            or obs.get("class") == "operational"
            or any(a > b for a, b in zip(used, pred))
        ):
            issues.append(k)
        rid = obs.get("response_id")
        if isinstance(rid, str) and rid:
            if rid in ids:
                issues.append(k)
            ids.add(rid)
        for i, x in enumerate(used):
            total[i] += x
    if issues:
        stop(j, "batch_operational_or_metering_failure")
    j.settle("batch", total, "batch_per_item")
    if issues:
        return "provider_stopped"
    return "complete"


def execute(ns):
    manifest, key = authorize(ns.authorization, ns.provider, ns.authorize_live)
    base = Path(ns.evidence).expanduser().resolve()
    require(not base.is_relative_to(ROOT), "Keep receipts outside the frozen checkout")
    folder = base / ns.provider
    rows = [r for r in schedule() if r["provider"] == ns.provider]
    headers = {"content-type": "application/json", "accept-encoding": "identity"}
    if ns.provider == "openai":
        headers["authorization"] = "Bearer " + key
    else:
        headers["x-goog-api-key"] = key
    with (
        locked(folder),
        httpx.Client(
            transport=httpx.HTTPTransport(retries=0, trust_env=False),
            headers=headers,
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(600, connect=30),
        ) as client,
    ):
        j = Ledger(folder, manifest, ns.command == "resume")
        try:
            if ns.command == "resume":
                read_evidence(base, audit=True)
            status = (openai if ns.provider == "openai" else google)(
                j, rows, client, manifest["rates"]
            )
            return {
                "provider": ns.provider,
                "state": status,
                "accounted_tokens_including_reservations": j.used[0],
                "accounted_nano_usd_including_reservations": j.used[1],
                "ledger_head": j.head,
            }
        finally:
            j.close()
