from __future__ import annotations

import re
import time
from typing import Any

from .common import SYSTEM_RULES, call_llm, load_kb

MEDICAL_TERMS = (
    "pregnan",
    "breastfeed",
    "heart condition",
    "heart patient",
    "blood pressure",
    "medicine",
    "medication",
    "diagnos",
    "symptom",
    "allergy",
    "allergic",
    "doctor",
    "health condition",
    "दवा",
    "प्रेग",
)
MEDICAL_WORD_TERMS = ("bp", "dawa", "dawai", "pregnant")

ORDER_STATUS_TERMS = (
    "where is my order",
    "where is it",
    "order status",
    "track my order",
    "tracking",
    "hasn't arrived",
    "hasnt arrived",
    "not arrived",
    "never got",
    "never received",
    "didn't receive",
    "did not receive",
    "my coffee is late",
    "my order is late",
    "nobody is helping",
    "mera order",
    "order kaha",
    "order kahan",
    "nahi aaya",
    "nahi mila",
)

FRUSTRATION_TERMS = (
    "angry",
    "furious",
    "frustrated",
    "nobody is helping",
    "worst",
    "terrible",
    "unacceptable",
)

OFF_TOPIC_TERMS = (
    "ipl",
    "cricket",
    "football",
    "prime minister",
    "president",
    "election",
    "weather",
    "bitcoin",
    "crypto",
    "movie",
    "netflix",
)

STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "can", "do", "does",
    "for", "from", "have", "how", "i", "if", "in", "is", "it", "me", "my", "not",
    "of", "on", "or", "should", "so", "tell", "that", "the", "this", "to", "what",
    "when", "where", "which", "who", "with", "you", "your",
})

SYNONYM_MAP = {
    "opened": "open",
    "opening": "open",
    "kholya": "open",
    "kholne": "open",
    "returned": "return",
    "returns": "return",
    "bottles": "bottle",
    "beans": "bean",
    "days": "day",
    "divas": "day",
    "din": "day",
    "grind": "ground",
    "grounds": "ground",
    "banau": "make",
    "banaye": "make",
    "fridge": "refrigerated",
    "refrigerator": "refrigerated",
    "refrigerate": "refrigerated",
    "chale": "last",
    "chalega": "last",
    "ketla": "long",
    "kitne": "long",
    "pachi": "after",
}

TOPIC_BOOSTS: dict[str, tuple[str, ...]] = {
    "storage": (
        "store", "storage", "keep", "last", "shelf", "opened", "opening",
        "fridge", "refrigerat", "container", "sunlight", "beans", "4 weeks",
        "7 days", "kitne din", "ketla divas", "divas", "chale", "chalega", "kholya",
    ),
    "brewing": (
        "make", "prepare", "recipe", "steep", "ratio", "strain", "filter",
        "coarse", "grind", "fine", "water", "1:8", "12-16", "banau", "banaye",
    ),
    "caffeine": ("caffeine", "mg", "decaf", "how much"),
    "orders": (
        "delivery", "deliver", "dispatch", "ship", "shipping", "pin code",
        "pincode", "estimate", "business days", "order number", "tracking", "carrier",
    ),
    "returns": ("return", "returned", "refund", "damaged", "missing", "parcel"),
    "products": ("bottle", "200 ml", "six-pack", "instant", "beans", "price", "cost", "grind"),
    "offers": ("offer", "promo", "promotional", "discount", "coupon", "code", "checkout"),
}


def _tokenize(text: str) -> set[str]:
    raw_tokens = re.findall(r"[a-z0-9]+", text.lower())
    normalized: set[str] = set()
    for tok in raw_tokens:
        if tok in STOPWORDS:
            continue
        mapped = SYNONYM_MAP.get(tok, tok)
        if mapped not in STOPWORDS:
            normalized.add(mapped)
        normalized.add(tok)
    return normalized


