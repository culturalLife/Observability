"""
workflows.py
------------
Catalog of the synthetic workflows the trace seeder can emit.

Each workflow is a fixed chain of agent steps. A step is one agent activity made of
optional tool calls followed by one LLM call. `cases` supply the per-trace inputs
that the text templates are formatted with, and `failures` describe the ways a run
of that workflow can break.

Health pattern per workflow (decided by the run files, not here):
  wf_customer_support_triage   clean
  wf_invoice_reconciliation    clean
  wf_ecommerce_claims          occasional errors
  wf_kyc_onboarding            starts broken, then recovers
  wf_loan_underwriting         starts good, then degrades
  wf_document_extraction       almost all errors
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

SMALL = "mistral-small-latest"
MEDIUM = "mistral-medium-latest"
LARGE = "mistral-large-latest"


@dataclass(frozen=True)
class Tool:
    name: str
    args: Dict[str, str]
    result: Dict[str, str]
    ms: Tuple[int, int] = (80, 400)


@dataclass(frozen=True)
class Step:
    agent: str
    activity: str
    model: str
    system: str
    prompt: str
    output: str
    in_tok: Tuple[int, int]
    out_tok: Tuple[int, int]
    llm_ms: Tuple[int, int]
    tools: Tuple[Tool, ...] = ()
    # Probability that the step runs at all; steps a failure targets must stay at 1.0.
    chance: float = 1.0
    # False when the agent calls the model first and then acts on its answer with the tools.
    tools_first: bool = True
    # False for plain code activities that never call a model (DB lookups, PDF rendering).
    llm: bool = True


@dataclass(frozen=True)
class Failure:
    """
    One way a workflow run can fail. `where` places the error inside the step:
      tool         the named tool call raises (repeated `attempts` times)
      before_chat  the agent raises before calling the model
      chat         the model call itself is rejected
      after_chat   the model answers, then the agent raises on its output
    """
    activity: str
    where: str
    exc_type: str
    message: str
    code_line: str
    tool: Optional[str] = None
    attempts: int = 1
    ms: Tuple[int, int] = (200, 600)
    input_tokens: Optional[int] = None
    # HTTP status the failing call returned, recorded on the failing span.
    http_status: Optional[int] = None
    # after_chat only: the model is called this many times before the agent gives up.
    chat_attempts: int = 1
    # after_chat only: finish reason of the model call ("length" = output cut off at max_tokens).
    finish_reason: Optional[str] = None
    output_tokens: Optional[int] = None
    # Line number for the stack trace; random when None.
    line: Optional[int] = None
    # (key, value): this failure only happens on cases where case[key] == value, and
    # healthy runs of the workflow avoid those cases.
    case_where: Optional[Tuple[str, str]] = None


@dataclass(frozen=True)
class Slowdown:
    """
    A run that succeeds but is far slower than normal. The slow call is the named
    tool of the step, or the step's model call when `tool` is None.
    """
    activity: str
    ms: Tuple[int, int]
    latency_type: str
    tool: Optional[str] = None
    output_tokens: Optional[Tuple[int, int]] = None


@dataclass(frozen=True)
class Workflow:
    name: str
    root_span: str
    id_prefix: str
    goal: str
    source_file: str
    input: str
    steps: Tuple[Step, ...]
    cases: Tuple[Dict[str, str], ...]
    failures: Dict[str, Failure] = field(default_factory=dict)
    slowdowns: Dict[str, Slowdown] = field(default_factory=dict)


# ── 1. Customer support triage (clean) ───────────────────────────────────────

SUPPORT = Workflow(
    name="wf_customer_support_triage",
    root_span="workflow_customer_support_triage",
    id_prefix="support",
    goal="Classify an inbound support ticket, retrieve the relevant help articles and draft a reply.",
    source_file="src/examples/customer_support/activities.py",
    input="ticket_id={ticket}, customer_id={customer}, subject={subject}",
    steps=(
        Step(
            agent="IntakeClassifierAgent",
            activity="classify_ticket_intent",
            model=SMALL,
            system="You classify support tickets into an intent and a priority. Answer with JSON only.",
            prompt="Ticket {ticket} from customer {customer} ({tier} tier): {subject}",
            output='{{"intent": "{intent}", "priority": "{priority}"}}',
            in_tok=(260, 420), out_tok=(18, 40), llm_ms=(350, 800),
            tools=(Tool(
                "lookup_customer_profile",
                args={"customer_id": "{customer}"},
                result={"customer_id": "{customer}", "tier": "{tier}", "open_tickets": "1"},
                ms=(60, 220),
            ),),
        ),
        Step(
            agent="KnowledgeRetrievalAgent",
            activity="retrieve_help_articles",
            model=SMALL,
            system="You pick the help-centre articles that answer the customer's question.",
            prompt="Intent: {intent}. Question: {subject}. Rank the retrieved articles by relevance.",
            output="Most relevant article: {article}. It covers the customer's question directly.",
            in_tok=(900, 1600), out_tok=(60, 120), llm_ms=(500, 1100),
            tools=(Tool(
                "search_knowledge_base",
                args={"query": "{subject}", "top_k": "4"},
                result={"hits": "4", "top_article": "{article}"},
                ms=(120, 480),
            ),),
        ),
        Step(
            agent="ResponseDraftingAgent",
            activity="draft_customer_reply",
            model=MEDIUM,
            system="You write concise, friendly support replies grounded in the supplied article.",
            prompt="Draft a reply for ticket {ticket} about '{subject}' using article {article}.",
            output="Hello, thanks for reaching out about '{subject}'. {resolution} Let us know if you need anything else.",
            in_tok=(1100, 1900), out_tok=(140, 260), llm_ms=(900, 2200),
        ),
        Step(
            agent="QualityReviewAgent",
            activity="review_reply_tone",
            model=SMALL,
            system="You check a drafted reply for tone and policy compliance.",
            prompt="Review the drafted reply for ticket {ticket}.",
            output="Reply approved: tone is appropriate and no policy issues were found.",
            in_tok=(380, 620), out_tok=(20, 45), llm_ms=(300, 700),
            chance=0.3,
        ),
    ),
    cases=(
        {"ticket": "TCK-48211", "customer": "CUS-10482", "tier": "gold", "subject": "Password reset email never arrives",
         "intent": "account_access", "priority": "high", "article": "KB-112 Resetting your password",
         "resolution": "We have re-sent the reset link and whitelisted your address."},
        {"ticket": "TCK-48307", "customer": "CUS-22931", "tier": "standard", "subject": "Charged twice for the same order",
         "intent": "billing_dispute", "priority": "high", "article": "KB-207 Duplicate charges",
         "resolution": "The duplicate charge has been reversed and will show within 3-5 business days."},
        {"ticket": "TCK-48355", "customer": "CUS-31877", "tier": "standard", "subject": "How do I change my delivery address",
         "intent": "order_update", "priority": "medium", "article": "KB-064 Updating delivery details",
         "resolution": "You can change the address from Orders > Edit delivery until the parcel ships."},
        {"ticket": "TCK-48402", "customer": "CUS-40216", "tier": "platinum", "subject": "Mobile app crashes on checkout",
         "intent": "technical_issue", "priority": "high", "article": "KB-311 App troubleshooting",
         "resolution": "Please update to version 6.4.2, which fixes the checkout crash."},
        {"ticket": "TCK-48466", "customer": "CUS-51093", "tier": "standard", "subject": "Where is my invoice for September",
         "intent": "billing_question", "priority": "low", "article": "KB-150 Downloading invoices",
         "resolution": "Your September invoice is attached and is also available under Billing > Invoices."},
        {"ticket": "TCK-48519", "customer": "CUS-60754", "tier": "gold", "subject": "Promo code is not applied at checkout",
         "intent": "promotion_issue", "priority": "medium", "article": "KB-098 Promo code rules",
         "resolution": "The code excludes sale items; we have applied an equivalent credit to your account."},
    ),
    slowdowns={
        "slow_generation": Slowdown(
            activity="draft_customer_reply",
            ms=(16000, 24000),
            latency_type="UNCONSTRAINED_GEN_DRAG",
            output_tokens=(1800, 2600),
        ),
    },
)


# ── 2. Invoice reconciliation (clean) ────────────────────────────────────────

INVOICE = Workflow(
    name="wf_invoice_reconciliation",
    root_span="workflow_invoice_reconciliation",
    id_prefix="invoice",
    goal="Parse a vendor invoice, match it against its purchase order and route it for approval.",
    source_file="src/examples/invoice_reconciliation/activities.py",
    input="invoice_id={invoice}, vendor={vendor}, amount={amount}",
    steps=(
        Step(
            agent="InvoiceParserAgent",
            activity="parse_invoice_fields",
            model=SMALL,
            system="You extract structured fields from invoice OCR text. Answer with JSON only.",
            prompt="Extract vendor, PO number, total and currency from invoice {invoice}.",
            output='{{"vendor": "{vendor}", "po_number": "{po}", "total": "{amount}", "currency": "{currency}"}}',
            in_tok=(1400, 2300), out_tok=(50, 90), llm_ms=(500, 1200),
            tools=(Tool(
                "extract_invoice_ocr",
                args={"invoice_id": "{invoice}", "pages": "{pages}"},
                result={"pages": "{pages}", "confidence": "0.97"},
                ms=(300, 900),
            ),),
        ),
        Step(
            agent="LedgerMatchingAgent",
            activity="match_purchase_order",
            model=SMALL,
            system="You compare an invoice against the ERP purchase order and report any variance.",
            prompt="Compare invoice {invoice} total {amount} {currency} with purchase order {po}.",
            output="Invoice {invoice} matches purchase order {po}. Variance: {variance}.",
            in_tok=(700, 1200), out_tok=(40, 80), llm_ms=(400, 900),
            tools=(Tool(
                "query_erp_ledger",
                args={"po_number": "{po}"},
                result={"po_number": "{po}", "po_total": "{amount}", "status": "open"},
                ms=(150, 520),
            ),),
        ),
        Step(
            agent="ApprovalRoutingAgent",
            activity="route_for_approval",
            model=SMALL,
            system="You choose the approver for a reconciled invoice based on amount thresholds.",
            prompt="Route invoice {invoice} ({amount} {currency}) to the correct approver.",
            output="Invoice {invoice} routed to {approver} for approval.",
            in_tok=(420, 700), out_tok=(25, 50), llm_ms=(300, 700),
            tools=(Tool(
                "post_approval_request",
                args={"invoice_id": "{invoice}", "approver": "{approver}"},
                result={"request_id": "APR-{invoice}", "status": "queued"},
                ms=(90, 300),
            ),),
            tools_first=False,
        ),
    ),
    cases=(
        {"invoice": "INV-2026-7741", "vendor": "Northwind Logistics", "po": "PO-55120", "amount": "12480.00",
         "currency": "EUR", "pages": "2", "variance": "0.00", "approver": "finance-manager"},
        {"invoice": "INV-2026-7758", "vendor": "Atlas Office Supply", "po": "PO-55187", "amount": "842.60",
         "currency": "EUR", "pages": "1", "variance": "0.00", "approver": "team-lead"},
        {"invoice": "INV-2026-7790", "vendor": "Helix Cloud Services", "po": "PO-55203", "amount": "38900.00",
         "currency": "USD", "pages": "3", "variance": "0.00", "approver": "finance-director"},
        {"invoice": "INV-2026-7812", "vendor": "Brightline Catering", "po": "PO-55244", "amount": "2315.75",
         "currency": "EUR", "pages": "1", "variance": "0.00", "approver": "team-lead"},
        {"invoice": "INV-2026-7836", "vendor": "Meridian Freight", "po": "PO-55291", "amount": "6720.40",
         "currency": "GBP", "pages": "2", "variance": "0.40", "approver": "finance-manager"},
    ),
    slowdowns={
        "slow_ocr": Slowdown(
            activity="parse_invoice_fields",
            tool="extract_invoice_ocr",
            ms=(18000, 26000),
            latency_type="BLOCKING_TOOL_STALL",
        ),
    },
)


# ── 3. E-commerce claims (occasional errors) ─────────────────────────────────

CLAIMS = Workflow(
    name="wf_ecommerce_claims",
    root_span="workflow_ecommerce_claims",
    id_prefix="claims",
    goal="Triage a customer claim, verify the order and inventory, and decide the resolution.",
    source_file="src/examples/ecommerce_claims/activities.py",
    input="claim_id={claim}, order_id={order}, reason={reason}",
    steps=(
        Step(
            agent="ClaimIntakeAgent",
            activity="classify_claim_intake",
            model=SMALL,
            system="You classify e-commerce claims by type and urgency. Answer with JSON only.",
            prompt="Claim {claim} on order {order}: {reason}",
            output='{{"claim_type": "{claim_type}", "urgency": "{urgency}"}}',
            in_tok=(300, 520), out_tok=(20, 45), llm_ms=(350, 800),
        ),
        Step(
            agent="VerificationToolAgent",
            activity="verify_order_and_inventory_tools",
            model=SMALL,
            system="You verify a claim against the order record and current inventory.",
            prompt="Verify claim {claim}: order {order}, item {sku}. Is a replacement in stock?",
            output="Order {order} is valid and item {sku} is in stock ({stock} units).",
            in_tok=(800, 1400), out_tok=(45, 90), llm_ms=(450, 1000),
            tools=(
                Tool(
                    "fetch_order_record",
                    args={"order_id": "{order}"},
                    result={"order_id": "{order}", "sku": "{sku}", "paid": "{amount}", "status": "delivered"},
                    ms=(90, 320),
                ),
                Tool(
                    "check_inventory_status",
                    args={"sku": "{sku}", "warehouse": "{warehouse}"},
                    result={"sku": "{sku}", "in_stock": "{stock}"},
                    ms=(120, 450),
                ),
            ),
        ),
        Step(
            agent="ResolutionAgent",
            activity="decide_claim_resolution",
            model=MEDIUM,
            system="You decide between refund, replacement or rejection and explain the decision.",
            prompt="Decide the resolution for claim {claim} ({claim_type}) worth {amount}.",
            output="Claim {claim} approved: {resolution}.",
            in_tok=(1000, 1700), out_tok=(90, 180), llm_ms=(800, 1900),
            tools=(Tool(
                "issue_refund",
                args={"order_id": "{order}", "amount": "{amount}", "currency": "EUR"},
                result={"refund_id": "RF-{order}", "status": "processed"},
                ms=(150, 500),
            ),),
            tools_first=False,
        ),
    ),
    cases=(
        {"claim": "CLM-90211", "order": "ORD-771204", "reason": "Item arrived damaged", "claim_type": "damaged_item",
         "urgency": "high", "sku": "SKU-4471", "warehouse": "FRA-2", "stock": "38", "amount": "129.90",
         "resolution": "full refund of 129.90 EUR issued"},
        {"claim": "CLM-90258", "order": "ORD-771390", "reason": "Wrong size delivered", "claim_type": "wrong_item",
         "urgency": "medium", "sku": "SKU-2093", "warehouse": "AMS-1", "stock": "112", "amount": "59.00",
         "resolution": "replacement shipped and return label sent"},
        {"claim": "CLM-90304", "order": "ORD-771562", "reason": "Parcel never delivered", "claim_type": "missing_parcel",
         "urgency": "high", "sku": "SKU-8810", "warehouse": "FRA-2", "stock": "7", "amount": "245.50",
         "resolution": "full refund of 245.50 EUR issued"},
        {"claim": "CLM-90347", "order": "ORD-771718", "reason": "Product stopped working after a week",
         "claim_type": "defective_item", "urgency": "medium", "sku": "SKU-3356", "warehouse": "MAD-3", "stock": "54",
         "amount": "89.99", "resolution": "replacement shipped under warranty"},
        {"claim": "CLM-90391", "order": "ORD-771845", "reason": "Missing accessory in the box",
         "claim_type": "incomplete_order", "urgency": "low", "sku": "SKU-6120", "warehouse": "AMS-1", "stock": "203",
         "amount": "19.50", "resolution": "partial refund of 19.50 EUR issued"},
    ),
    failures={
        "tool_timeout": Failure(
            activity="verify_order_and_inventory_tools",
            where="tool",
            tool="check_inventory_status",
            exc_type="ToolTimeoutError",
            message="check_inventory_status timed out after 8000 ms waiting for warehouse {warehouse} (sku={sku}).",
            code_line="stock = await inventory_client.get_stock(sku, warehouse, timeout=8.0)",
            ms=(8000, 8150),
        ),
        "payment_api_unavailable": Failure(
            activity="decide_claim_resolution",
            where="tool",
            tool="issue_refund",
            exc_type="UpstreamServiceError",
            message="Payment gateway returned HTTP 503 Service Unavailable for POST /v2/refunds "
                    "(order {order}); the refund was not issued.",
            code_line="refund = payments.issue_refund(order_id=order_id, amount=decision.amount)",
            ms=(900, 1600),
            http_status=503,
        ),
        "invalid_tool_arguments": Failure(
            activity="decide_claim_resolution",
            where="tool",
            tool="issue_refund",
            exc_type="InvalidToolArgumentsError",
            message="issue_refund rejected arguments: 'amount' must be a positive decimal, got '{amount} EUR'.",
            code_line="refund = payments.issue_refund(order_id=order_id, amount=decision.amount)",
            ms=(40, 120),
        ),
    },
    slowdowns={
        "slow_inventory_lookup": Slowdown(
            activity="verify_order_and_inventory_tools",
            tool="check_inventory_status",
            ms=(14000, 19000),
            latency_type="BLOCKING_TOOL_STALL",
        ),
    },
)


# ── 4. KYC onboarding (starts broken, then recovers) ─────────────────────────

KYC = Workflow(
    name="wf_kyc_onboarding",
    root_span="workflow_kyc_onboarding",
    id_prefix="kyc",
    goal="Ingest identity documents, extract the identity fields, screen sanctions lists and decide onboarding.",
    source_file="src/examples/kyc_onboarding/activities.py",
    input="applicant_id={applicant}, document_type={doc_type}, country={country}",
    steps=(
        Step(
            agent="DocumentIntakeAgent",
            activity="ingest_identity_documents",
            model=SMALL,
            system="You check that an uploaded identity document is legible and complete.",
            prompt="Check the {doc_type} uploaded by applicant {applicant}.",
            output="The {doc_type} is legible, all four corners are visible and it has not expired.",
            in_tok=(900, 1500), out_tok=(35, 70), llm_ms=(450, 1000),
            tools=(Tool(
                "extract_document_ocr",
                args={"applicant_id": "{applicant}", "document_type": "{doc_type}"},
                result={"document_type": "{doc_type}", "mrz_detected": "true", "confidence": "0.95"},
                ms=(400, 1100),
            ),),
        ),
        Step(
            agent="IdentityExtractionAgent",
            activity="extract_identity_fields",
            model=MEDIUM,
            system="You extract identity fields from document OCR text. Answer with JSON matching IdentityRecord.",
            prompt="Extract full name, date of birth, document number and nationality for applicant {applicant}.",
            output='{{"full_name": "{name}", "date_of_birth": "{dob}", "document_number": "{doc_number}", "nationality": "{country}"}}',
            in_tok=(1300, 2100), out_tok=(60, 110), llm_ms=(700, 1600),
        ),
        Step(
            agent="SanctionsScreeningAgent",
            activity="screen_sanctions_lists",
            model=SMALL,
            system="You interpret sanctions and PEP screening results.",
            prompt="Interpret the screening result for {name} ({country}).",
            output="No sanctions or PEP matches were found for {name}.",
            in_tok=(500, 850), out_tok=(25, 55), llm_ms=(350, 800),
            tools=(Tool(
                "query_sanctions_api",
                args={"full_name": "{name}", "date_of_birth": "{dob}"},
                result={"matches": "0", "lists_checked": "OFAC, EU, UN"},
                ms=(200, 650),
            ),),
        ),
        Step(
            agent="OnboardingDecisionAgent",
            activity="finalize_onboarding_decision",
            model=SMALL,
            system="You issue the onboarding decision from the verification results.",
            prompt="Issue the onboarding decision for applicant {applicant}.",
            output="Applicant {applicant} approved for onboarding at risk level {risk}.",
            in_tok=(450, 760), out_tok=(25, 50), llm_ms=(300, 700),
        ),
    ),
    cases=(
        {"applicant": "APP-30417", "doc_type": "passport", "country": "FR", "name": "Camille Laurent",
         "dob": "1989-04-17", "doc_number": "19FR48213", "risk": "low"},
        {"applicant": "APP-30452", "doc_type": "national_id", "country": "DE", "name": "Jonas Weber",
         "dob": "1994-11-02", "doc_number": "L01X00T47", "risk": "low"},
        {"applicant": "APP-30488", "doc_type": "passport", "country": "IN", "name": "Ananya Rao",
         "dob": "1991-07-29", "doc_number": "Z4418823", "risk": "medium"},
        {"applicant": "APP-30523", "doc_type": "driving_licence", "country": "ES", "name": "Lucia Navarro",
         "dob": "1986-01-13", "doc_number": "48213390K", "risk": "low"},
    ),
    failures={
        "schema_validation": Failure(
            activity="extract_identity_fields",
            where="after_chat",
            exc_type="ValidationError",
            message="1 validation error for IdentityRecord: date_of_birth - input should be a valid date "
                    "in YYYY-MM-DD format, got '17/04/89' (applicant {applicant}).",
            code_line="record = IdentityRecord.model_validate_json(response.choices[0].message.content)",
        ),
        "sanctions_api_auth": Failure(
            activity="screen_sanctions_lists",
            where="tool",
            tool="query_sanctions_api",
            exc_type="AuthenticationError",
            message="Sanctions screening API returned HTTP 401 Unauthorized: the API key has expired "
                    "(applicant {applicant}).",
            code_line="result = await sanctions_client.screen(full_name=name, date_of_birth=dob)",
            ms=(120, 300),
            http_status=401,
        ),
    },
)


# ── 5. Loan underwriting (starts good, then degrades) ────────────────────────

LOAN = Workflow(
    name="wf_loan_underwriting",
    root_span="workflow_loan_underwriting",
    id_prefix="loan",
    goal="Collect a loan application, analyse the credit history, score the risk and issue a decision.",
    source_file="src/examples/loan_underwriting/activities.py",
    input="application_id={application}, amount={amount}, term_months={term}",
    steps=(
        Step(
            agent="ApplicationIntakeAgent",
            activity="collect_application_data",
            model=SMALL,
            system="You summarise a loan application for the underwriting team.",
            prompt="Summarise application {application}: {amount} EUR over {term} months.",
            output="Application {application}: {amount} EUR over {term} months, declared income {income} EUR.",
            in_tok=(600, 1000), out_tok=(45, 90), llm_ms=(400, 900),
            tools=(Tool(
                "fetch_applicant_profile",
                args={"application_id": "{application}"},
                result={"application_id": "{application}", "income": "{income}", "employment": "permanent"},
                ms=(100, 380),
            ),),
        ),
        Step(
            agent="CreditAnalysisAgent",
            activity="analyze_credit_history",
            model=MEDIUM,
            system="You analyse a credit bureau report and highlight risk factors.",
            prompt="Analyse the credit bureau report for application {application}.",
            output="Credit score {score}. No defaults in the last 24 months; utilisation is {utilisation}.",
            in_tok=(2200, 3600), out_tok=(110, 200), llm_ms=(900, 2100),
            tools=(Tool(
                "pull_credit_bureau_report",
                args={"application_id": "{application}", "bureau": "{bureau}"},
                result={"bureau": "{bureau}", "score": "{score}", "open_accounts": "4"},
                ms=(350, 950),
            ),),
        ),
        Step(
            agent="RiskScoringAgent",
            activity="compute_risk_score",
            model=LARGE,
            system="You compute a risk grade from the application summary and the credit analysis.",
            prompt="Compute the risk grade for application {application} from the credit analysis.",
            output="Risk grade {grade}: debt-to-income ratio is within policy limits.",
            in_tok=(2600, 4200), out_tok=(80, 150), llm_ms=(1100, 2600),
        ),
        Step(
            agent="UnderwritingDecisionAgent",
            activity="issue_underwriting_decision",
            model=SMALL,
            system="You issue the underwriting decision and its conditions.",
            prompt="Issue the decision for application {application} at risk grade {grade}.",
            output="Application {application} approved at {rate}% APR.",
            in_tok=(520, 880), out_tok=(30, 60), llm_ms=(300, 700),
        ),
    ),
    cases=(
        {"application": "LN-66102", "amount": "25000", "term": "60", "income": "58000", "bureau": "Schufa",
         "score": "742", "utilisation": "23%", "grade": "B", "rate": "5.9"},
        {"application": "LN-66148", "amount": "12000", "term": "36", "income": "41000", "bureau": "Experian",
         "score": "701", "utilisation": "31%", "grade": "B", "rate": "6.4"},
        {"application": "LN-66191", "amount": "48000", "term": "84", "income": "92000", "bureau": "Equifax",
         "score": "788", "utilisation": "12%", "grade": "A", "rate": "4.8"},
        {"application": "LN-66237", "amount": "8000", "term": "24", "income": "36500", "bureau": "Schufa",
         "score": "665", "utilisation": "44%", "grade": "C", "rate": "7.9"},
    ),
    failures={
        "rate_limit_exhausted": Failure(
            activity="analyze_credit_history",
            where="tool",
            tool="pull_credit_bureau_report",
            attempts=3,
            exc_type="RateLimitExhaustedError",
            message="pull_credit_bureau_report failed after 3 attempts: {bureau} API returned HTTP 429 "
                    "Too Many Requests (application {application}).",
            code_line="report = await bureau_client.pull_report(application_id, bureau=bureau)",
            ms=(900, 1300),
            http_status=429,
        ),
        "agent_loop_limit": Failure(
            activity="compute_risk_score",
            where="after_chat",
            chat_attempts=4,
            exc_type="AgentLoopLimitError",
            message="RiskScoringAgent exceeded the limit of 4 reasoning iterations without producing a risk "
                    "grade: it kept asking CreditAnalysisAgent for the same bureau data (application {application}).",
            code_line="raise AgentLoopLimitError(agent=self.name, iterations=self.max_iterations)",
        ),
        "context_overflow": Failure(
            activity="compute_risk_score",
            where="chat",
            exc_type="ContextLengthExceededError",
            message="Prompt of 134210 tokens exceeds the 131072 token context window of mistral-large-latest: "
                    "the full credit bureau report was appended uncompressed (application {application}).",
            code_line="response = await client.chat.complete_async(model=RISK_MODEL, messages=messages)",
            ms=(250, 600),
            input_tokens=134210,
            http_status=400,
        ),
    },
    slowdowns={
        "slow_bureau_report": Slowdown(
            activity="analyze_credit_history",
            tool="pull_credit_bureau_report",
            ms=(20000, 30000),
            latency_type="BLOCKING_TOOL_STALL",
        ),
    },
)


# ── 6. Document extraction (almost all errors) ───────────────────────────────

DOCEXT = Workflow(
    name="wf_document_extraction",
    root_span="workflow_document_extraction",
    id_prefix="docext",
    goal="Segment a scanned document, extract its structured fields and validate the payload.",
    source_file="src/examples/document_extraction/activities.py",
    input="document_id={document}, document_type={doc_type}, pages={pages}",
    steps=(
        Step(
            agent="PageSegmentationAgent",
            activity="segment_document_pages",
            model=SMALL,
            system="You describe the layout regions found on each page of a scanned document.",
            prompt="Describe the layout of {doc_type} {document} ({pages} pages).",
            output="Found {regions} layout regions across {pages} pages: header, body tables and signature block.",
            in_tok=(1500, 2600), out_tok=(60, 120), llm_ms=(600, 1400),
            tools=(Tool(
                "run_layout_ocr",
                args={"document_id": "{document}", "pages": "{pages}", "dpi": "300"},
                result={"pages": "{pages}", "regions": "{regions}"},
                ms=(700, 1800),
            ),),
        ),
        Step(
            agent="FieldExtractionAgent",
            activity="extract_structured_fields",
            model=MEDIUM,
            system="You extract the requested fields from segmented document text. Answer with JSON only.",
            prompt="Extract the key fields from {doc_type} {document}.",
            output='{{"document_id": "{document}", "party": "{party}", "effective_date": "{date}", "total_value": "{value}"}}',
            in_tok=(2400, 4000), out_tok=(90, 170), llm_ms=(900, 2200),
        ),
        Step(
            agent="ValidationAgent",
            activity="validate_extracted_payload",
            model=SMALL,
            system="You validate an extracted payload against the document schema.",
            prompt="Validate the extracted payload for {document}.",
            output="Payload for {document} is valid: all required fields are present.",
            in_tok=(500, 850), out_tok=(20, 45), llm_ms=(300, 700),
        ),
    ),
    cases=(
        {"document": "DOC-18840", "doc_type": "lease_agreement", "pages": "14", "regions": "62",
         "party": "Harbour Estates Ltd", "date": "2026-09-01", "value": "184000.00"},
        {"document": "DOC-18871", "doc_type": "supplier_contract", "pages": "9", "regions": "41",
         "party": "Vertex Components GmbH", "date": "2026-08-15", "value": "76500.00"},
        {"document": "DOC-18903", "doc_type": "insurance_policy", "pages": "22", "regions": "97",
         "party": "Alder Mutual", "date": "2026-10-01", "value": "12400.00"},
    ),
    failures={
        "ocr_tool_failure": Failure(
            activity="segment_document_pages",
            where="tool",
            tool="run_layout_ocr",
            exc_type="OCRProcessingError",
            message="run_layout_ocr failed on {document}: page 3 of {pages} could not be decoded "
                    "(unsupported JBIG2 compression in scanned PDF).",
            code_line="layout = ocr_engine.run_layout(document_bytes, dpi=300)",
            ms=(1200, 2400),
        ),
        "handoff_state_lost": Failure(
            activity="extract_structured_fields",
            where="before_chat",
            exc_type="KeyError",
            message="'segmented_pages' missing from handoff state passed by PageSegmentationAgent "
                    "(document {document}).",
            code_line="pages = handoff_state['segmented_pages']",
            ms=(15, 60),
        ),
        "truncated_output": Failure(
            activity="extract_structured_fields",
            where="after_chat",
            finish_reason="length",
            output_tokens=512,
            exc_type="JSONDecodeError",
            message="Model output was cut off at max_tokens=512 (finish_reason=length); the extracted JSON "
                    "for {document} is incomplete: Unterminated string starting at line 1 column 1840.",
            code_line="payload = json.loads(response.choices[0].message.content)",
        ),
    },
)


# ── 7. Loan processing (Ejru5/ObservabilityTest, src/workflows/loan_workflow.py) ──
# Activity names match the real functions so Auto-Fix resolves the right file.
# The failure is a real defect: generate_pdf_report formats LLM-extracted amounts
# with ':,.2f', which raises when extract_bank_details returns them as strings.

_LOAN_APPLICANTS = (
    {"name": "John Doe", "id_type": "pan", "id_number": "ABCDE1234F", "loan_amount": "150000.0",
     "loan_type": "personal", "id_doc": "file-id-7f21", "stmt_doc": "file-stmt-7f22", "id_chars": "412",
     "stmt_chars": "8841", "account": "1234567890", "bank": "Global Standard Bank",
     "income": "8500.00", "balance": "15340.50", "credits": "52500.00", "debits": "28200.00", "emi": "6",
     "dti": "0.41", "foir": "0.47", "score": "64", "decision": "Conditional Approval",
     "approved": "119,000.00", "pdf_bytes": "48211"},
    {"name": "Jane Smith", "id_type": "aadhaar", "id_number": "123456789012", "loan_amount": "200000.0",
     "loan_type": "home", "id_doc": "file-id-3c90", "stmt_doc": "file-stmt-3c91", "id_chars": "388",
     "stmt_chars": "9302", "account": "9876543210", "bank": "National Trust Bank",
     "income": "10000.00", "balance": "18500.00", "credits": "60000.00", "debits": "32000.00", "emi": "4",
     "dti": "0.30", "foir": "0.36", "score": "81", "decision": "Approve",
     "approved": "200,000.00", "pdf_bytes": "49870"},
    {"name": "Robert Kumar", "id_type": "pan", "id_number": "XYZAB5678G", "loan_amount": "500000.0",
     "loan_type": "business", "id_doc": "file-id-91aa", "stmt_doc": "file-stmt-91ab", "id_chars": "405",
     "stmt_chars": "11204", "account": "5566778899", "bank": "City Union Bank",
     "income": "15000.00", "balance": "22000.00", "credits": "90000.00", "debits": "55000.00", "emi": "8",
     "dti": "0.52", "foir": "0.58", "score": "47", "decision": "Reject",
     "approved": "120,000.00", "pdf_bytes": "47602"},
)


def _amounts(applicant: Dict[str, str], as_text: bool) -> Dict[str, str]:
    """JSON values for the amounts: plain numbers, or the comma-grouped strings the model sometimes returns."""
    out = {}
    for key in ("income", "balance", "credits", "debits"):
        value = float(applicant[key])
        out[f"{key}_val"] = f'"{value:,.2f}"' if as_text else f"{value:.2f}"
    return out


# Each applicant twice: amounts as numbers (runs that succeed) and as strings (runs that hit the bug).
_LOAN_CASES = tuple(
    {**a, **_amounts(a, style == "text"), "amount_style": style}
    for a in _LOAN_APPLICANTS
    for style in ("number", "text")
)


LOAN_PROCESSING = Workflow(
    name="loan-processing-workflow",
    root_span="loan-processing-workflow",
    id_prefix="loanproc",
    goal="Verify the applicant's identity and bank statement, score the risk, decide the loan and render a PDF report.",
    source_file="src/workflows/loan_workflow.py",
    input="name={name}, id_type={id_type}, id_number={id_number}, loan_amount={loan_amount}, loan_type={loan_type}",
    steps=(
        Step(
            agent="OCR",
            activity="extract_ocr_data",
            model="mistral-ocr-latest",
            system="",
            prompt="",
            output="Extracted {id_chars} characters from identity",
            in_tok=(0, 0), out_tok=(0, 0), llm_ms=(0, 0),
            tools=(Tool(
                "mistral_ocr_process",
                args={"model": "mistral-ocr-latest", "doc_type": "identity", "document": "{id_doc}"},
                result={"pages": "1", "characters": "{id_chars}"},
                ms=(900, 1800),
            ),),
            llm=False,
        ),
        Step(
            agent="IDValidator",
            activity="validate_id_number",
            model=LARGE,
            system="",
            prompt='Given the following text extracted from an identity document, determine whether the ID number '
                   '"{id_number}" is present in the text. Respond with exactly YES or NO.',
            output="YES",
            in_tok=(380, 620), out_tok=(1, 3), llm_ms=(400, 900),
        ),
        Step(
            agent="DBVerifier",
            activity="validate_person_details",
            model=LARGE,
            system="", prompt="",
            output="Person found. Mismatches: None",
            in_tok=(0, 0), out_tok=(0, 0), llm_ms=(0, 0),
            tools=(Tool(
                "get_person_by_id",
                args={"id_number": "{id_number}"},
                result={"id_number": "{id_number}", "name": "{name}", "id_type": "{id_type}"},
                ms=(3, 15),
            ),),
            llm=False,
        ),
        Step(
            agent="AccountLinker",
            activity="validate_account_linked",
            model=LARGE,
            system="", prompt="",
            output="Found 1 linked account(s)",
            in_tok=(0, 0), out_tok=(0, 0), llm_ms=(0, 0),
            tools=(Tool(
                "get_bank_accounts_by_id",
                args={"id_number": "{id_number}"},
                result={"account_number": "{account}", "bank_name": "{bank}"},
                ms=(3, 15),
            ),),
            llm=False,
        ),
        Step(
            agent="OCR",
            activity="extract_ocr_data",
            model="mistral-ocr-latest",
            system="", prompt="",
            output="Extracted {stmt_chars} characters from bank_statement",
            in_tok=(0, 0), out_tok=(0, 0), llm_ms=(0, 0),
            tools=(Tool(
                "mistral_ocr_process",
                args={"model": "mistral-ocr-latest", "doc_type": "bank_statement", "document": "{stmt_doc}"},
                result={"pages": "6", "characters": "{stmt_chars}"},
                ms=(2400, 4200),
            ),),
            llm=False,
        ),
        Step(
            agent="FinancialExtractor",
            activity="extract_bank_details",
            model=LARGE,
            system="",
            prompt="You are a financial document analysis expert. Extract the following information from this bank "
                   "statement text and return it as a JSON object. Account holder expected name: {name}",
            output='{{"name": "{name}", "account_number": "{account}", "monthly_income": {income_val}, '
                   '"average_balance": {balance_val}, "total_credits": {credits_val}, '
                   '"total_debits": {debits_val}, "number_of_emi": {emi}, "salary_frequency": "monthly", '
                   '"risk_flags": []}}',
            in_tok=(2600, 4400), out_tok=(120, 220), llm_ms=(1800, 3600),
        ),
        Step(
            agent="StatementValidator",
            activity="validate_bank_statement",
            model=LARGE,
            system="", prompt="",
            output="Validation complete. Discrepancies: 0",
            in_tok=(0, 0), out_tok=(0, 0), llm_ms=(0, 0),
            tools=(Tool(
                "get_bank_statement_by_account",
                args={"account_number": "{account}"},
                result={"statement_period": "2025-H2", "total_credits": "{credits}", "monthly_income": "{income}"},
                ms=(3, 15),
            ),),
            llm=False,
        ),
        Step(
            agent="RiskAgent",
            activity="calculate_risk_score",
            model=LARGE,
            system="",
            prompt="You are a loan risk assessment expert. Given the following financial data, calculate a "
                   "comprehensive risk score. Return ALL the original data fields PLUS dti_ratio, foir, "
                   "average_balance_ratio, income_stability_score and final_score.",
            output='{{"total_credits": {credits_val}, "average_balance": {balance_val}, '
                   '"dti_ratio": {dti}, "foir": {foir}, "income_stability_score": 82, "final_score": {score}}}',
            in_tok=(700, 1100), out_tok=(140, 260), llm_ms=(1500, 3200),
        ),
        Step(
            agent="Approver",
            activity="make_approval_decision",
            model=LARGE,
            system="", prompt="",
            output="Decision: {decision} | Approved: ${approved}",
            in_tok=(0, 0), out_tok=(0, 0), llm_ms=(0, 0),
            llm=False,
        ),
        Step(
            agent="ReportGenerator",
            activity="generate_pdf_report",
            model=LARGE,
            system="", prompt="",
            output="Report saved to output/{id_number}.pdf",
            in_tok=(0, 0), out_tok=(0, 0), llm_ms=(0, 0),
            tools=(Tool(
                "reportlab_render_pdf",
                args={"output_path": "output/{id_number}.pdf", "sections": "5"},
                result={"pages": "2", "bytes": "{pdf_bytes}"},
                ms=(120, 400),
            ),),
            llm=False,
        ),
    ),
    cases=_LOAN_CASES,
    failures={
        "pdf_amount_format": Failure(
            activity="generate_pdf_report",
            where="before_chat",
            exc_type="ValueError",
            message="Unknown format code 'f' for object of type 'str'",
            code_line="(\"Total Credits\", f\"${data.get('total_credits', 0):,.2f}\" if data.get('total_credits') else \"N/A\"),",
            line=447,
            ms=(20, 80),
            case_where=("amount_style", "text"),
        ),
    },
)


WORKFLOWS: Dict[str, Workflow] = {
    wf.name: wf for wf in (SUPPORT, INVOICE, CLAIMS, KYC, LOAN, DOCEXT, LOAN_PROCESSING)
}
