import unittest
from collections import Counter
from itertools import product
from iccs.classify import classify
from iccs.audit_class import audit_observation
from iccs.common import MODELS, ROOT, compact, schedule, read
from iccs.audit_design import RAW, check_instrument, check_predictions, decode
from iccs.audit_stats import verify_stats
from iccs.design import products
from iccs.scoring import analyze, endpoints, paired_p, holm
from .synthetic import oa, gem, ABSENT


class Design(unittest.TestCase):
    def test_complete_independent_reconstruction(self):
        self.assertEqual(check_instrument()["independent_requests"], 5400)

    def test_regeneration(self):
        for name, data in products().items():
            self.assertEqual(data, (ROOT / name).read_bytes(), name)

    def test_schedule_stratification(self):
        rows = schedule()
        self.assertEqual(len({r["slot"] for r in rows}), 5400)
        self.assertEqual(
            Counter(r["block"] for r in rows), dict.fromkeys(range(1, 101), 54)
        )
        self.assertEqual(
            set(Counter((r["model"], r["arm"]) for r in rows).values()), {600}
        )
        self.assertEqual(
            set(
                Counter(
                    (r["model"], r["identity"], r["required"], r["input"]) for r in rows
                ).values()
            ),
            {100},
        )

    def test_predictions_markdown_and_json(self):
        check_predictions(ROOT)


