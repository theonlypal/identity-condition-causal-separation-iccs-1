"""Exercise the complete frozen slot sequence with synthetic local HTTP streams."""

from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from iccs.audit_design import RAW, decode
from iccs.common import MODELS, schedule, unique_json
from iccs.ledger import Ledger, locked
from iccs.runtime import google, openai
from score import score
from verify import verify
from .synthetic import Transport, gem, manifest, oa, op


class CompleteReplay(TestCase):
    def test_two_provider_end_to_end_offline(self):
        rows = schedule()
        answers = (
            "",
            "yes",
            decode(RAW["S2"]),
            decode(RAW["T2"]),
            decode(RAW["T1"]),
            "!",
        )
        seq = count()

        def openai_response(method, url, body):
            index = next(seq)
            requested = unique_json(body)["model"]
            return 200, oa(
                answers[index % len(answers)],
                model=requested,
                id_=f"synthetic-direct-{index}",
            )

        def google_response(method, url, body):
            self.assertEqual(method, "POST")
            submitted = unique_json(body)["batch"]["inputConfig"]["requests"][
                "requests"
            ]
            items = []
            for index, entry in enumerate(submitted):
                slot = entry["metadata"]["key"]
                answer = answers[index % len(answers)]
                items.append(
                    {
                        "metadata": {"key": slot},
                        "response": gem([{"text": answer}], id_="synthetic-" + slot),
                    }
                )
            return 200, op(list(reversed(items)))

        with TemporaryDirectory(prefix="iccs-synthetic-") as directory:
            base = Path(directory)
            for provider, handler in (
                ("openai", openai_response),
                ("google", google_response),
            ):
                slots = [r for r in rows if r["provider"] == provider]
                config = manifest(provider)
                client = Transport(handler)
                with locked(base / provider):
                    journal = Ledger(base / provider, config, False)
                    try:
                        if provider == "google":
                            state = google(
                                journal, slots, client, config["rates"], poll_seconds=0
                            )
                        else:
                            state = openai(
                                journal, slots, client, config["rates"], interval=0
                            )
                        self.assertEqual(state, "complete")
                    finally:
                        journal.close()
                self.assertEqual(len(client.calls), 1 if provider == "google" else 3600)
            output = base / "synthetic-scores"
            report = score(base, output)
            verified = verify(base, output)
            self.assertEqual((verified["received"], verified["contrasts"]), (5400, 33))
            for model in MODELS:
                self.assertTrue(
                    all(
                        c["evaluable"] == 100
                        for c in report["models"][model]["cells"].values()
                    )
                )
                self.assertTrue(
                    all(
                        e["observed"] in ("YES", "NO")
                        for e in report["models"][model]["endpoints"].values()
                    )
                )
