# Dellivery NDR rescue agent

Reaches customers whose cash-on-delivery delivery failed, fixes the problem in chat
(English, Hinglish, Hindi, Tamil), writes the outcome to the TMS and shows the desk everything.
Python standard library only. No LLM, so no customer data leaves the server and AI cost is Rs 0.

## Run
    EVAL_HOOKS=true OPS_PASSWORD=change-me TMS_API_KEY=your-key python -m app.server

- `/` ops console (any username, password = `OPS_PASSWORD`); it can create a sandbox key and start a chat for the next open NDR
- `/chat/{id}` customer web chat (link shown in the console)
- `POST /api/eval/conversations`, `POST /api/eval/conversations/{id}/messages` (need `EVAL_HOOKS=true`)
- `POST /webhooks/ndr` with `{"awb"}`; set `AUTO_POLL=true` to also poll

Set `PUBLIC_URL` (automatic on Render) with `TMS_API_KEY` to register the webhook at start.

Deploy: Render, "New > Blueprint", pick this repo (`render.yaml`).

## Test
    python -m unittest tests.test_core
    python -m tests.eval_harness

## Design
`app/tms.py` rate limit (30/min per key), backoff, pagination, idempotency keys ·
`app/nlu.py` rules for four languages · `app/agent.py` propose, confirm, write, log ·
`app/server.py` HTTP · `brands.json` per-brand allowed actions and languages.

Write safety: the `Idempotency-Key` is a hash of NDR id, action, request body and write count, so every retry of the same
decision (including after a lost response) is deduplicated by the TMS. A failed write is never reported
to the customer as done; it goes to the desk and is retried with the same key.

## Evaluation
300/300 on the sample conversations against a mock TMS. The rules were written from these samples,
so this is a regression check, not an estimate of accuracy on unseen phrasing.

## Known limits
- Endpoints and request bodies follow the sandbox docs. Response field names are undocumented and
  have not yet been checked against the live sandbox.
- Rule-based understanding will miss unusual phrasing; after repeated misses it hands to the desk.
- State is one JSON file in one process. Free hosting loses it on restart, including the opt-out list
  (the TMS opt-out call is the durable record, but it is not re-read at startup).
- Free hosting sleeps when idle, which delays reminders and polling.
- No outbound voice call, no per-brand tone.
