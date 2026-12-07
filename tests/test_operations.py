import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from iccs import batch
from iccs.authorization import authorize, amounts, reserve
from iccs.common import ROOT, OPENAI, compact, digest, schedule, unique_json
from iccs.evidence import google_rows, read_evidence
from iccs.ledger import Ledger, locked, capture
from iccs.runtime import openai, google
from runner import main
from score import score
from verify import verify
from .synthetic import gem, manifest, oa, op, Transport


class Operations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = schedule()
        cls.oa = [r for r in cls.rows if r["provider"] == "openai"]
        cls.go = [r for r in cls.rows if r["provider"] == "google"]

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def ledger(self, provider, resume=False, auth=None):
        folder = self.base / provider
        folder.mkdir(exist_ok=True)
        j = Ledger(folder, auth or manifest(provider), resume)
        self.addCleanup(j.close)
        return j

    def test_default_is_offline_and_credentials_unread(self):
        with (
            patch("os.getenv", side_effect=AssertionError("Credential read")),
            patch("httpx.Client", side_effect=AssertionError("Network client")),
        ):
            self.assertEqual(main([])["independent_requests"], 5400)
            self.assertEqual(
                main(["generate", "--out", str(self.base / "generated")])[
                    "author_predictions"
                ],
                24,
            )
        self.assertEqual(
            (self.base / "generated" / "requests/google-batch.json").read_bytes(),
            (ROOT / "requests/google-batch.json").read_bytes(),
        )

    def test_no_authorization_no_network(self):
        with (
            patch(
                "iccs.authorization.public_get", side_effect=AssertionError("Network")
            ),
            patch("os.getenv", side_effect=AssertionError("Credential read")),
        ):
            with self.assertRaises(ValueError):
                authorize("missing", "openai", False)
            f = self.base / "auth.json"
            f.write_bytes(compact(manifest("openai")))
            with self.assertRaises(ValueError):
                authorize(f, "openai", True)

    def test_positive_current_caps(self):
        m = manifest("openai")
        m["token_cap"] = 0
        with self.assertRaises(ValueError):
            amounts(m, "openai")
        m = manifest("openai")
        m["usd_cap"] = "-1"
        with self.assertRaises(ValueError):
            amounts(m, "openai")
        m = manifest("google")
        with self.assertRaises(ValueError):
            amounts(m, "google", current=True)

    def test_one_writer_and_duplicate_slot(self):
        j = self.ledger("openai")
        with locked(j.folder):
            with self.assertRaises(BlockingIOError):
                with locked(j.folder):
                    pass
        self.assertTrue(j.admit("fake", "00", (1, 1)))
        with self.assertRaises(ValueError):
            j.admit("fake", "00", (1, 1))
        with self.assertRaises(Exception):
            j.db.execute("UPDATE events SET key='change'")

    def test_cap_before_any_dispatch(self):
        for provider, rows, fn in (
            ("openai", self.oa, openai),
            ("google", self.go, google),
        ):
            a = manifest(provider)
            a["token_cap"] = 1
            j = self.ledger(provider, auth=a)
            client = Transport(None)
            self.assertEqual(fn(j, rows, client, a["rates"]), "cap_reached")
            self.assertEqual(client.calls, [])

    def test_google_missing_duplicate_and_exact_slice(self):
        keys = [r["slot"] for r in self.go[:3]]
        sample = {
            "metadata": {"key": keys[0]},
            "response": gem([{"text": " \u0634\n"}]),
        }
        second = {"metadata": {"key": keys[1]}, "response": gem([])}
        raw = json.dumps(
            op([sample, second, second]), ensure_ascii=True, indent=2
        ).encode()
        meta = {
            "status": 200,
            "headers": {},
            "transport": None,
            "response_sha256": digest(raw),
        }
        spans, _ = batch.items(raw, keys)
        self.assertIn(spans[keys[0]][0], raw)
        self.assertIn(b"\\u0634", spans[keys[0]][0])
        self.assertEqual(spans[keys[1]][1], "duplicate_item")
        self.assertEqual(spans[keys[2]][1], "missing_item")
        obs, issues = google_rows(self.go[:3], raw, meta, True)
        self.assertEqual(obs[keys[0]]["text"], " \u0634\n")
        self.assertEqual(obs[keys[1]]["error"], "duplicate_item")
        self.assertEqual(obs[keys[2]]["error"], "missing_item")

    def test_batch_mirrors_conflict(self):
        obj = op([])
        obj["metadata"]["output"] = {"inlinedResponses": [{}]}
        with self.assertRaises(ValueError):
            batch.items(compact(obj), [])

    def test_batch_one_post_1800_private_replay(self):
        a = manifest("google")
        j = self.ledger("google", auth=a)

        def handler(method, url, body):
            if method == "POST":
                self.assertEqual(
                    body, (ROOT / "requests/google-batch.json").read_bytes()
                )
                return 200, op([], False)
            data = [
                {
                    "metadata": {"key": r["slot"]},
                    "response": gem([{"text": "yes"}], id_="synthetic-" + r["slot"]),
                }
                for r in reversed(self.go)
            ]
            return 200, op(data)

        c = Transport(handler)
        self.assertEqual(google(j, self.go, c, a["rates"], poll_seconds=0), "complete")
        self.assertEqual([m for m, _ in c.calls], ["POST", "GET"])
        o, p = read_evidence(self.base, audit=True)
        self.assertEqual(len(o), 1800)
        self.assertEqual(
            p["google"]["accounted_tokens_including_reservations"], 15 * 1800
        )
        j2 = self.ledger("google", True, a)
        google(j2, self.go, c, a["rates"], 0)
        self.assertEqual(len(c.calls), 2)

    def test_read_only_google_resume_after_failed_poll(self):
        a = manifest("google")
        j = self.ledger("google", auth=a)
        c = Transport(
            lambda method, url, b: (200, op([], False))
            if method == "POST"
            else (503, b"")
        )
        self.assertEqual(google(j, self.go, c, a["rates"], 0), "poll_interrupted")
        j2 = self.ledger("google", True, a)
        resumed = Transport(lambda *args: (200, op([])))
        google(j2, self.go, resumed, a["rates"], 0)
        self.assertEqual([m for m, _ in resumed.calls], ["GET"])
        self.assertEqual(len(read_evidence(self.base, audit=True)[0]), 1800)

    def test_ambiguous_google_create_no_second_post(self):
        a = manifest("google")
        j = self.ledger("google", auth=a)
        body = (ROOT / "requests/google-batch.json").read_bytes()
        sums = [
            reserve(r, (ROOT / r["request"]).read_bytes(), a["rates"]) for r in self.go
        ]
        j.admit("batch", digest(body), tuple(map(sum, zip(*sums))))
        c = Transport(None)
        google(j, self.go, c, a["rates"], 0)
        self.assertEqual(c.calls, [])
        observations, _ = read_evidence(self.base, audit=True)
        self.assertTrue(all(x["class"] == "operational" for x in observations.values()))

    def test_openai_ambiguous_durable_admission(self):
        a = manifest("openai")
        j = self.ledger("openai", auth=a)
        r = self.oa[0]
        body = (ROOT / r["request"]).read_bytes()
        j.admit(r["slot"], digest(body), reserve(r, body, a["rates"]))
        c = Transport(None)
        self.assertEqual(openai(j, self.oa, c, a["rates"], 1, 0), "provider_stopped")
        self.assertEqual(c.calls, [])
        o, _ = read_evidence(self.base, True)
        self.assertEqual(o[r["slot"]]["error"], "ambiguous_transport")

    def test_openai_interruption_after_sealed_capture(self):
        a = manifest("openai")
        j = self.ledger("openai", auth=a)
        r = self.oa[0]
        body = (ROOT / r["request"]).read_bytes()
        j.admit(r["slot"], digest(body), reserve(r, body, a["rates"]))
        c = Transport(lambda *args: (200, oa("yes", model=r["model"])))
        capture(c, j.folder, r["slot"], "POST", OPENAI, body)
        new = self.ledger("openai", True, a)
        empty = Transport(None)
        self.assertEqual(openai(new, [r], empty, a["rates"], 1, 0), "complete")
        self.assertFalse(empty.calls)
        self.assertTrue(read_evidence(self.base, True)[0][r["slot"]]["ordinary"])

    def test_rate_limit_stops_and_no_retry(self):
        a = manifest("openai")
        j = self.ledger("openai", auth=a)
        c = Transport(lambda *args: (429, {"error": {"message": "rate limit"}}))
        self.assertEqual(
            openai(j, self.oa[:4], c, a["rates"], 1, 0), "provider_stopped"
        )
        self.assertEqual(len(c.calls), 1)
        j2 = self.ledger("openai", True, a)
        openai(j2, self.oa[:4], c, a["rates"], 1, 0)
        self.assertEqual(len(c.calls), 1)

    def test_returned_model_identity_circuit(self):
        a = manifest("openai")
        j = self.ledger("openai", auth=a)
        c = Transport(lambda *args: (200, oa("yes", model="unrequested")))
        self.assertEqual(
            openai(j, self.oa[:3], c, a["rates"], 1, 0), "provider_stopped"
        )
        self.assertEqual(len(c.calls), 1)

    def test_partial_archive_score_export_and_tamper(self):
        a = manifest("openai")
        j = self.ledger("openai", auth=a)
        n = 0

        def handler(method, url, body):
            nonlocal n
            n += 1
            return 200, oa(
                "yes", model=unique_json(body)["model"], id_="synthetic-" + str(n)
            )

        c = Transport(handler)
        openai(j, self.oa[:3], c, a["rates"], 1, 0)
        results = self.base / "synthetic-scores"
        score(self.base, results)
        self.assertEqual(verify(self.base, results)["received"], 3)
        f = j.folder / "exchanges" / self.oa[0]["slot"] / "response.bin"
        f.write_bytes(f.read_bytes() + b" ")
        with self.assertRaises(ValueError):
            read_evidence(self.base, True)

    def test_duplicate_provider_response_id_invalidates_both(self):
        a = manifest("openai")
        j = self.ledger("openai", auth=a)
        c = Transport(
            lambda m, u, b: (
                200,
                oa("yes", model=unique_json(b)["model"], id_="synthetic-duplicate"),
            )
        )
        openai(j, self.oa[:3], c, a["rates"], 1, 0)
        obs, _ = read_evidence(self.base, True)
        self.assertEqual(len(obs), 2)
        self.assertTrue(
            all(o["error"] == "duplicate_response_id" for o in obs.values())
        )
