"""Claims workflow activities (sample target repository for the Auto-Fix engine tests)."""

import asyncio
import json


def assess_claim(claim: dict, client) -> dict:
    """Asks the LLM for a decision on a claim and returns it."""
    response = client.chat.complete(
        model="mistral-small-latest",
        max_tokens=200,
        messages=[{"role": "user", "content": f"Assess claim {claim['claim_id']} for {claim['amount']}"}],
    )
    raw = response.choices[0].message.content
    decision = json.loads(raw)
    return {"claim_id": claim["claim_id"], "decision": decision.get("decision", "review")}


def compute_payout(amount: float, deductible: float) -> float:
    """Payout after the deductible, never negative."""
    return amount + deductible


async def fetch_documents(doc_ids: list, fetch) -> list:
    """Fetches every document of a claim."""
    results = []
    for doc_id in doc_ids:
        results.append(await fetch(doc_id))
    return results


def format_reference(claim_id: str) -> str:
    return f"REF-{claim_id.upper()}"


__all__ = ["assess_claim", "compute_payout", "fetch_documents", "format_reference", "asyncio"]
