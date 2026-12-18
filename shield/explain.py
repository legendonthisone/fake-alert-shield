"""Short plain-English explanation of a Shield verdict, written by Amazon Nova Lite.

Nova Lite never decides anything. It gets the decided verdict and the reasons
(no hashes, no names, no shop identities) and rewrites them in two or three
short sentences for a shop owner. Its text is checked; if it fails the check,
or the money cap is reached, a fixed template is used instead.

Money cap (Ayobami, 10 Dec 2026): Shield's total Bedrock spend is USD 5. The
spend is kept in day0_output/bedrock_spend.json (local, gitignored) and the
code stops calling Bedrock at USD 4.50.
Price: amazon.nova-lite-v1:0, USD 0.06 per 1M input tokens, USD 0.24 per 1M output.
"""

import json
import re
from pathlib import Path

from shield.verdict import ADVICE, Decision

MODEL_ID = "amazon.nova-lite-v1:0"
REGION = "us-east-1"
PRICE_IN, PRICE_OUT = 0.06 / 1_000_000, 0.24 / 1_000_000
STOP_AT_USD = 4.50
SPEND_FILE = Path("day0_output") / "bedrock_spend.json"
BANNED = re.compile(r"\b(confirmed|genuine|safe to release|release the goods|guarantee|definitely)\b", re.I)
SYSTEM = ("You explain payment checks to small shop owners in Lagos. Use plain, calm English, at most "
          "3 short sentences, under 60 words. Only restate the verdict and the reasons you are given. "
          "Do not add facts, numbers, names or advice. Never say the payment is confirmed, genuine or safe.")


class Budget:
    def __init__(self, path: Path = SPEND_FILE, stop_at: float = STOP_AT_USD):
        self.path, self.stop_at = Path(path), stop_at
        self.spent = 0.0
        if self.path.exists():
            self.spent = float(json.loads(self.path.read_text(encoding="utf-8")).get("usd", 0.0))

    def allows(self) -> bool:
        return self.spent < self.stop_at

    def add(self, input_tokens: int, output_tokens: int) -> float:
        cost = input_tokens * PRICE_IN + output_tokens * PRICE_OUT
        self.spent += cost
        self.path.parent.mkdir(exist_ok=True)
        self.path.write_text(json.dumps({"usd": round(self.spent, 9), "model": MODEL_ID}), encoding="utf-8")
        return cost


def template(decision: Decision) -> str:
    head = {"SUSPICIOUS": "Be careful with this payment.", "NOT_FOUND": "This payment could not be found.",
            "UNVERIFIED": "This payment could not be checked automatically."}.get(decision.code, "")
    shield = [r.removeprefix("Shield: ") for r in decision.reasons if r.startswith("Shield: ")]
    body = (" " + shield[0][0].upper() + shield[0][1:] + ".") if shield else ""
    return (head + body).strip()


def acceptable(text: str) -> bool:
    return bool(text) and len(text) <= 420 and not BANNED.search(text) and "hmac:" not in text \
        and "phash:" not in text and "\u2014" not in text


class Explainer:
    """Calls Nova Lite through Bedrock (boto3). Pass client=... in tests."""

    def __init__(self, client=None, budget: Budget | None = None):
        self.client, self.budget = client, budget or Budget()
        self.calls = self.fallbacks = 0

    def _client(self):
        if self.client is None:
            import boto3  # needs a fresh `aws login` on the laptop
            self.client = boto3.client("bedrock-runtime", region_name=REGION)
        return self.client

    def explain(self, decision: Decision) -> dict:
        fallback = template(decision)
        if not self.budget.allows():
            self.fallbacks += 1
            return {"text": f"{fallback} {ADVICE}", "source": "template (spend cap reached)", "usd": 0.0}
        prompt = (f"Verdict: {decision.code} (the checker said {decision.checker_code}).\n"
                  "Reasons:\n- " + "\n- ".join(decision.reasons or ["none given"]))
        response = self._client().converse(
            modelId=MODEL_ID, system=[{"text": SYSTEM}],
            messages=[{"role": "user", "content": [{"text": prompt}]}],
            inferenceConfig={"maxTokens": 120, "temperature": 0.2})
        self.calls += 1
        usage = response.get("usage", {})
        cost = self.budget.add(usage.get("inputTokens", 0), usage.get("outputTokens", 0))
        text = " ".join(part.get("text", "") for part in response["output"]["message"]["content"]).strip()
        if not acceptable(text):
            self.fallbacks += 1
            return {"text": f"{fallback} {ADVICE}", "source": "template (model text failed the check)", "usd": cost}
        return {"text": f"{text} {ADVICE}", "source": MODEL_ID, "usd": cost}
