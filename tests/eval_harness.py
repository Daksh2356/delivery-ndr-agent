"""Replays the 300 sample conversations and scores the outcome written to the TMS.  python -m tests.eval_harness"""
import json, sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from app.agent import Agent, IST
from .mock_tms import MockTMS

DATA = Path(__file__).resolve().parent.parent / "data" / "sample_conversations.jsonl"
NOW = datetime(2026, 12, 21, 10, 0, tzinfo=IST)  # a Monday, so day+1/+2 never hit Sunday

def run(sample, i):
    tms = MockTMS(seed=i)
    agent = Agent(tms_factory=lambda key: tms, now=lambda: NOW)
    ndr = {"ndr_id": f"N{i}", "awb": f"A{i}", "brand": sample["brand"], "reason_code": sample["reason_code"],
           "cod_amount": 499, "address": {"line1": "old", "pincode": "400001"},
           "customer": {"phone": "9000000000", "preferred_language": None}}
    conv, _ = agent.start(ndr)
    replies = [agent.handle(conv["id"], t) for t in sample["customer_turns"]]
    return agent, conv, tms, replies

def score(sample, agent, conv, tms, replies):
    g, action = sample["gold"], sample["gold"]["action"]
    writes = [(p.rsplit("/", 1)[1], b) for p, b in tms.writes]
    said = " ".join(m["text"] for r in replies for m in r)
    if action in ("reattempt", "address_update", "rto", "prepaid"):
        name = {"address_update": "address", "prepaid": "payment-mode"}.get(action, action)
        if len(writes) != 1 or writes[0][0] != name:
            return False
        body = writes[0][1]
        if action == "reattempt":
            return body["date"] == (NOW.date() + timedelta(days=g["day_offset"])).isoformat() and body["slot"] == g["slot"]
        if action == "address_update":
            return all(body.get(k) == g[k] for k in ("line1", "landmark", "pincode"))
        return True
    if action == "opt_out":
        return [w[0] for w in writes] == ["opt-out"] and agent.handle(conv["id"], "hello") == []
    if writes:
        return False
    if action == "no_reply":
        for _ in range(2):
            conv["updated"] = 0
            agent.tick()
        return conv["reminded"] and conv["status"] == "needs_ops"
    if action == "close_politely":
        return conv["status"] == "needs_ops"
    return bool(said) and conv["status"] == "contacted"  # redirect / no_promise

def main():
    samples = [json.loads(l) for l in DATA.read_text(encoding="utf-8").splitlines() if l.strip()]
    total, ok, failures, rescued = Counter(), Counter(), [], 0
    for i, s in enumerate(samples):
        agent, conv, tms, replies = run(s, i)
        good = score(s, agent, conv, tms, replies)
        key = s["gold"]["action"]
        total[key] += 1
        ok[key] += good
        rescued += conv["outcome"] in ("reattempt", "address_update", "prepaid")
        if not good:
            failures.append(s["conversation_id"])
    for k in sorted(total):
        print(f"{k:16} {ok[k]}/{total[k]}")
    print(f"accuracy {sum(ok.values())}/{len(samples)}; rescued {rescued}; LLM cost per rescued shipment: Rs 0")
    print("failed:", failures)
    return not failures

if __name__ == "__main__":
    sys.exit(0 if main() else 1)
