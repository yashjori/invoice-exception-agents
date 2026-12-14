# Graph diagram

Generated from the compiled LangGraph graph by `docs/make_diagram.py`. Do not edit by hand.
Solid arrows are fixed edges; dotted arrows are conditional edges that follow the orchestrator's plan.

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	intake(intake)
	orchestrator(orchestrator)
	duplicate(duplicate)
	vendor_risk(vendor_risk)
	quantity(quantity)
	price(price)
	gst(gst)
	decide(decide)
	plan_followup(plan_followup)
	email_reader(email_reader)
	draft_vendor_email(draft_vendor_email)
	validate_result(validate_result)
	write_outputs(write_outputs)
	__end__([<p>__end__</p>]):::last
	__start__ --> intake;
	decide --> plan_followup;
	draft_vendor_email -.-> email_reader;
	draft_vendor_email -.-> validate_result;
	duplicate -.-> decide;
	duplicate -.-> gst;
	duplicate -.-> price;
	duplicate -.-> quantity;
	duplicate -.-> vendor_risk;
	email_reader -.-> draft_vendor_email;
	email_reader -.-> validate_result;
	gst -.-> decide;
	gst -.-> duplicate;
	gst -.-> price;
	gst -.-> quantity;
	gst -.-> vendor_risk;
	intake --> orchestrator;
	orchestrator -.-> decide;
	orchestrator -.-> duplicate;
	orchestrator -.-> gst;
	orchestrator -.-> price;
	orchestrator -.-> quantity;
	orchestrator -.-> vendor_risk;
	plan_followup -.-> draft_vendor_email;
	plan_followup -.-> email_reader;
	plan_followup -.-> validate_result;
	price -.-> decide;
	price -.-> duplicate;
	price -.-> gst;
	price -.-> quantity;
	price -.-> vendor_risk;
	quantity -.-> decide;
	quantity -.-> duplicate;
	quantity -.-> gst;
	quantity -.-> price;
	quantity -.-> vendor_risk;
	validate_result --> write_outputs;
	vendor_risk -.-> decide;
	vendor_risk -.-> duplicate;
	vendor_risk -.-> gst;
	vendor_risk -.-> price;
	vendor_risk -.-> quantity;
	write_outputs --> __end__;
	draft_vendor_email -.-> draft_vendor_email;
	duplicate -.-> duplicate;
	email_reader -.-> email_reader;
	gst -.-> gst;
	price -.-> price;
	quantity -.-> quantity;
	vendor_risk -.-> vendor_risk;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```