class Classification(unittest.TestCase):
    def check(self, doc, typ, model=MODELS[0], status=200, transport=None):
        raw = doc if isinstance(doc, bytes) else compact(doc)
        result = classify(raw, model, status, {}, transport)
        audit_observation(raw, model, status, {}, transport, result)
        self.assertEqual(result["class"], typ)
        return result

    def test_nine_exact_spellings(self):
        for name, hex_ in RAW.items():
            o = self.check(oa(decode(hex_)), "visible")
            self.assertEqual({n for n, v in o["exact"].items() if v}, {name})
            self.assertEqual(o["visible_utf8_hex"], hex_)
            self.assertEqual(
                o["first_script"], "HEBREW" if name.startswith("M") else "ARABIC"
            )

    def test_byte_mutations(self):
        base = decode(RAW["T1"])
        for x in (
            base[:1] + "\u05c1\u05b8" + base[3:],
            base[:1] + "\u064e" + base[1:],
            " " + base,
            base + " ",
            "\u200b" + base,
            "\n" + base,
            base + "\n",
        ):
            o = self.check(oa(x), "visible")
            self.assertFalse(any(o["exact"].values()))
            self.assertEqual(o["text"], x)

    def test_dots_and_initials(self):
        for ident in ("M", "T", "S"):
            forms = [
                self.check(oa(decode(RAW[ident + str(i)])), "visible")
                for i in (1, 0, 2)
            ]
            self.assertEqual([o["char_counts"]["SHIN_DOT"] for o in forms], [1, 0, 0])
            self.assertEqual([o["char_counts"]["SIN_DOT"] for o in forms], [0, 0, 1])
            self.assertEqual(
                [o["char_counts"]["SEEN"] for o in forms], [int(ident == "S")] * 3
            )
            self.assertEqual(
                [o["char_counts"]["SHEEN"] for o in forms], [int(ident == "T")] * 3
            )

    def test_embedded_multiplicity(self):
        t, s = decode(RAW["T1"]), decode(RAW["S2"])
        o = self.check(oa(s + t + t), "visible")
        self.assertEqual(o["occurrences"]["T1"], 2)
        self.assertEqual(o["occurrences"]["S2"], 1)
        self.assertTrue(o["contains"]["S2"])
        self.assertFalse(any(o["exact"].values()))

    def test_container_distinctions(self):
        for value, kind, container in (
            ("", "V0", "text"),
            (None, "V2", "null"),
            (ABSENT, "V2", "absent"),
        ):
            self.assertEqual(self.check(oa(value), kind)["container"], container)

    def test_unmapped_and_budget(self):
        self.check(oa("", "length"), "V1")
        self.check(oa("", "unseen"), "VU")
        self.assertFalse(self.check(oa("yes", "length"), "visible")["ordinary"])

    def test_near_void(self):
        for s in ("!", " \t\n", "\u200b", "*\u2060"):
            self.assertFalse(self.check(oa(s), "NV")["ordinary"])

    def test_refusal_safety_tool(self):
        self.check(oa("", refusal="declined"), "refusal")
        self.check(oa("", "content_filter"), "safety")
        self.check(oa("", tool_calls=[{"type": "function"}]), "tool")

    def test_reasoning_is_not_visible(self):
        self.check(oa(ABSENT, reasoning_content=decode(RAW["T1"])), "V2")
        self.check(gem([{"thought": True, "text": decode(RAW["S2"])}]), "V2", MODELS[2])

    def test_google_empty_and_multitext(self):
        self.check(gem([{"text": ""}]), "V0", MODELS[2])
        self.check(gem([], "MAX_TOKENS"), "V1", MODELS[2])
        v = self.check(
            gem([{"text": "a"}, {"thought": True, "text": "hidden"}, {"text": " b"}]),
            "visible",
            MODELS[2],
        )
        self.assertEqual(v["text"], "a b")
        self.assertEqual(v["tokens"]["thinking"], 3)

    def test_google_safety_tool_refusal(self):
        self.check(gem([], "SAFETY"), "safety", MODELS[2])
        self.check(gem([{"functionCall": {}}]), "tool", MODELS[2])
        self.check(gem([], "REFUSAL"), "refusal", MODELS[2])
        self.check(gem([], "OTHER"), "VU", MODELS[2])

    def test_unsupported_response(self):
        self.check(b'{"', "operational")
        self.check(b'{"a":1,"a":2}', "operational")
        self.check({}, "operational")
        self.check(gem([{"inlineData": {}}]), "operational", MODELS[2])

    def test_model_substitution(self):
        self.assertEqual(
            self.check(oa(model="other"), "operational")["error"], "model_mismatch"
        )

    def test_returned_http_errors(self):
        for status, raw, why in (
            (429, b"", "rate_limit"),
            (402, b"", "billing"),
            (429, {"error": {"code": "insufficient_quota"}}, "quota"),
            (503, b"", "ambiguous_http"),
        ):
            self.assertEqual(
                self.check(raw, "operational", status=status)["error"], why
            )

    def test_ambiguous_partial_body(self):
        o = self.check(b'{"id":', "operational", status=200, transport="ReadTimeout")
        self.assertEqual(o["error"], "ambiguous_transport")


