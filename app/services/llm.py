import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass

import google.generativeai as genai
from tenacity import before_sleep_log, retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.core.config import settings

logger = logging.getLogger(__name__)

ALLOWED_CATEGORIES = {
    "Food",
    "Shopping",
    "Travel",
    "Transport",
    "Utilities",
    "Cash Withdrawal",
    "Entertainment",
    "Other",
}


@dataclass(frozen=True)
class ClassificationInput:
    txn_id: str
    merchant: str
    amount: str
    currency: str
    notes: str | None


@dataclass(frozen=True)
class ClassificationResult:
    txn_id: str
    category: str | None
    raw_response: str | None
    failed: bool = False


class GeminiClient:
    def __init__(self) -> None:
        self.enabled = bool(settings.gemini_api_key)
        if self.enabled:
            genai.configure(api_key=settings.gemini_api_key)
            self.model = genai.GenerativeModel(settings.gemini_model)
        else:
            self.model = None

    def classify_batches(self, transactions: list[ClassificationInput]) -> dict[str, ClassificationResult]:
        results: dict[str, ClassificationResult] = {}
        if not transactions:
            return results

        for index in range(0, len(transactions), settings.llm_batch_size):
            batch = transactions[index : index + settings.llm_batch_size]
            try:
                batch_results = self._classify_batch(batch)
                results.update(batch_results)
            except Exception as exc:
                logger.exception("LLM classification failed after retries for batch starting at %s", index)
                for item in batch:
                    results[item.txn_id] = ClassificationResult(
                        txn_id=item.txn_id,
                        category=None,
                        raw_response=str(exc),
                        failed=True,
                    )
        return results

    def _classify_batch(self, batch: list[ClassificationInput]) -> dict[str, ClassificationResult]:
        if not self.enabled or self.model is None:
            return {
                item.txn_id: ClassificationResult(
                    txn_id=item.txn_id,
                    category=self._heuristic_category(item),
                    raw_response="Gemini API key not configured; used deterministic fallback.",
                    failed=True,
                )
                for item in batch
            }
        return self._call_gemini(batch)

    @retry(
        retry=retry_if_exception_type(Exception),
        stop=stop_after_attempt(settings.llm_max_retries),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        before_sleep=before_sleep_log(logger, logging.WARNING),
        reraise=True,
    )
    def _call_gemini(self, batch: list[ClassificationInput]) -> dict[str, ClassificationResult]:
        prompt = self._build_prompt(batch)
        response = self.model.generate_content(prompt)  # type: ignore[union-attr]
        raw_text = getattr(response, "text", "") or ""
        payload = self._extract_json(raw_text)

        results: dict[str, ClassificationResult] = {}
        for item in payload:
            txn_id = str(item.get("txn_id", ""))
            category = str(item.get("category", "Other")).strip()
            if txn_id and category in ALLOWED_CATEGORIES:
                results[txn_id] = ClassificationResult(txn_id=txn_id, category=category, raw_response=raw_text)

        for item in batch:
            results.setdefault(
                item.txn_id,
                ClassificationResult(txn_id=item.txn_id, category="Other", raw_response=raw_text),
            )
        return results

    @staticmethod
    def _build_prompt(batch: Iterable[ClassificationInput]) -> str:
        rows = [
            {
                "txn_id": item.txn_id,
                "merchant": item.merchant,
                "amount": item.amount,
                "currency": item.currency,
                "notes": item.notes or "",
            }
            for item in batch
        ]
        return (
            "Classify each bank transaction into exactly one category from: "
            "Food, Shopping, Travel, Transport, Utilities, Cash Withdrawal, Entertainment, Other. "
            "Return only a JSON array of objects with txn_id and category.\n"
            f"Transactions: {json.dumps(rows)}"
        )

    @staticmethod
    def _extract_json(raw_text: str) -> list[dict]:
        cleaned = raw_text.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`")
            cleaned = cleaned.removeprefix("json").strip()
        parsed = json.loads(cleaned)
        if not isinstance(parsed, list):
            raise ValueError("Gemini response must be a JSON array")
        return parsed

    @staticmethod
    def _heuristic_category(item: ClassificationInput) -> str:
        text = f"{item.merchant} {item.notes or ''}".lower()
        if any(word in text for word in ("swiggy", "zomato", "restaurant", "cafe", "food")):
            return "Food"
        if any(word in text for word in ("ola", "uber", "metro", "fuel", "taxi")):
            return "Transport"
        if any(word in text for word in ("irctc", "flight", "hotel", "travel")):
            return "Travel"
        if any(word in text for word in ("electricity", "water", "gas", "mobile", "broadband")):
            return "Utilities"
        if any(word in text for word in ("atm", "cash")):
            return "Cash Withdrawal"
        if any(word in text for word in ("netflix", "movie", "bookmyshow", "spotify")):
            return "Entertainment"
        if any(word in text for word in ("amazon", "flipkart", "mall", "store")):
            return "Shopping"
        return "Other"
