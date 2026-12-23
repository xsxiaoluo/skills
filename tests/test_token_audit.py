import importlib.util
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "skills/token-optimization/scripts/token_audit.py"
SPEC = importlib.util.spec_from_file_location("token_audit", SCRIPT)
audit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audit)


class TokenAuditTest(unittest.TestCase):
    def test_cli_reads_decimal_prices_from_stdin(self):
        payload = {"currency": "U", "economics": {"gross": 3, "counts": [3, 4],
                   "per_extra": {"compression": 0.2, "rebuild": 0.4, "reread": 0.2}}}
        proc = subprocess.run([sys.executable, "-B", str(SCRIPT), "compact"], check=True,
                              input=json.dumps(payload), text=True, capture_output=True)
        estimate = json.loads(proc.stdout)["estimate"]
        self.assertEqual(estimate["break_even_count"], "3.75")
        self.assertEqual([s["net"] for s in estimate["net_scenarios"]], ["0.6", "-0.2"])

    def test_cache_gap_and_duplicate_handling(self):
        rows = [
            {"id": "a", "session": "s", "model": "m", "route": "r", "ts": 1, "input": 150000, "read": 0},
            {"id": "a", "session": "s", "model": "m", "route": "r", "ts": 1, "input": 150000, "read": 0},
            {"id": "b", "session": "s", "model": "m", "route": "r", "ts": 2, "input": 157000, "read": 100000},
            {"id": "c", "session": "s", "model": "m", "route": "r", "ts": 3, "input": 160000, "read": None},
            {"id": "d", "session": "s", "model": "m", "route": "r", "ts": 4, "input": 161000, "read": 50000},
            {"id": "e", "session": "s", "model": "m", "route": "r", "ts": 5, "input": 159000, "read": 0},
        ]
        report = audit.analyze("cache", {"requests": rows})
        self.assertEqual(report["duplicates"], 1)
        self.assertEqual(report["gap_tokens"], 50000)
        self.assertEqual(report["pairs"], 1)
        self.assertEqual(report["skipped"]["incomplete"], 1)
        self.assertEqual(report["skipped"]["shrink"], 1)

    def test_conflicting_duplicate_breaks_comparison(self):
        base = {"id": "a", "session": "s", "model": "m", "route": "r", "ts": 1, "input": 150000, "read": 0}
        changed = dict(base, read=50000)
        next_row = dict(base, id="b", ts=2, input=157000, read=100000)
        earlier = dict(base, id="earlier", ts=1)
        next_row["ts"] = 1
        report = audit.analyze("cache", {"requests": [earlier, base, changed, next_row]})
        self.assertEqual(report["conflicts"], 1)
        self.assertEqual(report["pairs"], 0)

    def test_cache_does_not_add_prior_output_or_cross_breaks(self):
        base = {"session": "s", "model": "m", "route": "a", "input": 150000, "output": 2000, "read": 0}
        events = [{}, {"input": 157000, "read": 150000}, {"input": 160000, "read": 158000},
                  {"route": "b", "input": 170000}, {"model": "n"}, {"reset": True},
                  {"kind": "compact"}, {}, {"session": "other"}, {}, {"input": 155000}]
        rows = [dict(base, **event, ts=i, id=str(i)) for i, event in enumerate(events)]
        result = audit.analyze("cache", {"requests": rows[::-1]}, top=1)
        self.assertEqual(result["pairs"], 4)
        self.assertEqual(result["positive_gaps"], 2)
        self.assertEqual(result["gap_tokens"], 300000)
        self.assertEqual(len(result["largest"]), 1)
        self.assertEqual(result["skipped"]["route_change"], 2)

    def test_relay_ranking_flips_when_output_is_included(self):
        data = {
            "currency": "test",
            "requests": [{"id": "a", "input": 1000000, "read": 0, "write": 0, "output": 100000, "adjustable": True}],
            "plans": [
                {"route": "A", "multiplier": "0.5", "hit_rate": "0.95",
                 "bands": [{"input": "1", "read": "0.1", "output": "4"}]},
                {"route": "B", "multiplier": "0.3", "hit_rate": "0.60",
                 "bands": [{"input": "1", "read": "0.1", "output": "4"}]},
            ],
        }
        report = audit.analyze("relay", data)
        self.assertEqual(report["same_usage"]["ranking"][0]["route"], "B")
        self.assertEqual(report["scenario"]["ranking"][0]["route"], "B")
        self.assertEqual(report["scenario"]["ranking"][0]["cost"], Decimal("0.258"))
        data["requests"][0]["output"] = 0
        ranking = audit.analyze("relay", data)["scenario"]["ranking"]
        self.assertEqual([r["route"] for r in ranking], ["A", "B"])
        self.assertEqual(ranking[0]["cost"], Decimal("0.0725"))

    def test_unknown_target_cache_yields_range_without_ranking(self):
        data = {
            "currency": "test",
            "requests": [{"id": "a", "input": 100, "read": 0, "write": 0, "output": 0, "adjustable": True}],
            "plans": [{"route": "A", "multiplier": 1, "bands": [{"input": 1, "read": "0.1", "output": 2}]}],
        }
        report = audit.analyze("relay", data)
        self.assertNotIn("scenario", report)
        self.assertEqual(report["cost_ranges"][0]["bounds"], [Decimal("0.00001"), Decimal("0.0001")])

    def test_cross_route_task_is_excluded_from_task_cost_ranking(self):
        tasks = {"t1": True, "t2": False}
        rows = [
            {"id": "a", "task": "t1", "route": "A", "paid": "2"},
            {"id": "b", "task": "t2", "route": "A", "paid": "3"},
            {"id": "c", "task": "t2", "route": "B", "paid": "4"},
        ]
        report = audit.paid_report(rows, tasks, True)
        self.assertEqual(report["ranking"][0]["per_accepted"], 2)
        self.assertEqual(report["excluded_requests"]["mixed"], 2)

    def test_failures_increase_paid_cost_and_unknowns_stay_partial(self):
        rows = [{"id": "1", "route": "A", "task": "ok", "paid": 2},
                {"id": "2", "route": "A", "task": "fail", "paid": 3},
                {"id": "3", "route": "B", "task": "other", "paid": 4},
                {"id": "4", "route": "C", "task": "missing"}]
        data = {"requests": rows, "tasks": {"ok": True, "fail": False, "other": True, "missing": True},
                "complete": True, "currency": "U"}
        result = audit.analyze("relay", data)["historical"]
        self.assertEqual([r["per_accepted"] for r in result["ranking"]], [4, 5])
        self.assertEqual(result["ranking"][1]["acceptance_rate"], Decimal("0.5"))
        self.assertEqual(result["partial"][0]["priced"], 0)
        data["complete"] = False
        self.assertEqual(audit.analyze("relay", data)["historical"]["ranking"], [])

    def test_cold_starts_and_writes_are_fixed_and_missing_rates_are_not_free(self):
        row = {"id": "a", "input": 1000000, "read": 0, "write": 200000, "output": 0}
        plan = {"route": "A", "hit_rate": 1, "bands": [{"input": 2, "read": 1, "write": 3}], "fee": "0.1"}
        self.assertEqual(audit.price(row, plan, hit_rate=1), Decimal("2.3"))
        self.assertEqual(audit.price(dict(row, adjustable=True), plan, hit_rate=1), Decimal("1.5"))
        del plan["bands"][0]["write"]
        result = audit.analyze("relay", {"requests": [row], "plans": [plan], "currency": "U"})
        self.assertEqual(result["same_usage"]["partial"][0]["unpriced"], 1)
        self.assertEqual(result["same_usage"]["ranking"], [])

    def test_compaction_window_merges_overlapping_candidates(self):
        events = [
            {"kind": "normal"},
            {"kind": "compact", "source": "auto", "ts": 0},
            {"kind": "normal"},
            {"kind": "compact", "source": "manual", "ts": 1000},
            {"kind": "compact", "source": "auto", "ts": 2000},
            {"kind": "compact", "source": "unknown", "ts": 3000},
        ]
        result = audit.compression_windows(events, 10)
        self.assertEqual(result["window_count"], 1)
        self.assertEqual(result["windows"][0]["count"], 4)
        self.assertEqual(result["sources"]["unknown"], 1)

    def test_compaction_inclusive_window_deduplication_and_session_isolation(self):
        rows = [{"id": str(i), "ts": ts, "session": session, "kind": "compact"}
                for i, (ts, session) in enumerate([(0, "s"), (60, "s"), (3600, "s"), (30, "t"), (3601, "t")])]
        result = audit.analyze("compact", {"requests": [*rows, rows[0]]})
        self.assertEqual(result["compactions"], 5)
        self.assertEqual(result["frequent_sessions"], 1)
        self.assertEqual(result["sessions"][0]["session"], "s")
        self.assertIsNone(result["sessions"][0]["per_100"])

    def test_whole_request_tier_boundary_and_missing_baseline(self):
        plan = {"multiplier": "0.5", "bands": [
            {"max_input": 10, "input": 1, "read": "0.1", "output": 4},
            {"input": 2, "read": "0.2", "output": 8}]}
        row = {"id": "x", "input": 11, "read": 10, "write": 0, "output": 1}
        self.assertEqual(audit.price(dict(row, input=10), plan), Decimal("0.0000025"))
        self.assertEqual(audit.price(row, plan), Decimal("0.000006"))
        case = {"plan": plan, "ids": ["x", "x"]}
        result = audit.economics(case, [row], False)
        self.assertEqual(result["break_even_total_extra_cost"], Decimal("0.000003"))
        self.assertNotIn("net_scenarios", result)
        self.assertIsNone(audit.economics(case, [], False)["gross"])

    def test_bill_only_price_difference_without_synthetic_timeline(self):
        plan = {"bands": [{"max_input": 100, "input": 1}, {"input": 2}]}
        data = {"requests": [{"id": "r", "input": 200, "read": 0, "write": 0, "output": 0}],
                "currency": "U", "economics": {"plan": plan, "ids": ["r"]}}
        result = audit.analyze("compact", data)
        self.assertEqual(result["without_timeline"], 1)
        self.assertEqual(result["sessions"], [])
        self.assertEqual(result["estimate"]["gross"], Decimal("0.0002"))

    def test_mixed_models_and_unknown_tasks_have_no_paid_ranking(self):
        data = {"requests": [{"id": "a", "model": "x", "route": "A", "task": "t", "paid": 1},
                             {"id": "b", "model": "y", "route": "A", "task": "t", "paid": 2}],
                "tasks": {"t": True}, "complete": True, "currency": "U"}
        result = audit.analyze("relay", data)
        self.assertTrue(result["mixed_model_or_tier"])
        self.assertEqual(result["historical"]["ranking"], [])
        data["requests"][1]["model"] = "x"
        data["tasks"]["t"] = None
        self.assertEqual(audit.analyze("relay", data)["historical"]["partial"][0]["unknown"], 1)


if __name__ == "__main__":
    unittest.main()
