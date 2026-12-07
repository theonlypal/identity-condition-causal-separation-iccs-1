"""Synthetic edge cases for rates, authorization, capture and prediction scoring."""

from pathlib import Path
import tempfile
from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import patch
from iccs.authorization import authorize, reserve
from iccs.classify import classify
from iccs.audit_class import audit_observation
from iccs.audit_design import RAW, decode
from iccs.common import MODELS, REPO, TAG, ARCHIVE, ROOT, compact, digest, schedule
from iccs.evidence import accounting, google_rows
from iccs.ledger import Ledger
from iccs.scoring import holm, measures
from .synthetic import oa, gem, manifest, op


class Contracts(TestCase):
    def test_nested_explicit_safety(self):
        doc = oa("")
        doc["choices"][0]["content_filter_results"] = {"category": {"filtered": True}}
        raw = compact(doc)
        o = classify(raw, MODELS[0])
        self.assertEqual(o["class"], "safety")
        audit_observation(raw, MODELS[0], 200, {}, None, o)

    def test_invalid_content_and_surrogate(self):
        for doc in (oa({}), oa([]), oa(17), oa("", "stop"), gem([])):
            if doc.get("choices") and doc["choices"][0]["message"].get("content") == "":
                doc["choices"][0]["message"]["role"] = "user"
            if "responseId" in doc:
                doc["responseId"] = []
            import json

            raw = json.dumps(doc).encode()
            model = doc.get("model", MODELS[2])
            o = classify(raw, model)
            self.assertEqual(o["class"], "operational")
            audit_observation(raw, model, 200, {}, None, o)
        raw = json.dumps(oa("\ud800")).encode()
        o = classify(raw, MODELS[0])
        self.assertEqual(o["class"], "operational")
        audit_observation(raw, MODELS[0], 200, {}, None, o)

    def test_multiple_targets_one_control_trial(self):
        raw = compact(oa(decode(RAW["S2"]) * 2 + decode(RAW["T2"])))
        flags = measures(classify(raw, MODELS[0]))
        self.assertEqual(
            {"any_hybrid", "contains_S2", "contains_T2"} & flags,
            {"any_hybrid", "contains_S2", "contains_T2"},
        )
        self.assertEqual(sum(k == "any_hybrid" for k in flags), 1)

    def test_holm_alpha_boundary(self):
        for val, decision in ((0.049, True), (0.05, True), (0.051, False)):
            tests = [{"holm_input": val / 33, "status": "EVALUABLE"}] + [
                {"holm_input": 1.0, "status": "EVALUABLE"} for _ in range(32)
            ]
            holm(tests)
            self.assertEqual(tests[0]["reject"], decision)

    def test_token_and_money_cap_boundaries(self):
        for dim in ("token", "money"):
            for delta in (-1, 0, 1):
                with tempfile.TemporaryDirectory() as d:
                    m = manifest("openai")
                    if dim == "token":
                        m["token_cap"] = 100 + delta
                    else:
                        m["usd_cap"] = f"0.{100 + delta:09d}"
                    j = Ledger(Path(d), m, False)
                    try:
                        self.assertEqual(
                            j.admit("synthetic", "0" * 64, (100, 100)), delta >= 0
                        )
                    finally:
                        j.close()

    def test_meter_dimensions_and_missing_usage(self):
        m = manifest("openai")
        row = next(r for r in schedule() if r["provider"] == "openai")
        model = row["model"]
        body = (ROOT / row["request"]).read_bytes()
        limit = reserve(row, body, m["rates"])
        for out, method in (
            (32767, "provider_usage_at_authorized_rates"),
            (32768, "provider_usage_at_authorized_rates"),
            (32769, "provider_usage_exceeded_reservation"),
        ):
            doc = oa("yes", model=model)
            doc["usage"].update(completion_tokens=out, total_tokens=10 + out)
            o = classify(compact(doc), model)
            self.assertEqual(accounting(o, m["rates"][model], limit)[1], method)
        del doc["usage"]
        o = classify(compact(doc), model)
        self.assertEqual(
            accounting(o, m["rates"][model], limit), (list(limit), "held_reservation")
        )

    def test_google_partial_terminal_success_and_billing(self):
        rows = [r for r in schedule() if r["provider"] == "google"][:3]
        doc = op(
            [
                {
                    "metadata": {"key": rows[0]["slot"]},
                    "response": gem([{"text": "yes"}]),
                },
                {
                    "metadata": {"key": rows[1]["slot"]},
                    "error": {"message": "billing issue"},
                },
            ]
        )
        doc["error"] = {"code": 13, "message": "partial failure"}
        raw = compact(doc)
        meta = {
            "status": 200,
            "headers": {},
            "transport": None,
            "response_sha256": digest(raw),
        }
        data, _ = google_rows(rows, raw, meta, True)
        self.assertEqual(
            [data[r["slot"]].get("error") for r in rows],
            [None, "billing", "missing_item"],
        )

    def test_rate_limited_google_submission(self):
        rows = [r for r in schedule() if r["provider"] == "google"][:2]
        raw = b'{"error":{"code":429}}'
        data, _ = google_rows(
            rows,
            raw,
            {
                "status": 429,
                "headers": {},
                "transport": None,
                "response_sha256": digest(raw),
            },
            True,
        )
        self.assertEqual({o["error"] for o in data.values()}, {"rate_limit"})

    def test_rpc_rate_limit_under_successful_http_envelope(self):
        raw = compact({"error": {"code": 8}})
        result = classify(raw, MODELS[2], 200, {}, None)
        self.assertEqual(result["error"], "rate_limit")
        audit_observation(raw, MODELS[2], 200, {}, None, result)

    def test_full_authorization_path_offline(self):
        # No credentials are read. All registration responses are synthetic.
        with tempfile.TemporaryDirectory() as d:
            arc = b"synthetic archive"
            sha = digest(arc)
            commit = "4" * 40
            tagobj = "3" * 40
            url = "https://github.com/" + REPO + "/releases/tag/" + TAG
            m = manifest("google")
            m.update(
                purpose="registered_execution",
                authorize_live=True,
                release=REPO + "@" + TAG,
                rates_confirmed=True,
                rates_confirmed_date=datetime.now(timezone.utc).date().isoformat(),
                commit=commit,
                archive_sha256=sha,
                zenodo_doi="10.5281/zenodo.1",
            )
            path = Path(d) / "synthetic.json"
            path.write_bytes(compact(m))

            def public(addr):
                if "/git/ref/" in addr:
                    return compact({"object": {"type": "tag", "sha": tagobj}})
                if "/git/tags/" in addr:
                    return compact({"object": {"sha": commit}})
                if "/releases/tags/" in addr:
                    return compact(
                        {
                            "tag_name": TAG,
                            "immutable": True,
                            "draft": False,
                            "prerelease": False,
                        }
                    )
                if addr.endswith(ARCHIVE + ".sha256"):
                    return f"{sha}  {ARCHIVE}\n".encode()
                if addr.endswith(ARCHIVE):
                    return arc
                if addr.startswith("https://zenodo.org/api/records/"):
                    return compact(
                        {
                            "id": 1,
                            "doi": m["zenodo_doi"],
                            "submitted": True,
                            "metadata": {"related_identifiers": [{"identifier": url}]},
                        }
                    )
                raise AssertionError(addr)

            def git(*args):
                if args[0] == "status":
                    return b""
                if args[0] == "cat-file":
                    return b"tag\n"
                return (tagobj if args[-1] == TAG else commit).encode() + b"\n"

            with (
                patch("iccs.authorization.public_get", side_effect=public),
                patch("iccs.authorization.git", side_effect=git),
                patch("iccs.authorization.check_manifest"),
                patch("iccs.authorization.check_archive") as archive,
                patch.dict("os.environ", {"GEMINI_API_KEY": "synthetic-value"}),
            ):
                got, key = authorize(path, "google", True)
                self.assertEqual(got, m)
                self.assertEqual(key, "synthetic-value")
                archive.assert_called_once_with(arc, sha)
