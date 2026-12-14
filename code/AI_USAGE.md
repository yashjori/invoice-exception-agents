# How I used AI coding tools

## Tool

Claude Code (Anthropic's CLI) in this repository, in a long single working session. All model calls made by the
finished system go to Gemini only; Claude Code was used to build it.

## What I used it for

1. **Understanding the brief.** I asked it to read the pack and explain the policy in plain words, how each sample reaches its answer, and what is unclear. No code at that stage.
2. **Writing down the rules.** `docs/business_rules.md` (each rule, its source file, open questions) and `CLAUDE.md` (the rules the assistant must follow: Part A only, LangGraph, Gemini only, data only through tools, change files only in `code/`, never read `.env`).
3. **Design.** I asked for a LangGraph design and an estimate of Gemini calls per invoice, and asked it to check the current library docs rather than use memory.
4. **Building in steps.** Tools and model factory with retry and logging; then all specialists, the orchestrator and the validation; then `eval` with scoring and pacing; then test cases; then failure handling. Each step was a separate request with its own tests.
5. **Finding test invoices.** It queried the data for invoices that exercise rules the samples miss and showed me the rows and policy lines. I chose the expected answers.
6. **Failure tests.** Fakes for the model and tools, so no quota is used.
7. **These docs and the diagram.**

## What I decided myself

- Later invoice only is the duplicate; the bank-change window is 0 to 30 days inclusive; citations are the failing lines plus PO, GRN and policy; the orchestrator is rule-based, not a model.
- No already-paid invoices as test cases; a blocked vendor lists the second problem as an extra reason; an unknown PO cites only records that exist; no vendor IDs in `must_cite`.
- I approved test cases T01 to T05 before any run, and said not to change an expected answer to make a case pass.
- A persistent per-minute 429 falls back to the template email (open to change; see README).

## What was checked

- Unit tests (125) run without the API. The assistant first wrote the failure tests against the unchanged code: 19 of 34 failed, which showed real gaps (raw tracebacks, wrong write order, a 429 that never clears crashing the run, backoff that slept for real in tests). They were fixed afterwards.
- It caught and corrected its own mistake in a test-case description (PO price and billed price swapped for INV-20813), after I pointed out the contradiction.
- `docs/graph.md` is generated from the compiled graph and a test fails if it drifts.
- The eval result (10 of 10, 7 Gemini calls) is from a real run.

## What I still need to check or do myself

- Read the code until I can explain every file; the policy rules in `app/specialists/` first.
- Run `check_setup.py` and confirm it says ALL SET (I have not seen that output in this session).
- Re-run the full eval with my own key after the latest changes.
