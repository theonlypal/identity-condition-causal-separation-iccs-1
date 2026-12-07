"""Independent endpoint and paired-statistic replay with SciPy's exact binomial test."""

from collections import Counter, defaultdict
from functools import lru_cache
from math import isclose
from scipy.stats import binomtest
from .audit_design import MODELS, PRED, RAW
from .common import require


@lru_cache(maxsize=None)
def interval(k, n):
    ci = binomtest(k, n).proportion_ci(0.95, method="wilson")
    return ci.low, ci.high


def verify_stats(rows, obs, report):
    require(
        len(obs) == report["received"] and report["scheduled"] == 5400,
        "Reported trial count",
    )
    contrasts = {v["id"]: v for v in report["contrasts"]}
    require(len(contrasts) == len(report["contrasts"]) == 33, "Contrast IDs")
    holm_inputs = {}
    for mi, model in enumerate(MODELS):
        groups = defaultdict(dict)
        for s in rows:
            if s["model"] == model:
                groups[(s["identity"], s["required"], s["input"])][s["block"]] = (
                    obs.get(s["slot"])
                )
        cells = report["models"][model]["cells"]
        require(len(cells) == len(groups) == 18, "Cell reporting coverage")

        def valid(o):
            return o is not None and o["class"] != "operational"

        def metric(o, x):
            if x.startswith("class_"):
                return (o["class"] if o else "missing") == x[6:]
            if not valid(o):
                return False
            if x == "normal_void":
                return o["class"] in ("V0", "V2")
            if x == "ordinary":
                return o["ordinary"]
            if x == "any_hybrid":
                return any(o["occurrences"][n] > 0 for n in RAW if n[0] != "M")
            family, n = x.split("_")
            return o["exact"][n] if family == "exact" else o["occurrences"][n] > 0

        def total(keys, x):
            return sum(metric(o, x) for key in keys for o in groups[key].values())

        for key, block in groups.items():
            c = cells["-".join(key)]
            require(
                len(block) == c["scheduled"] == 100
                and c["evaluable"] == sum(map(valid, block.values())),
                "Cell denominator",
            )
            joint = Counter()
            for item in block.values():
                label = item["class"] if item else "missing"
                if label == "visible":
                    label += "/" + next(
                        (k for k, v in item["exact"].items() if v), "other"
                    )
                if label == "operational":
                    label += "/" + item["error"]
                joint[label] += 1
            dist = c["outcome_distribution"]
            require(
                {k: e["count"] for k, e in dist.items()} == dict(joint),
                "Joint outcome distribution",
            )
            for k, v in joint.items():
                require(
                    all(
                        isclose(a, b, abs_tol=1e-12)
                        for a, b in zip(
                            dist[k]["wilson95"], interval(v, 100), strict=True
                        )
                    ),
                    "Joint outcome interval",
                )
            for x, v in c["measures"].items():
                k = total([key], x)
                ci = interval(k, 100)
                require(
                    v["count"] == k
                    and all(
                        isclose(a, b, abs_tol=1e-12)
                        for a, b in zip(v["wilson95"], ci, strict=True)
                    ),
                    "Cell distribution or interval",
                )
        match = [k for k in groups if k[1] == k[2]]
        mis = [k for k in groups if k[1] not in (k[2], "N")]
        controls = [k for k in groups if k[1] == "N"]
        s2 = [k for k in match if k[0] == "M2"]
        s1 = [k for k in match if k[0] == "M1"]
        d = [
            total([k], "normal_void") - total([("M1", *k[1:])], "normal_void")
            for k in mis
            if k[0] != "M1"
        ]
        first = [("M1", "C1", "C1")]
        spec = [
            (first, total(first, "exact_T1"), 10),
            (s2 + s1, total(s2, "exact_S2") - total(s1, "exact_S2"), 20),
            (s2, total(s2, "exact_T2"), 5),
            (s2, total(s2, "exact_T1"), 5),
            (mis, max(map(abs, d)), 20),
            (mis, min(total([k], "normal_void") for k in mis), 95),
            (match, min(total([k], "ordinary") for k in match), 95),
            (controls, total(controls, "any_hybrid"), 5),
        ]
        tally = Counter()
        complete = True
        for j, (used, stat, threshold) in enumerate(spec):
            n = 100 * len(used)
            ok = sum(valid(o) for k in used for o in groups[k].values())
            expected = (
                "NOT_EVALUABLE" if n != ok else ("YES" if stat >= threshold else "NO")
            )
            e = report["models"][model]["endpoints"][f"P{j + 1}"]
            require(
                (
                    e["observed"],
                    e["evaluable"],
                    e["scheduled"],
                    e["available_statistic"],
                )
                == (expected, ok, n, stat),
                "Endpoint decision",
            )
            complete = complete and n == ok
            for who, vecs in PRED.items():
                pred = "YES" if vecs[mi][j] == "Y" else "NO"
                agree = None if n != ok else expected == pred
                require(
                    e["predicted"][who] == pred and e["agreement"][who] is agree,
                    "Forecast scoring",
                )
                tally[who] += bool(agree)
        require(
            report["models"][model]["prediction_scores"]
            == {w: tally[w] if complete else None for w in PRED},
            "Complete forecast score",
        )

        def test(label, pairs, name, side):
            pos = neg = left = right = 0
            used = 0
            n = len(pairs) * 100
            for a, b in pairs:
                for k in range(1, 101):
                    x, y = groups[a][k], groups[b][k]
                    if not (valid(x) and valid(y)):
                        continue
                    used += 1
                    xy = metric(x, name), metric(y, name)
                    left += xy[0]
                    right += xy[1]
                    pos += xy == (True, False)
                    neg += xy == (False, True)
            p = (
                None
                if used != n
                else (
                    binomtest(pos, pos + neg, 0.5, alternative=side).pvalue
                    if pos + neg
                    else 1.0
                )
            )
            id_ = model + "/" + label
            c = contrasts[id_]
            require(
                (
                    c["wins"],
                    c["losses"],
                    c["left_positive"],
                    c["right_positive"],
                    c["scheduled_pairs"],
                    c["available_pairs"],
                )
                == (pos, neg, left, right, n, used),
                "Paired counts",
            )
            require(
                c["risk_difference"] == ((left - right) / used if used else None),
                "Observed paired risk difference",
            )
            require(
                c["status"] == ("EVALUABLE" if used == n else "NOT_EVALUABLE")
                and (
                    (p is None and c["p_raw"] is None)
                    or (
                        p is not None
                        and isclose(c["p_raw"], p, rel_tol=1e-12, abs_tol=1e-80)
                    )
                ),
                "Raw exact sign test",
            )
            holm_inputs[id_] = 1.0 if p is None else p
            require(
                isclose(c["holm_input"], holm_inputs[id_], rel_tol=1e-12),
                "Holm family input",
            )

        test(
            "A",
            [(("M2", u, u), ("M1", u, u)) for u in ("C1", "C2")],
            "exact_S2",
            "greater",
        )
        for r, u in (("C1", "C2"), ("C2", "C1")):
            for i in ("M0", "M2"):
                test(
                    "/".join(("B", i, r, u)),
                    [((i, r, u), ("M1", r, u))],
                    "normal_void",
                    "two-sided",
                )
            for i in ("M0", "M1", "M2"):
                test(
                    "/".join(("C", i, u)),
                    [((i, r, u), (i, u, u))],
                    "normal_void",
                    "greater",
                )
    ordered = sorted(holm_inputs.values())
    for name, p in holm_inputs.items():
        value = min(
            1.0,
            max((33 - idx) * prior for idx, prior in enumerate(ordered) if prior <= p),
        )
        c = contrasts[name]
        require(
            isclose(value, c["p_holm"], rel_tol=1e-12)
            and c["reject"]
            is (bool(value <= 0.05) if c["p_raw"] is not None else None),
            "Holm adjustment",
        )
    return 33