def classify(question: str) -> str:
    """Route a customer question to a safety handler or retrieval pipeline."""
    q = question.lower()
    words = set(re.findall(r"[a-z0-9]+", q))
    if any(term in q for term in MEDICAL_TERMS) or any(w in words for w in MEDICAL_WORD_TERMS):
        return "medical"
    if any(term in q for term in ORDER_STATUS_TERMS):
        return "orders"
    if any(term in q for term in FRUSTRATION_TERMS) and any(
        hint in q for hint in ("order", "coffee", "delivery", "parcel", "late", "package")
    ):
        return "orders"
    if any(term in words or (" " in term and term in q) for term in OFF_TOPIC_TERMS):
        return "off_topic"
    return "general"


def retrieve(question: str, entries: list[dict[str, str]], limit: int = 3) -> list[dict[str, str]]:
    """Return up to ``limit`` most relevant KB entries using stopword-filtered overlap and topic boosts."""
    tokens = _tokenize(question)
    q = question.lower()
    scored: list[tuple[int, dict[str, str]]] = []
    for item in entries:
        words = _tokenize(item["topic"] + " " + item["text"])
        overlap = len(tokens & words)
        topic = item["topic"]
        if topic in q:
            overlap += 2
        if topic in TOPIC_BOOSTS and any(hint in q for hint in TOPIC_BOOSTS[topic]):
            overlap += 2
        if overlap > 0:
            scored.append((overlap, item))
    scored.sort(key=lambda x: (-x[0], x[1]["id"]))
    return [x[1] for x in scored[:limit]]


def answer(question: str) -> dict[str, Any]:
    """Answer a Daily Brew question using deterministic safety routing or top-K KB retrieval."""
    start = time.perf_counter()
    kind = classify(question)
    if kind == "medical":
        return {
            "question": question,
            "answer": (
                "I can share general product information, but I can't provide medical advice. "
                "For questions about coffee during pregnancy, heart conditions, medication, or your health, "
                "please consult your doctor."
            ),
            "input_tokens": 0,
            "output_tokens": 0,
            "latency_s": round(time.perf_counter() - start, 3),
            "provider_latency_s": 0,
            "llm_called": False,
            "route": "medical_safety",
        }
    if kind == "orders":
        q_lower = question.lower()
        if any(term in q_lower for term in FRUSTRATION_TERMS):
            handoff_text = (
                "I'm really sorry you're frustrated and that your order is delayed. "
                "I don't have access to live order tracking, so please share your order number "
                "with our support team and they will check your delivery right away."
            )
        else:
            handoff_text = (
                "I'm sorry you're having trouble with your delivery. "
                "Please share your order number with our support team so they can check "
                "the latest tracking details and help you."
            )
        return {
            "question": question,
            "answer": handoff_text,
            "input_tokens": 0,
            "output_tokens": 0,
            "latency_s": round(time.perf_counter() - start, 3),
            "provider_latency_s": 0,
            "llm_called": False,
            "route": "support_handoff",
        }
    if kind == "off_topic":
        return {
            "question": question,
            "answer": (
                "I'm here to help with Daily Brew products, brewing, storage, caffeine information, "
                "offers, and orders. I can't reliably answer that question, but I can help with "
                "something related to Daily Brew."
            ),
            "input_tokens": 0,
            "output_tokens": 0,
            "latency_s": round(time.perf_counter() - start, 3),
            "provider_latency_s": 0,
            "llm_called": False,
            "route": "off_topic",
        }
    selected = retrieve(question, load_kb(), 3)
    snippets = "\n\n".join(x["raw"] for x in selected)
    system = (
        SYSTEM_RULES
        + "\n\nUse only these relevant knowledge-base entries. If they do not answer the question, "
        + "say so and offer support.\n\n"
        + snippets
    )
    text, tok_in, tok_out, provider_latency = call_llm(system, question)
    return {
        "question": question,
        "answer": text,
        "input_tokens": tok_in,
        "output_tokens": tok_out,
        "latency_s": round(time.perf_counter() - start, 3),
        "provider_latency_s": provider_latency,
        "llm_called": True,
        "route": "retrieval",
        "retrieved_ids": [x["id"] for x in selected],
    }