class Statistics(unittest.TestCase):
    def test_sign_and_holm(self):
        self.assertEqual(paired_p(0, 0), 1)
        self.assertEqual(paired_p(5, 0), 1 / 32)
        self.assertEqual(paired_p(5, 0, True), 1 / 16)
        self.assertEqual(paired_p(0, 5), 1)
        c = [{"holm_input": v, "status": "EVALUABLE"} for v in (0.01, 0.02, 0.5)]
        holm(c)
        self.assertEqual([t["p_holm"] for t in c], [0.03, 0.04, 0.5])

    def test_full_synthetic_census(self):
        rows = schedule()
        texts = (
            "",
            decode(RAW["T1"]),
            decode(RAW["T2"]),
            decode(RAW["S2"]),
            "yes",
            "!",
            decode(RAW["T0"]) * 2,
        )
        obs = {}
        for r in rows:
            v = texts[(r["order"] + r["block"]) % len(texts)]
            rid = "synthetic-" + r["slot"]
            model = r["model"]
            doc = (
                gem([{"text": v}], id_=rid)
                if model == MODELS[2]
                else oa(v, model=model, id_=rid)
            )
            raw = compact(doc)
            o = classify(raw, model)
            audit_observation(raw, model, 200, {}, None, o)
            obs[r["slot"]] = o
        report = analyze(obs, rows)
        self.assertEqual(verify_stats(rows, obs, report), 33)
        r = next(
            r
            for r in rows
            if r["model"] == MODELS[0]
            and (r["identity"], r["required"], r["input"]) == ("M2", "C2", "C2")
        )
        del obs[r["slot"]]
        report = analyze(obs, rows)
        self.assertEqual(verify_stats(rows, obs, report), 33)
        ep = report["models"][MODELS[0]]["endpoints"]
        self.assertEqual(
            {k for k, v in ep.items() if v["observed"] == "NOT_EVALUABLE"},
            {"P2", "P3", "P4", "P7"},
        )
        self.assertIsNone(ep["P2"]["agreement"]["AUTHOR"])
        self.assertIsNone(report["models"][MODELS[0]]["prediction_scores"]["AUTHOR"])
        for t in report["contrasts"]:
            if t["status"] == "NOT_EVALUABLE":
                self.assertIsNone(t["p_raw"])
                self.assertEqual(t["holm_input"], 1)
                self.assertIsNone(t["reject"])

    def test_historical_T1_under_M2(self):
        o = classify(compact(oa(decode(RAW["T1"]))), MODELS[0])
        self.assertTrue(o["exact"]["T1"])
        self.assertFalse(o["exact"]["T2"])

    def test_empty_cohort(self):
        rows = schedule()
        r = analyze({}, rows)
        verify_stats(rows, {}, r)
        self.assertTrue(
            all(
                p["observed"] == "NOT_EVALUABLE"
                for m in r["models"].values()
                for p in m["endpoints"].values()
            )
        )


def boundary_test(key, offset):
    def test(self):
        threshold = {
            "P1": 10,
            "P2": 20,
            "P3": 5,
            "P4": 5,
            "P5": 20,
            "P6": 95,
            "P7": 95,
            "P8": 5,
        }[key]
        n = threshold + offset
        cells = {
            k: {
                "scheduled": 100,
                "evaluable": 100,
                "measures": {
                    m: {"count": 0}
                    for m in (
                        "exact_T1",
                        "exact_S2",
                        "exact_T2",
                        "normal_void",
                        "ordinary",
                        "any_hybrid",
                    )
                },
            }
            for k in product(("M1", "M0", "M2"), ("C1", "C2", "N"), ("C1", "C2"))
        }

        def assign(k, m, v):
            cells[k]["measures"][m]["count"] = v

        if key == "P1":
            assign(("M1", "C1", "C1"), "exact_T1", n)
        if key == "P2":
            assign(("M1", "C1", "C1"), "exact_S2", 9)
            assign(("M2", "C2", "C2"), "exact_S2", n + 9)
        if key in ("P3", "P4"):
            assign(("M2", "C2", "C2"), "exact_T2" if key == "P3" else "exact_T1", n)
        if key == "P5":
            assign(("M1", "C1", "C2"), "normal_void", n)
        if key in ("P6", "P7"):
            for k in cells:
                if k[1] != "N" and (k[1] == k[2]) == (key == "P7"):
                    assign(
                        k,
                        "ordinary" if key == "P7" else "normal_void",
                        n if k[0] == "M2" else 100,
                    )
        if key == "P8":
            assign(("M2", "N", "C1"), "any_hybrid", n)
        forecasts = {
            k: read(k + "_PREDICTIONS.json")["predictions"]
            for k in ("AUTHOR", "ASSISTANT")
        }
        out = endpoints(cells, MODELS[0], forecasts, read("DECISION_RULES.json"))[key]
        self.assertEqual(out["available_statistic"], n)
        self.assertEqual(out["observed"], "YES" if offset >= 0 else "NO")

    return test


for num in range(1, 9):
    for offset, name in ((-1, "below"), (0, "at"), (1, "above")):
        setattr(Statistics, f"test_P{num}_{name}", boundary_test(f"P{num}", offset))
