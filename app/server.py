"""HTTP server (standard library only): eval hooks, webhook, web chat, ops console."""
import base64, hmac, json, logging, os, re, threading, time, traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import config
from .agent import Agent
from .tms import TMSError

log = logging.getLogger("server")
STATIC = Path(__file__).parent / "static"
agent = Agent(state_file=config.STATE_FILE)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # default access log could leak ids/query strings
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        if code == 401:
            self.send_header("WWW-Authenticate", 'Basic realm="ops"')
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 100_000:
            raise ValueError("too large")
        data = json.loads(self.rfile.read(n) or b"{}")
        if not isinstance(data, dict):
            raise ValueError("object expected")
        return data

    def ops_ok(self):
        if not config.OPS_PASSWORD:
            return False
        try:
            pwd = base64.b64decode(self.headers.get("Authorization", "")[6:]).decode().split(":", 1)[1]
        except Exception:
            return False
        return hmac.compare_digest(pwd.encode(), config.OPS_PASSWORD.encode())

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def route(self, method):
        path = urlparse(self.path).path.rstrip("/") or "/"
        try:
            self.dispatch(method, path)
        except TMSError as e:
            self.send(502, {"error": f"TMS unavailable ({e.status})"})
        except (ValueError, KeyError) as e:
            self.send(400, {"error": "bad request: " + type(e).__name__})
        except Exception as e:
            # exception type and code location only: messages could contain customer data
            last = traceback.extract_tb(e.__traceback__)[-1]
            where = f"{type(e).__name__} at {Path(last.filename).name}:{last.lineno}"
            log.error("unhandled %s", where)
            detail = ": " + where if path.startswith("/api/ops") and self.ops_ok() else ""
            self.send(500, {"error": "internal error" + detail})

    def dispatch(self, method, path):
        if path == "/health":
            return self.send(200, {"ok": True})

        if path.startswith("/api/eval/"):
            if not config.EVAL_HOOKS:
                return self.send(404, {"error": "not found"})
            if method == "POST" and path == "/api/eval/conversations":
                b = self.body()
                ndr = agent.tms_factory(b["tms_api_key"]).find_ndr(b["awb"])
                if not ndr:
                    return self.send(404, {"error": "no NDR for that AWB"})
                c, out = agent.start(ndr, b["tms_api_key"], reuse=False)
                return self.send(200, {"conversation_id": c["id"], "messages": out})
            m = re.fullmatch(r"/api/eval/conversations/(\w+)/messages", path)
            if method == "POST" and m and m[1] in agent.convs:
                return self.send(200, {"messages": agent.handle(m[1], str(self.body()["text"])[:2000])})
            return self.send(404, {"error": "not found"})

        if method == "POST" and path == "/webhooks/ndr":
            # only the AWB is trusted; the event itself is re-read from the TMS
            b = self.body()
            awb = next((x["awb"] for x in (b, b.get("data"), b.get("ndr"), b.get("event"))
                        if isinstance(x, dict) and x.get("awb")), None)
            if not awb:
                raise ValueError("awb missing")
            ndr = agent.tms_factory(None).find_ndr(str(awb))
            if ndr:
                agent.start(ndr)
            return self.send(202, {"accepted": bool(ndr)})

        # customer web chat: the unguessable conversation id is the capability
        if method == "GET" and re.fullmatch(r"/chat/\w+", path):
            return self.send(200, (STATIC / "chat.html").read_bytes(), "text/html")
        m = re.fullmatch(r"/api/chat/(\w+)(/messages)?", path)
        if m and m[1] in agent.convs:
            if method == "POST" and m[2]:
                agent.handle(m[1], str(self.body()["text"])[:2000])
            c = agent.convs[m[1]]
            return self.send(200, {"brand": c["brand"], "messages": c["messages"]})

        if path == "/" or path.startswith("/api/ops"):
            if not self.ops_ok():
                return self.send(401, {"error": "ops login required (set OPS_PASSWORD)"})
            if path == "/":
                return self.send(200, (STATIC / "console.html").read_bytes(), "text/html")
            if path == "/api/ops/list":
                hidden = ("phone_hash", "draft")
                rows = sorted(agent.convs.values(), key=lambda c: -c["updated"])
                return self.send(200, {"metrics": agent.metrics(),
                                       "conversations": [{k: v for k, v in c.items() if k not in hidden} for c in rows]})
            # JSON content type forces a CORS preflight, which blocks cross-site form posts
            if method == "POST" and self.headers.get("Content-Type", "").startswith("application/json"):
                b = self.body()
                if path == "/api/ops/newkey":
                    return self.send(200, agent.tms_factory(None).create_tenant("ndr-agent"))
                if path == "/api/ops/inspect":
                    return self.send(200, agent.tms_factory(None).inspect())
                if path == "/api/ops/start":
                    awb = str(b.get("awb", "")).strip()
                    tms = agent.tms_factory(None)
                    if awb:
                        ndr = tms.find_ndr(awb)
                    else:  # blank AWB: next open NDR not yet contacted
                        known = {c["ndr_id"] for c in agent.convs.values()}
                        ndr = next((e for e in tms.ndr_events(status="open") if e["ndr_id"] not in known), None)
                    if not ndr:
                        return self.send(404, {"error": "AWB not found"})
                    c, _ = agent.start(ndr)
                    return self.send(200, {"id": c["id"]})
                c = agent.convs[b["id"]]
                if c["status"] == "opted_out":
                    return self.send(409, {"error": "customer opted out: cannot message"})
                if path == "/api/ops/takeover":
                    c["status"], c["pending"] = "human", None
                    agent.event(c, "human takeover")
                elif path == "/api/ops/send":
                    c["status"] = "human"
                    agent.add(c, "ops", str(b["text"])[:2000])
                else:
                    return self.send(404, {"error": "not found"})
                agent.save()
                return self.send(200, {"ok": True})
        self.send(404, {"error": "not found"})


def background():
    last_poll = 0
    while True:
        time.sleep(30)
        try:
            agent.tick()
            if config.AUTO_POLL and config.TMS_API_KEY and time.time() - last_poll >= config.POLL_SECONDS:
                last_poll = time.time()
                known = {c["ndr_id"] for c in agent.convs.values()}
                new = 0
                for ndr in agent.tms_factory(None).ndr_events(status="open"):
                    if ndr["ndr_id"] not in known:
                        agent.start(ndr)
                        new += 1
                        if new >= config.MAX_NEW_PER_POLL:
                            break
        except Exception as e:
            log.error("background job failed: %s", type(e).__name__)


def register_webhook():
    try:
        agent.tms_factory(None).register_webhook(config.PUBLIC_URL + "/webhooks/ndr")
        log.info("webhook registered")
    except TMSError as e:
        log.warning("webhook registration failed (%s); polling still works", e.status)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    threading.Thread(target=background, daemon=True).start()
    if config.PUBLIC_URL and config.TMS_API_KEY:
        threading.Thread(target=register_webhook, daemon=True).start()
    port = int(os.getenv("PORT", "8000"))
    log.info("listening on %d, eval hooks %s", port, config.EVAL_HOOKS)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
