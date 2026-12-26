import json
from pathlib import Path


PROMPT_PATH = Path(__file__).parent / "prompts" / "baseline_zero_shot_v1.txt"
CATEGORIES = {
    "configuration",
    "memory",
    "database",
    "authentication",
    "deployment",
    "dependency",
    "insufficient_evidence",
}
ROOT_CAUSES = {
    "upstream endpoint configuration",
    "process memory growth",
    "slow database query",
    "expired payment credential",
    "orders release regression",
    "settlement dependency unavailable",
    "insufficient_evidence",
}
OUTPUT_KEYS = {
    "root_cause",
    "category",
    "evidence",
    "confidence",
    "suggested_fix",
    "ruled_out",
}


class BaselineAgent:
    def __init__(self, llm_client, prompt_path=PROMPT_PATH):
        self.llm_client = llm_client
        self.system_prompt = Path(prompt_path).read_text(encoding="utf-8")

    def investigate(self, alert_id, alert_text):
        if not isinstance(alert_id, str) or not alert_id:
            raise ValueError("alert_id must be a non-empty string.")
        if not isinstance(alert_text, str) or not alert_text:
            raise ValueError("alert_text must be a non-empty string.")
        user_prompt = json.dumps(
            {
                "source_ref": "alert:" + alert_id,
                "alert": alert_text,
            },
            ensure_ascii=False,
        )
        response = self.llm_client.chat(self.system_prompt, user_prompt)
        try:
            result = json.loads(response["content"])
        except json.JSONDecodeError as exc:
            raise ValueError("Baseline response was not valid JSON.") from exc
        self._validate(result, alert_id, alert_text)
        return result, {
            "input_tokens": response["input_tokens"],
            "output_tokens": response["output_tokens"],
            "cost_usd": response["cost_usd"],
            "latency_ms": response["latency_ms"],
        }

    @staticmethod
    def _validate(result, alert_id, alert_text):
        if not isinstance(result, dict) or set(result) != OUTPUT_KEYS:
            raise ValueError("Baseline response has an invalid JSON shape.")
        if (
            not isinstance(result["root_cause"], str)
            or result["root_cause"] not in ROOT_CAUSES
        ):
            raise ValueError("root_cause is not in the supported cause set.")
        if (
            not isinstance(result["category"], str)
            or result["category"] not in CATEGORIES
        ):
            raise ValueError("category is not in the supported category set.")
        confidence = result["confidence"]
        if (
            isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not 0 <= confidence <= 1
        ):
            raise ValueError("confidence must be a number from 0 to 1.")
        if not isinstance(result["suggested_fix"], str):
            raise ValueError("suggested_fix must be a string.")
        if not isinstance(result["ruled_out"], list) or not all(
            isinstance(item, str) for item in result["ruled_out"]
        ):
            raise ValueError("ruled_out must be an array of strings.")
        if not isinstance(result["evidence"], list):
            raise ValueError("evidence must be an array.")
        for item in result["evidence"]:
            if not isinstance(item, dict) or set(item) != {
                "claim",
                "source_ref",
                "excerpt",
            }:
                raise ValueError("Each evidence item must have claim, source_ref, excerpt.")
            if not isinstance(item["source_ref"], str) or item["source_ref"] != (
                "alert:" + alert_id
            ):
                raise ValueError("Baseline cited a source it was not given.")
            if (
                not isinstance(item["excerpt"], str)
                or item["excerpt"] not in alert_text
            ):
                raise ValueError("Evidence excerpt must occur verbatim in the alert.")
            if not isinstance(item["claim"], str) or not item["claim"]:
                raise ValueError("Evidence claim must be a non-empty string.")
