import json
import math
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass


@dataclass(frozen=True)
class LLMConfig:
    provider: str
    base_url: str
    model: str
    api_key: str
    input_price_per_1m: float
    output_price_per_1m: float
    timeout_seconds: float = 45.0
    max_output_tokens: int = 700

    @classmethod
    def from_env(cls):
        required = ("LLM_PROVIDER", "LLM_BASE_URL", "LLM_MODEL")
        missing = [name for name in required if not os.environ.get(name)]
        if missing:
            raise ValueError(
                "Missing required LLM settings: " + ", ".join(missing)
            )
        try:
            input_price = float(os.environ["LLM_INPUT_PRICE_PER_1M_USD"])
            output_price = float(os.environ["LLM_OUTPUT_PRICE_PER_1M_USD"])
        except (KeyError, ValueError) as exc:
            raise ValueError(
                "Set valid LLM_INPUT_PRICE_PER_1M_USD and "
                "LLM_OUTPUT_PRICE_PER_1M_USD values."
            ) from exc
        if (
            not math.isfinite(input_price)
            or not math.isfinite(output_price)
            or input_price < 0
            or output_price < 0
        ):
            raise ValueError("LLM prices must be finite and nonnegative.")
        timeout = float(os.environ.get("LLM_TIMEOUT_SECONDS", "45"))
        max_output_tokens = int(os.environ.get("LLM_MAX_OUTPUT_TOKENS", "700"))
        if not math.isfinite(timeout) or timeout <= 0 or max_output_tokens <= 0:
            raise ValueError("LLM timeout and output token limit must be positive.")
        return cls(
            provider=os.environ["LLM_PROVIDER"],
            base_url=os.environ["LLM_BASE_URL"].rstrip("/"),
            model=os.environ["LLM_MODEL"],
            api_key=os.environ.get("LLM_API_KEY", ""),
            input_price_per_1m=input_price,
            output_price_per_1m=output_price,
            timeout_seconds=timeout,
            max_output_tokens=max_output_tokens,
        )


class LLMClient:
    def __init__(self, config):
        self.config = config

    def chat(self, system_prompt, user_prompt):
        url = self.config.base_url + "/chat/completions"
        body = json.dumps(
            {
                "model": self.config.model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0,
                "max_tokens": self.config.max_output_tokens,
            }
        ).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = "Bearer " + self.config.api_key
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        started = time.perf_counter()
        try:
            with urllib.request.urlopen(
                request, timeout=self.config.timeout_seconds
            ) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read(1000).decode("utf-8", errors="replace")
            raise RuntimeError(
                "LLM request failed with HTTP %s: %s" % (exc.code, detail)
            ) from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise RuntimeError("LLM request failed: %s" % exc) from exc
        elapsed_ms = (time.perf_counter() - started) * 1000
        try:
            content = payload["choices"][0]["message"]["content"]
            usage = payload["usage"]
            input_tokens = int(usage["prompt_tokens"])
            output_tokens = int(usage["completion_tokens"])
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ValueError(
                "LLM response is missing message content or token usage."
            ) from exc
        if not isinstance(content, str):
            raise ValueError("LLM response content must be text.")
        cost = (
            input_tokens * self.config.input_price_per_1m
            + output_tokens * self.config.output_price_per_1m
        ) / 1_000_000
        return {
            "content": content,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": cost,
            "latency_ms": elapsed_ms,
        }
