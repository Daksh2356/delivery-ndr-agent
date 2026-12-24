import json, threading, unittest, urllib.request
from datetime import datetime
from http.server import ThreadingHTTPServer

from app import config, nlu, server
from app.agent import Agent, IST
from app.tms import RateLimiter, idempotency_key, normalise, rows_of, shape
from .mock_tms import MockTMS

def ndr(i=1):
    return {"ndr_id": f"N{i}", "awb": f"A{i}", "brand": "boAt", "reason_code": "CUSTOMER_NOT_REACHABLE",
            "customer": {"phone": "9000000001"}, "address": {}}

def make(now=datetime(2026, 12, 24, 10, tzinfo=IST), **kw):
    tms = MockTMS([ndr(i) for i in range(1, 121)], **kw)
    return tms, Agent(tms_factory=lambda k: tms, now=lambda: now)

class Core(unittest.TestCase):
    def test_lost_responses_never_double_book(self):
        for seed in range(30):
            tms, a = make(seed=seed, p_fail=0.2, p_lost=0.5)
            c, _ = a.start(ndr())
            a.handle(c["id"], "tomorrow evening")
            a.handle(c["id"], "yes")
            a.tick()
            a.handle(c["id"], "yes")
            self.assertLessEqual(len(tms.writes), 1)

    def test_pagination(self):
        self.assertEqual(len(list(make(p_fail=0)[0].ndr_events())), 120)

    def test_stop_is_permanent(self):
        tms, a = make()
        c, _ = a.start(ndr(1))
        self.assertEqual(len(a.handle(c["id"], "STOP")), 1)
        self.assertEqual(a.handle(c["id"], "tomorrow evening"), [])
        self.assertEqual(a.start(ndr(2))[1], [])

    def test_no_sunday(self):
        tms, a = make()  # Thursday + 3 = Sunday
        c, _ = a.start(ndr())
        a.handle(c["id"], "3 days later evening")
        self.assertIsNone(c["pending"])

    def test_unserved_pincode_rejected(self):
        tms, a = make(p_fail=0)
        c, _ = a.start(ndr())
        a.handle(c["id"], "Address is wrong. It is House 4, MG Road, near park, pincode 999999")
        self.assertIsNone(c["pending"])

    def test_request_bodies_match_docs(self):
        tms, a = make(p_fail=0, p_lost=0)
        c, _ = a.start({**ndr(), "address": {"city": "Pune"}})
        a.handle(c["id"], "Address is wrong. It is House 4, MG Road, near park, pincode 411001")
        a.handle(c["id"], "yes")
        self.assertEqual(tms.writes[0], ("/v1/shipments/A1/address",
                         {"line1": "House 4, MG Road", "landmark": "park", "city": "Pune", "pincode": "411001"}))

    def test_changing_back_to_an_earlier_slot_still_writes(self):
        tms, a = make(p_fail=0, p_lost=0)
        c, _ = a.start(ndr())
        for slot in ("evening", "morning", "evening"):
            a.handle(c["id"], "tomorrow " + slot)
            a.handle(c["id"], "yes")
        self.assertEqual([w[1]["slot"] for w in tms.writes], ["evening", "morning", "evening"])

    def test_unexpected_ndr_shapes(self):
        res = {"statuses": ["open"], "data": {"items": [{"id": 7, "reason_code": None, "brand": {"name": "Plum"},
               "shipment": {"awb": "X1", "customer": {"mobile": "9000000002"}, "address": "12 MG Road"}}]}}
        n = normalise(rows_of(res)[0])
        self.assertEqual((n["awb"], n["brand"], n["address"]["line1"]), ("X1", "Plum", "12 MG Road"))
        tms, a = make(p_fail=0)
        self.assertTrue(a.start(n)[1])
        self.assertNotIn("9000000002", json.dumps(shape(res)))

    def test_missing_phone_opt_out_stays_local(self):
        tms, a = make(p_fail=0, p_lost=0)
        c, _ = a.start({**ndr(1), "customer": {}})
        a.handle(c["id"], "STOP")
        self.assertTrue(a.start({**ndr(2), "customer": {}})[1])

    def test_tricky_phrases(self):
        self.assertEqual(nlu.parse("please stop wasting my time")["intent"], "abuse")
        self.assertEqual(nlu.parse("stop")["intent"], "opt_out")
        self.assertEqual(nlu.parse("Sorry phone band tha. kal shaam ko bhej do")["intent"], "reattempt")

    def test_rate_limiter_and_keys(self):
        r = RateLimiter(2, 0.2)
        for _ in range(3):
            r.wait()
        self.assertEqual(len(r.calls), 1)
        self.assertEqual(idempotency_key("n", "rto", {}), idempotency_key("n", "rto", {}))

class Http(unittest.TestCase):
    def test_eval_hooks_and_ops_auth(self):
        tms, server.agent = make()
        config.EVAL_HOOKS, config.OPS_PASSWORD = True, "pw"
        s = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        def post(path, body):
            req = urllib.request.Request(f"http://127.0.0.1:{s.server_port}{path}", json.dumps(body).encode(),
                                         {"Content-Type": "application/json"})
            return json.load(opener.open(req))
        try:
            d = post("/api/eval/conversations", {"awb": "A70", "tms_api_key": "k"})
            self.assertTrue(d["messages"][0]["text"])
            url = f"/api/eval/conversations/{d['conversation_id']}/messages"
            post(url, {"text": "parso subah"})
            post(url, {"text": "haan sahi hai"})
            self.assertEqual(len(tms.writes), 1)
            auth = {"Content-Type": "application/json", "Authorization": "Basic b3BzOnB3"}
            req = urllib.request.Request(f"http://127.0.0.1:{s.server_port}/api/ops/start", b'{"awb":""}', auth)
            self.assertTrue(json.load(opener.open(req))["id"])
            with self.assertRaises(urllib.error.HTTPError):
                opener.open(f"http://127.0.0.1:{s.server_port}/api/ops/list")
        finally:
            s.shutdown()

if __name__ == "__main__":
    unittest.main()
