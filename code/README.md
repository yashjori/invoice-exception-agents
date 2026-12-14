# Invoice exception desk (UC1, Part A)

Takes one invoice ID, checks it against the purchase order, the goods receipt, the vendor record and the AP policy
(`../docs/ap_policy.md`), and decides `pay`, `hold` or `escalate`. It then records the decision in the mock ERP
(`../mock_system/`). Built with LangGraph; Gemini (through `langchain-google-genai`) is used only to read vendor
emails and to draft the hold email.

## Set up and run

You need Python 3.12 (built and tested on 3.12.10), and the data pack (the repo root, which holds `data/` and `docs/`).
Run everything from `code/`.

**Windows (PowerShell)**

```powershell
py check_setup.py                      # from the repo root, once; run until it says ALL SET
cd code
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env                 # then put your Gemini key in .env
python -m app run --case ../samples/UC1-S01.json --out out/UC1-S01.json
python -m app eval --cases tests/cases
python -m pytest tests/unit            # unit tests: no real API calls
```

**Mac / Linux**

```bash
python3 check_setup.py                 # from the repo root, once
cd code
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                   # then put your Gemini key in .env
python -m app run --case ../samples/UC1-S01.json --out out/UC1-S01.json
python -m app eval --cases tests/cases
python -m pytest tests/unit
```

Settings come from environment variables or `.env` (keys are never in the code):

| Variable | Meaning | Default |
| --- | --- | --- |
| `GEMINI_API_KEY`, `GEMINI_BASE_URL` | Gemini key and address | none (the key is needed only when a Gemini call happens) |
| `GEMINI_MODEL` | model for every role | `gemini-3.5-flash-lite` |
| `GEMINI_MODEL_<ROLE>` | per-role override, e.g. `GEMINI_MODEL_EMAIL`, `GEMINI_MODEL_DRAFTER` | `GEMINI_MODEL` |
| `DATA_DIR` | folder holding `data/` and `docs/` | repo root |
| `MOCK_SYSTEM_DIR` | where the ERP and outbox files go | `../mock_system` |
| `LLM_LOG_PATH` | model-call log | `logs/llm_calls.jsonl` |
| `GEMINI_RPM` | most requests per minute we allow ourselves | 10 |

`run` exit codes: 0 done, 1 the case could not be completed (message printed, nothing written),
2 the Gemini daily quota is used up (message printed, nothing written).
`eval` writes `tests/score.json` and stops with exit code 2 if the daily quota runs out.

Most invoices need **no** Gemini call. Only a price-variance invoice with a vendor email, and every hold, call Gemini.

## Design

Policy checks are plain, tested code, because the policy is exact (for example "no tolerance" on quantity, ±2% on price).
The model reads text, which code cannot: the vendor's covering email, and the wording of the hold email.

![Architecture: graph, tools and data](docs/architecture.png)

The picture shows the agents, the tools each uses and the data they read. It is drawn by `docs/make_architecture.py`
(output `docs/architecture.svg` and `.png`; needs Chrome). A unit test fails if its node list differs from the compiled graph.
The raw graph, generated from LangGraph itself, is in [`docs/graph.md`](docs/graph.md) (`docs/make_diagram.py`). There every check can
lead to every other check because the plan chooses the order at run time. The routes are:

```
intake -> orchestrator -> [duplicate, vendor_risk, quantity, price, gst: only those the plan calls]
       -> decide -> plan_followup -> [email_reader] -> [draft_vendor_email] -> validate_result -> write_outputs
```

| Node | What it does | Model call |
| --- | --- | --- |
| `intake` | loads invoice, lines, PO, GRN, vendor, agreements, vendor email through the tools; raises a clear error if the invoice or vendor is missing | no |
| `orchestrator` | builds a structured `Plan`: every check with `run` true/false and a reason. Rule-based, logged | no |
| `duplicate`, `vendor_risk`, `quantity`, `price`, `gst` | one policy check each (Policy 4.1, 5, 3.2, 3.3-3.4, 3.5); each returns a `Finding` | no |
| `decide` | combines findings: main reason by Policy 7.1 priority, decision, `needs_human` (Policy 8), citations | no |
| `plan_followup` | second plan: read the email only if PRICE_VARIANCE and the vendor sent one; draft the vendor email only for a hold | no |
| `email_reader` | Gemini, structured output: what the email claims, whether it cites an agreement on file, whether it contains instructions (ignored, Policy 10.1) | yes |
| `draft_vendor_email` | Gemini, structured output: the hold email (Policy 9.1) | yes |
| `validate_result` | builds the `Result`, checks it with Pydantic and against the tool data | no |
| `write_outputs` | writes the vendor email (holds), then the ERP line | no |

Different invoices take different routes: a missing PO skips `quantity` and `price`; an escalation skips both Gemini nodes;
a clean invoice uses no Gemini call at all.

**Why LangGraph:** the route depends on the invoice, and LangGraph gives conditional edges that follow the plan,
a typed shared state, and a step cap (`recursion_limit`, 25; the longest route is 13 steps) so a run cannot loop.
The graph is small enough to read in one sitting.

