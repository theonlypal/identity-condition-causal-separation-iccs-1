"""ICCS-1 public interface. An invocation without arguments validates the instrument offline."""

import argparse
import json
from pathlib import Path
import sys
from iccs.common import ROOT, require, schedule, unique_json
from iccs.seal import check_manifest
from iccs.audit_design import check_instrument


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    subs = p.add_subparsers(dest="command")
    subs.add_parser(
        "validate",
        help="Independently reconstruct all requests and verify the sealed tree offline",
    )
    gen = subs.add_parser(
        "generate",
        help="Regenerate provider bodies and manifests to an empty external directory",
    )
    gen.add_argument("--out", type=Path, required=True)
    subs.add_parser("schedule", help="Print all 5,400 ordered JSONL slots")
    est = subs.add_parser(
        "estimate",
        help="Compute conservative admission reservations with operator-supplied prices",
    )
    est.add_argument("--provider", choices=("openai", "google"), required=True)
    est.add_argument("--rates", type=Path, required=True)
    for name in ("run", "resume"):
        task = subs.add_parser(
            name,
            help="Explicit authorized provider execution"
            if name == "run"
            else "Continue an existing provider journal",
        )
        task.add_argument("--provider", choices=("openai", "google"), required=True)
        task.add_argument("--authorization", type=Path, required=True)
        task.add_argument("--evidence", type=Path, required=True)
        task.add_argument("--authorize-live", action="store_true")
    ns = p.parse_args(argv)
    if ns.command in (None, "validate"):
        return {**check_instrument(), "verified_files": check_manifest()}
    if ns.command == "generate":
        from iccs.design import products

        out = ns.out.resolve()
        require(
            not out.is_relative_to(ROOT)
            and (not out.exists() or out.is_dir() and not any(out.iterdir())),
            "Generation requires an empty directory outside the freeze",
        )
        out.mkdir(parents=True, exist_ok=True)
        for name, raw in products().items():
            require(
                raw == (ROOT / name).read_bytes(), "Generated file differs: " + name
            )
            target = out / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        return check_instrument()
    if ns.command == "schedule":
        sys.stdout.buffer.write((ROOT / "SCHEDULE.jsonl").read_bytes())
        return
    if ns.command == "estimate":
        from iccs.authorization import amounts, reserve

        rates = unique_json(ns.rates.read_bytes())
        amounts(
            {"provider": ns.provider, "rates": rates, "usd_cap": 1, "token_cap": 1},
            ns.provider,
        )
        totals = {}
        for row in schedule():
            if row["provider"] != ns.provider:
                continue
            used = reserve(row, (ROOT / row["request"]).read_bytes(), rates)
            acc = totals.setdefault(row["model"], [0, 0])
            acc[0] += used[0]
            acc[1] += used[1]
        return {
            m: {"reserved_tokens": v[0], "reserved_nano_usd": v[1]}
            for m, v in totals.items()
        }
    from iccs.runtime import execute

    return execute(ns)


if __name__ == "__main__":
    try:
        result = main()
        if result is not None:
            print(json.dumps(result, sort_keys=True))
    except (ValueError, OSError, KeyError) as e:
        sys.exit(str(e))
