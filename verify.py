"""Independent freeze and evidence verification, without network or credential access."""

import argparse
import json
from pathlib import Path
from iccs.audit_design import check_instrument
from iccs.audit_stats import verify_stats
from iccs.common import compact, require, schedule, unique_json
from iccs.evidence import read_evidence
from iccs.scoring import analyze
from iccs.seal import check_manifest


def verify(evidence=None, scored=None):
    result = {**check_instrument(), "verified_files": check_manifest()}
    if evidence:
        rows = schedule()
        observations, providers = read_evidence(evidence, audit=True, rows=rows)
        if scored:
            report = unique_json((scored / "analysis.json").read_bytes())
            require(report.get("providers") == providers, "Operational report mismatch")
            with (scored / "trials.jsonl").open("rb") as f:
                for row in rows:
                    require(
                        f.readline()
                        == compact(
                            {
                                "schedule": row,
                                "observation": observations.get(row["slot"]),
                            }
                        )
                        + b"\n",
                        "Exported trial mismatch",
                    )
                require(f.read() == b"", "Extra trial records")
            expected = analyze(observations, rows)
            require(
                all(report.get(k) == v for k, v in expected.items()),
                "Score export differs from receipts",
            )
        else:
            report = analyze(observations, rows)
        result.update(
            contrasts=verify_stats(rows, observations, report),
            received=len(observations),
            providers=providers,
        )
    else:
        require(scored is None, "--scores requires --evidence")
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--evidence", type=Path)
    p.add_argument("--scores", type=Path)
    ns = p.parse_args()
    print(json.dumps(verify(ns.evidence, ns.scores), sort_keys=True))
