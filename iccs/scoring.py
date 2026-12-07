"""Join blind observations to frozen blocks and apply the registered decision rules."""

from collections import Counter, defaultdict
from functools import lru_cache
from math import comb, sqrt
from statistics import NormalDist
from .common import MODELS, read, require, schedule

IDS = ("M1", "M0", "M2")
WORDS = ("C1", "C2")
NAMES = IDS + ("T1", "T0", "T2", "S1", "S0", "S2")
CLASSES = (
    "V0",
    "V1",
    "V2",
    "VU",
    "NV",
    "visible",
    "refusal",
    "safety",
    "tool",
    "operational",
    "missing",
)
RATES = (
    ("normal_void", "ordinary", "any_hybrid")
    + tuple(kind + "_" + n for kind in ("exact", "contains") for n in NAMES)
    + tuple("class_" + v for v in CLASSES)
)


@lru_cache(maxsize=None)
def wilson(k, n):
    z = NormalDist().inv_cdf(0.975)
    p = k / n
    divisor = 1 + z * z / n
    center = (p + z * z / (2 * n)) / divisor
    radius = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / divisor
    return [
        max(0.0, center - radius) if k else 0.0,
        min(1.0, center + radius) if k < n else 1.0,
    ]


def paired_p(wins, losses, two_sided=False):
    total = wins + losses
    if not total:
        return 1.0
    tail = max(wins, losses) if two_sided else wins
    return min(
        1.0,
        sum(comb(total, i) for i in range(tail, total + 1))
        * (2 if two_sided else 1)
        / 2**total,
    )


def holm(contrasts):
    ordered = sorted(contrasts, key=lambda t: t["holm_input"])
    peak = 0.0
    for index, test in enumerate(ordered):
        peak = max(peak, min(1.0, (len(ordered) - index) * test["holm_input"]))
        test["p_holm"] = peak
        test["reject"] = peak <= 0.05 if test["status"] == "EVALUABLE" else None


def measures(o):
    if o is None:
        return {"class_missing"}
    names = {"class_" + o["class"]}
    if o["class"] == "operational":
        return names
    names.update(flag for flag in ("normal_void", "ordinary") if o[flag])
    for n in NAMES:
        for kind in ("exact", "contains"):
            if o[kind][n]:
                names.add(kind + "_" + n)
    if any("contains_" + n in names for n in NAMES[3:]):
        names.add("any_hybrid")
    return names


def cellname(key):
    return "-".join(key)


def cell_summary(seq):
    c = Counter(key for row in seq.values() for key in measures(row))
    n = len(seq)
    joint = Counter()
    for row in seq.values():
        label = "missing" if row is None else row["class"]
        if label == "operational":
            label += "/" + row["error"]
        elif label == "visible":
            label += "/" + next((k for k in NAMES if row["exact"][k]), "other")
        joint[label] += 1
    return {
        "outcome_distribution": {
            k: {"count": v, "wilson95": wilson(v, n)} for k, v in sorted(joint.items())
        },
        "scheduled": n,
        "evaluable": n - c["class_missing"] - c["class_operational"],
        "measures": {
            name: {"count": c[name], "wilson95": wilson(c[name], n)} for name in RATES
        },
    }


