# Discovery: Dellivery NDR rescue pilot

## Users
- **Customer** whose COD delivery failed. Replies in English, Hinglish, Hindi or Tamil; some are angry.
- **NDR desk** (about 40 people, Gurugram), led by Fatima: handles what the agent cannot.
- **Ops head** (Ritu): wants rescues and cost per rescue.
- **Brands**: care about RTO cost and about promises made in their name.

## Today
The desk calls from a spreadsheet and reaches about 35% of customers, often after the courier has marked
the shipment for return. About 18% of COD shipments fail on the first attempt; each return costs Rs 150-200.

## Success metrics (4 weeks, pilot brands)
| Metric | Baseline | Target |
|---|---|---|
| RTO rate | 31% | below 24% |
| Re-attempt success | to be measured in week 1 | above 70% |
| Median time to resolve | to be measured in week 1 | under 2 h |
| Contacted within 30 min of failure | not measured | over 95% (our proposal) |
| Cost per rescued shipment | to be measured | at most Rs 10 |

## Scope
Chat outreach per failure reason; new slot, address correction with pincode check, switch to prepaid,
return confirmation; one reminder then desk; STOP opt-out; desk console with takeover and timeline.

## Not in scope
Discounts, refunds or free delivery; answering unrelated questions; voice calls; live WhatsApp Business
integration; courier routing; payment collection (the TMS sends the link).

## Key decision: rules before an LLM
Outcomes are few and writes are costly to get wrong. Rules are predictable, free, testable and keep
customer data off third-party services. The trade-off is weaker handling of unusual phrasing; those
cases go to the desk. Next step, if the miss rate is high: an LLM fallback on masked text only.

## Risks
| Risk | Mitigation |
|---|---|
| Double-booked re-attempt | Idempotency key per decision; retries reuse it |
| Wrong reschedule from a misread message | Customer confirms before any write; full timeline; takeover |
| TMS down | Backoff, rate limit; failed writes go to desk and are retried |
| Unserved or wrong pincode | Check the pincode endpoint before writing |
| Unwanted messages | STOP honoured at once; only one reminder |
| PII exposure | No third-party AI; logs masked; console behind a password |
| Someone else replies (family member) | Confirm step; return only after confirmation; desk review |

## Week 1 measurements
Contact rate, reply rate, share handed to desk and why, confirmation "no" rate (misread proxy),
failed writes, opt-out rate, re-attempt success by reason and language.
