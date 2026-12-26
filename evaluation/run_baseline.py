import argparse
import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from baseline_agent import BaselineAgent
from llm_client import LLMClient, LLMConfig


SCENARIOS_PATH = Path(__file__).with_name("scenarios.dev.jsonl")
RESULTS_DIR = Path(__file__).with_name("results")


def load_scenarios(path):
    path = Path(path)
    scenarios = []
    with path.open(encoding="utf-8") as file:
        for line_number, line in enumerate(file, start=1):
            if not line.strip():
                continue
            try:
                scenario = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    "Invalid scenario JSON at line %s." % line_number
                ) from exc
            required = {
                "id",
                "alert",
                "expected_root_cause",
                "expected_category",
                "evidence_substrings",
            }
            if not isinstance(scenario, dict) or set(scenario) != required:
                raise ValueError("Scenario at line %s has an invalid shape." % line_number)
            scenarios.append(scenario)
    if not scenarios:
        raise ValueError("The evaluation dataset is empty.")
    return scenarios


def evaluate(agent, scenarios):
    records = []
    for scenario in scenarios:
        result, usage = agent.investigate(scenario["id"], scenario["alert"])
        cited_text = "\n".join(item["excerpt"] for item in result["evidence"])
        expected_evidence = scenario["evidence_substrings"]
        records.append(
            {
                "scenario_id": scenario["id"],
                "expected_root_cause": scenario["expected_root_cause"],
                "predicted_root_cause": result["root_cause"],
                "expected_category": scenario["expected_category"],
                "predicted_category": result["category"],
                "root_cause_correct": (
                    result["root_cause"] == scenario["expected_root_cause"]
                ),
                "category_correct": (
                    result["category"] == scenario["expected_category"]
                ),
                "evidence_correct": all(
                    substring in cited_text for substring in expected_evidence
                ),
                "result": result,
                "usage": usage,
            }
        )
    count = len(records)
    summary = {
        "scenario_count": count,
        "root_cause_accuracy": sum(
            record["root_cause_correct"] for record in records
        )
        / count,
        "category_accuracy": sum(
            record["category_correct"] for record in records
        )
        / count,
        "evidence_correctness": sum(
            record["evidence_correct"] for record in records
        )
        / count,
        "input_tokens": sum(record["usage"]["input_tokens"] for record in records),
        "output_tokens": sum(record["usage"]["output_tokens"] for record in records),
        "cost_usd": sum(record["usage"]["cost_usd"] for record in records),
        "mean_latency_ms": sum(
            record["usage"]["latency_ms"] for record in records
        )
        / count,
    }
    return summary, records


def main():
    parser = argparse.ArgumentParser(description="Run the zero-shot baseline evaluation.")
    parser.add_argument("--scenarios", type=Path, default=SCENARIOS_PATH)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    scenarios = load_scenarios(args.scenarios)
    config = LLMConfig.from_env()
    print(
        "Provider: %s | model: %s | cases: %d"
        % (config.provider, config.model, len(scenarios))
    )
    print(
        "Price inputs: $%.6f / 1M input tokens; $%.6f / 1M output tokens"
        % (config.input_price_per_1m, config.output_price_per_1m)
    )
    print("Beginning the configured baseline run.")
    agent = BaselineAgent(LLMClient(config))
    started = time.perf_counter()
    summary, records = evaluate(agent, scenarios)
    summary["elapsed_ms"] = (time.perf_counter() - started) * 1000
    output = args.output or (
        RESULTS_DIR
        / ("baseline_" + time.strftime("%Y%m%d_%H%M%S") + ".json")
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps({"summary": summary, "records": records}, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(summary, indent=2))
    print("Results saved to %s" % output)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as exc:
        print("Evaluation failed: %s" % exc, file=sys.stderr)
        raise SystemExit(1)
