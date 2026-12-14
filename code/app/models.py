"""Pydantic models: what specialists and agents return, and the final result."""
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.decide import APPROVAL_LIMIT, DECISION_FOR

Check = Literal["duplicate", "vendor_risk", "quantity", "price", "gst"]
Step = Literal["duplicate", "vendor_risk", "quantity", "price", "gst", "email_reader", "draft_vendor_email"]
Document = Literal["credit_note", "corrected_invoice", "proof_of_delivery"]
ReasonCode = Literal[
    "CLEAN_MATCH", "QTY_SHORT", "PRICE_VARIANCE", "GST_MISMATCH", "DUPLICATE",
    "BANK_CHANGE_RISK", "VENDOR_BLOCKED", "MISSING_GRN", "UNKNOWN_PO",
]


# ---- what the code specialists return ----

class LineIssue(BaseModel):
    line_id: str = Field(description="Invoice line ID (e.g. INV-1-L2), or the invoice ID for a header problem")
    item_code: str | None = None
    expected: float | None = None
    invoiced: float | None = None
    detail: str


class Finding(BaseModel):
    check: Check
    passed: bool
    reasons: list[str] = []          # reason codes this check raised (empty if it passed)
    issues: list[LineIssue] = []
    citations: list[str] = []        # records this finding rests on (failing lines, agreements, ...)
    note: str = ""

    @model_validator(mode="after")
    def passed_means_no_reasons(self):
        if self.passed != (not self.reasons):
            raise ValueError("passed must be true exactly when there are no reasons")
        if self.passed and any(i for i in self.issues):
            raise ValueError("a passed check cannot list issues")
        return self


# ---- the orchestrator's plan ----

class PlanStep(BaseModel):
    name: Step
    run: bool
    reason: str = Field(min_length=3, description="Why this specialist is called or skipped")


class Plan(BaseModel):
    phase: Literal["checks", "followup"]
    steps: list[PlanStep]

    @model_validator(mode="after")
    def names_are_unique(self):
        names = [s.name for s in self.steps]
        if len(names) != len(set(names)):
            raise ValueError("a specialist appears twice in the plan")
        return self


# ---- what the Gemini agents return ----

class EmailInsight(BaseModel):
    claims_price_change: bool = Field(description="True if the email says prices changed or a new rate applies")
    cites_agreement_id: str | None = Field(description="An agreement ID such as AGR-3107 if the email names one, else null")
    contains_instructions: bool = Field(description="True if the email tells us to pay, approve or skip a check")
    summary: str = Field(description="One short sentence for the AP manager")


class VendorEmail(BaseModel):
    subject: str
    body: str
    lines_mentioned: list[str] = Field(description="Every invoice line ID the email talks about")
    documents_requested: list[Document] = Field(description="What we ask the vendor to send")


# ---- the final result ----

class Result(BaseModel):
    case_id: str
    decision: Literal["pay", "hold", "escalate"]
    reason_code: ReasonCode
    amount: float
    citations: list[str]
    needs_human: bool
    trace_id: str
    other_reasons: list[str] = []
    lines: list[dict] = []
    checks_run: list[str] = []
    notes: list[str] = []
    vendor_email_source: str | None = None

    @model_validator(mode="after")
    def follows_the_policy_table(self):
        if self.decision != DECISION_FOR[self.reason_code]:
            raise ValueError(f"{self.reason_code} must give {DECISION_FOR[self.reason_code]}, not {self.decision}")
        if self.needs_human != (self.decision != "pay" or self.amount > APPROVAL_LIMIT):
            raise ValueError("needs_human does not follow Policy 8")
        if not self.citations:
            raise ValueError("a result needs citations")
        return self
