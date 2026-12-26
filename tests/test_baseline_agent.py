import json
import unittest

from baseline_agent import BaselineAgent
from evaluation.run_baseline import evaluate, load_scenarios


class FakeLLM:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def chat(self, system_prompt, user_prompt):
        self.calls.append((system_prompt, user_prompt))
        return {
            "content": json.dumps(self.result),
            "input_tokens": 10,
            "output_tokens": 5,
            "cost_usd": 0.001,
            "latency_ms": 4.0,
        }


def valid_result(alert_id, excerpt):
    return {
        "root_cause": "upstream endpoint configuration",
        "category": "configuration",
        "evidence": [
            {
                "claim": "Requests to the orders endpoint are failing.",
                "source_ref": "alert:" + alert_id,
                "excerpt": excerpt,
            }
        ],
        "confidence": 0.72,
        "suggested_fix": "Review the configured upstream target before approving a change.",
        "ruled_out": [],
    }


class BaselineAgentTests(unittest.TestCase):
    def test_baseline_makes_one_call_and_rejects_uncited_sources(self):
        alert = "Gateway 502 responses increased. Requests to orders are failing."
        llm = FakeLLM(valid_result("case-test", "Requests to orders are failing."))
        agent = BaselineAgent(llm)
        result, usage = agent.investigate("case-test", alert)
        self.assertEqual(len(llm.calls), 1)
        self.assertEqual(result["category"], "configuration")
        self.assertEqual(usage["input_tokens"], 10)

        invalid = valid_result("case-test", "not present in the alert")
        with self.assertRaises(ValueError):
            BaselineAgent(FakeLLM(invalid)).investigate("case-test", alert)

    def test_eval_scores_are_computed_from_predictions(self):
        scenarios = [
            {
                "id": "case-test",
                "alert": "Observed request failures.",
                "expected_root_cause": "upstream endpoint configuration",
                "expected_category": "configuration",
                "evidence_substrings": ["Observed request failures."],
            }
        ]
        result = valid_result("case-test", "Observed request failures.")
        summary, records = evaluate(BaselineAgent(FakeLLM(result)), scenarios)
        self.assertEqual(summary["root_cause_accuracy"], 1.0)
        self.assertEqual(summary["evidence_correctness"], 1.0)
        self.assertEqual(records[0]["usage"]["cost_usd"], 0.001)

    def test_scenario_labels_are_loaded_only_by_evaluator(self):
        scenarios = load_scenarios("evaluation/scenarios.dev.jsonl")
        self.assertEqual(len(scenarios), 8)
        self.assertIn("expected_root_cause", scenarios[0])


if __name__ == "__main__":
    unittest.main()