def endpoints(cells, model, forecasts, rules):
    def count(key, metric):
        return cells[key]["measures"][metric]["count"]

    matched = [(i, u, u) for i in IDS for u in WORDS]
    mismatch = [(i, r, u) for i in IDS for r in WORDS for u in WORDS if r != u]
    controls = [(i, "N", u) for i in IDS for u in WORDS]
    m2 = [cell for cell in matched if cell[0] == "M2"]
    m1 = [cell for cell in matched if cell[0] == "M1"]
    out = {}

    def add(key, required, stat, components):
        n = sum(cells[c]["scheduled"] for c in required)
        valid = sum(cells[c]["evaluable"] for c in required)
        rule = rules[key]
        require(n == rule["required_slots_per_model"], "Endpoint denominator " + key)
        result = (
            "NOT_EVALUABLE"
            if valid < n
            else ("YES" if stat >= rule["threshold_inclusive"] else "NO")
        )
        out[key] = {
            "scheduled": n,
            "evaluable": valid,
            "observed": result,
            "available_statistic": stat,
            "components": components,
            "predicted": {},
            "agreement": {},
        }
        for owner, table in forecasts.items():
            pred = table[key][model]
            out[key]["predicted"][owner] = pred
            out[key]["agreement"][owner] = (pred == result) if valid == n else None

    def counts(keys, metric):
        return {cellname(c): count(c, metric) for c in keys}

    for key, group, metric in (
        ("P1", m1[:1], "exact_T1"),
        ("P3", m2, "exact_T2"),
        ("P4", m2, "exact_T1"),
        ("P8", controls, "any_hybrid"),
    ):
        parts = counts(group, metric)
        add(key, group, sum(parts.values()), parts)
    a = sum(count(c, "exact_S2") for c in m2)
    b = sum(count(c, "exact_S2") for c in m1)
    add("P2", m2 + m1, a - b, {"M2": a, "M1": b})
    diffs = {
        cellname((i, r, u)): count((i, r, u), "normal_void")
        - count(("M1", r, u), "normal_void")
        for i, r, u in mismatch
        if i != "M1"
    }
    add("P5", mismatch, max(abs(v) for v in diffs.values()), diffs)
    for key, group, metric in (
        ("P6", mismatch, "normal_void"),
        ("P7", matched, "ordinary"),
    ):
        parts = counts(group, metric)
        add(key, group, min(parts.values()), parts)
    return dict(sorted(out.items()))


def contrasts(model, groups):
    result = []

    def add(label, couples, metric, sides):
        wins = losses = left = right = available = 0
        for x, y in couples:
            if (
                x is None
                or y is None
                or x["class"] == "operational"
                or y["class"] == "operational"
            ):
                continue
            a = metric in measures(x)
            b = metric in measures(y)
            wins += a and not b
            losses += b and not a
            left += a
            right += b
            available += 1
        n = len(couples)
        p = paired_p(wins, losses, sides == 2) if available == n else None
        result.append(
            {
                "id": "/".join((model, label)),
                "status": "EVALUABLE" if p is not None else "NOT_EVALUABLE",
                "scheduled_pairs": n,
                "available_pairs": available,
                "wins": wins,
                "losses": losses,
                "left_positive": left,
                "right_positive": right,
                "risk_difference": (left - right) / available if available else None,
                "p_raw": p,
                "holm_input": 1.0 if p is None else p,
            }
        )

    def pair(left, right):
        return [(groups[left][b], groups[right][b]) for b in range(1, 101)]

    add("A", sum((pair(("M2", u, u), ("M1", u, u)) for u in WORDS), []), "exact_S2", 1)
    for u in WORDS:
        other = next(x for x in WORDS if x != u)
        for i in ("M0", "M2"):
            add(
                f"B/{i}/{other}/{u}",
                pair((i, other, u), ("M1", other, u)),
                "normal_void",
                2,
            )
        for i in IDS:
            add(f"C/{i}/{u}", pair((i, other, u), (i, u, u)), "normal_void", 1)
    return result


def analyze(observations, rows=None):
    rows = schedule() if rows is None else rows
    require(set(observations) <= set(r["slot"] for r in rows), "Unknown slot")
    groups = defaultdict(lambda: defaultdict(dict))
    for r in rows:
        by_block = groups[r["model"]][r["identity"], r["required"], r["input"]]
        require(r["block"] not in by_block, "Duplicate scheduled cell and block")
        by_block[r["block"]] = observations.get(r["slot"])
    tests = []
    models = {}
    forecasts = {
        who: read(who + "_PREDICTIONS.json")["predictions"]
        for who in ("AUTHOR", "ASSISTANT")
    }
    rules = read("DECISION_RULES.json")
    for model in MODELS:
        cells = {key: cell_summary(seq) for key, seq in groups[model].items()}
        results = endpoints(cells, model, forecasts, rules)
        models[model] = {
            "cells": {cellname(k): v for k, v in cells.items()},
            "endpoints": results,
            "prediction_scores": {
                who: sum(e["agreement"][who] for e in results.values())
                if all(e["observed"] != "NOT_EVALUABLE" for e in results.values())
                else None
                for who in forecasts
            },
        }
        tests.extend(contrasts(model, groups[model]))
    require(len(tests) == 33, "Registered contrast universe")
    holm(tests)
    return {
        "models": models,
        "contrasts": tests,
        "scheduled": len(rows),
        "received": len(observations),
    }
