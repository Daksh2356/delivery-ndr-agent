"""In-memory stand-in for the TMS: random 500s and lost responses after successful writes.
Paths follow the sandbox docs; response field names are not documented and are assumed."""
import random
from app.tms import TMS, TMSError

class MockTMS(TMS):
    def __init__(self, events=(), seed=1, p_fail=0.15, p_lost=0.15):
        super().__init__(api_key="mock", base="http://mock", retries=8, backoff=0)
        self.events, self.rng = list(events), random.Random(seed)
        self.p_fail, self.p_lost = p_fail, p_lost
        self.writes, self.seen = [], set()

    def request(self, method, path, body=None, params=None, idem=None):
        for _ in range(self.retries):
            if self.rng.random() < self.p_fail:
                continue
            if method == "GET" and "/pincodes/" in path:
                return {"serviceable": not path.endswith("999999")}
            if method == "GET":
                p = params.get("page", 1)
                rows = [e for e in self.events if params.get("awb") in (None, e["awb"])]
                return {"data": rows[(p - 1) * 50:p * 50], "next_page": p + 1 if p * 50 < len(rows) else None}
            if idem not in self.seen:  # server-side dedupe
                self.seen.add(idem)
                self.writes.append((path, body))
            if self.rng.random() < self.p_lost:
                continue
            return {"ok": True}
        raise TMSError(500)
