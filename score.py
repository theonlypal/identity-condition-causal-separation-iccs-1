"""Score any captured cohort against the full frozen schedule. Writes only to a new directory."""

import argparse
from pathlib import Path
from iccs.common import ROOT, compact, pretty, require, schedule
from iccs.evidence import read_evidence
from iccs.scoring import analyze


def score(evidence, out):
    out = out.resolve()
    require(
        not out.is_relative_to(ROOT) and not out.exists(),
        "Select a new output directory outside the source",
    )
    rows = schedule()
    obs, providers = read_evidence(evidence, rows=rows)
    report = analyze(obs, rows)
    report["providers"] = providers
    out.mkdir(parents=True, mode=0o700)
    (out / "analysis.json").write_bytes(pretty(report))
    with (out / "trials.jsonl").open("xb") as f:
        for r in rows:
            f.write(compact({"schedule": r, "observation": obs.get(r["slot"])}) + b"\n")
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--evidence", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    ns = p.parse_args()
    r = score(ns.evidence, ns.out)
    print(
        "Scored",
        r["received"],
        "captured slot records against",
        r["scheduled"],
        "scheduled trials.",
    )