**Why a rule-based orchestrator:** the plan depends only on facts (PO exists, GRN exists, vendor status, email exists).
Asking a model to decide that would spend quota and could skip a check. The plan is still a structured, logged object with a reason per step.

## Tools

All data access goes through LangChain tools in `app/tools/`; graph nodes never open the database.

- `data_tools.py` (read-only, SQLite opened with `mode=ro`): `get_invoice`, `get_invoice_lines`, `get_po`, `get_po_lines`, `get_grn`, `get_grn_lines`, `get_vendor`, `get_item`, `find_same_vendor_same_total`, `get_agreements`, `get_vendor_email`. IDs are checked against a pattern first. A missing record returns `None` or `[]`; the specialists never invent a value (Policy 6.3).
- `write_tools.py`: `write_erp_status` (one line per invoice in `erp_payment_status.jsonl`; a rerun replaces the line) and `write_vendor_email`.
- A tool that raises (database error, unreadable file) stops the run with a `CaseError` naming the invoice; nothing is written.

## Models used and why

- Default and only model: `gemini-3.5-flash-lite`, the cheapest current Flash model. The tasks are short and structured
  (read one email, write one short email), and the free tier is small. IDs are read from the environment, never hard-coded; Gemini 2.5 IDs are refused.
- Two roles, so each can be changed on its own: `email` (email reader) and `drafter` (hold email).
- `max_retries=1` in the library, because we do our own retries so every attempt is logged. No temperature is set (this model ignores it).
- Every model call is written to `logs/llm_calls.jsonl` by a callback (time, node, case and trace IDs, attempt, model, the full prompt, the reply or error, token usage, duration). The plans are logged there too.

## Failure handling

Tested with fake models and tools in `tests/unit/test_failures.py`; no quota is used.

| Problem | What happens |
| --- | --- |
| Invoice or vendor not found | `error: ...`, exit 1, nothing written, no model call |
| No PO | `UNKNOWN_PO` escalate (Policy 6.2) |
| No goods receipt, or one with no lines | `MISSING_GRN` hold; empty receipt counts as nothing received |
| A tool fails | the run stops with a clear error, nothing written, never a pay |
| Model reply is invalid (wrong shape, or fails our data checks) | the error is sent back to the model; at most 2 retries (3 calls); then a template email / no email insight is used |
| Gemini 429 per minute | wait 2s, 4s, 8s (plus jitter), 4 attempts; then the template email. Calls are also spaced by `GEMINI_RPM` |
| Gemini daily quota used up | detected, not retried; `run` exits 2 with a message, `eval` stops and does not write `score.json` |
| Anything unexpected | one `CaseError` with the exception type and text |

Gemini never decides pay/hold/escalate, so a model failure cannot produce a wrong decision, only a template email.
Writes happen last (email first, then the ERP line), so a failed run leaves no half-recorded invoice.

## Tests and score

- `tests/unit/`: 125 unit tests (tools, policy checks, orchestrator, retry, scoring, failures, diagram). No real API calls.
- `tests/cases/` and `tests/expected/`: the 5 samples (copied unchanged from `../samples`) and five cases of my own (UC1-T01 to T05), found by querying the data for rules the five samples do not cover: duplicate, blocked vendor with a second problem, bank change, price variance with an agreement, and a clean pay over ₹5 lakh. Their reasoning is in `docs/test_case_drafts.md`.
- Scoring follows `../schema`: decision, reason code, amount within tolerance, key numbers, `must_cite`, `needs_human`. We also check `other_reasons` when an expected file lists it.
- `python -m app eval --cases tests/cases` scores all 10 cases and writes `tests/score.json`. The last score on file is 10 of 10, using 7 Gemini calls, but it was made before the failure-handling changes and has not been repeated since.
- Policy rules, sources and the decisions made on unclear points: `docs/business_rules.md`.

## Known limitations

- `trace_id` is a random ID written into the result and every log line in `logs/llm_calls.jsonl`. There is no tracing service behind it.
- Daily-quota detection looks for "per day" in the 429 message. It is tested with fakes only, not against a real daily-quota error.
- Mac and Linux commands are untested; everything was built and run on Windows.
- The ERP status values (`pay`, `hold`, `escalate`) and the layout of the vendor email are my own choice; the brief does not fix them.
- Some rules are covered only by unit tests, not by a case in `tests/cases/`.
- `GEMINI_RPM` defaults to 10, a cautious guess; set it to your real limit.
- When Gemini keeps failing (a per-minute 429 that never clears, or replies that stay invalid), the run still finishes and the vendor gets a fixed template email instead of a written one, and the email-reader's note is left out. This is a deliberate choice, and it cannot change the decision, reason, `needs_human`, amount or citations: those are fixed by `decide` before any model runs, and the two Gemini nodes only add the email and a note. `test_the_template_fallback_never_changes_the_decision` checks it. A used-up daily quota is different: it stops the run.
