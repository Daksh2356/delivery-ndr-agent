"""TMS client: rate limit (30/min per key), retries with backoff, pagination, idempotent writes.

Paths and request bodies follow the sandbox docs.
"""
import hashlib, json, logging, random, threading, time, urllib.error, urllib.parse, urllib.request
from collections import deque

from . import config

log = logging.getLogger("tms")

PATHS = {
    "ndr": "/v1/ndr",
    "reattempt": "/v1/shipments/{awb}/reattempt",
    "address_update": "/v1/shipments/{awb}/address",
    "prepaid": "/v1/shipments/{awb}/payment-mode",
    "rto": "/v1/shipments/{awb}/rto",
    "opt_out": "/v1/shipments/{awb}/opt-out",
    "pincode": "/v1/pincodes/{pincode}",
    "webhooks": "/v1/webhooks",
}


class TMSError(Exception):
    def __init__(self, status, body=""):
        super().__init__(f"TMS error {status}")
        self.status, self.body = status, body


class RateLimiter:
    """Sliding window: at most `limit` calls in any `window` seconds."""
    def __init__(self, limit=30, window=60.0):
        self.limit, self.window = limit, window
        self.calls, self.lock = deque(), threading.Lock()

    def wait(self):
        while True:
            with self.lock:
                now = time.monotonic()
                while self.calls and now - self.calls[0] >= self.window:
                    self.calls.popleft()
                if len(self.calls) < self.limit:
                    self.calls.append(now)
                    return
                delay = self.window - (now - self.calls[0])
            time.sleep(max(delay, 0.05))


_limiters = {}
_limiters_lock = threading.Lock()


def limiter_for(key):
    with _limiters_lock:
        return _limiters.setdefault(key, RateLimiter())


def idempotency_key(ndr_id, action, body, seq=0):
    """Same decision -> same key, so a retry after a lost response cannot double-book.
    `seq` counts earlier successful writes, so changing back to a previous choice still applies."""
    raw = json.dumps([ndr_id, action, body, seq], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def request_body(action, payload):
    if action == "prepaid":
        return {"mode": "prepaid"}
    if action == "rto":
        return {"reason": payload.get("reason", "Customer confirmed return on chat")}
    if action == "reattempt":
        return {"date": payload["date"], "slot": payload["slot"], "note": "Confirmed by customer on chat"}
    if action == "address_update":
        return {k: payload.get(k, "") for k in ("line1", "landmark", "city", "pincode")}
    return {}


def rows_of(res):
    """NDR list from a response, whatever the wrapper key is called."""
    if isinstance(res, list):
        return res
    if "awb" in res:
        return [res]
    for value in res.values():
        if isinstance(value, list):
            return value
        if isinstance(value, dict) and "awb" in value:
            return [value]
    return []


class TMS:
    def __init__(self, api_key=None, base=None, retries=5, backoff=0.5):
        self.key = api_key or config.TMS_API_KEY
        self.base = base or config.TMS_BASE_URL
        self.retries, self.backoff = retries, backoff

    def request(self, method, path, body=None, params=None, idem=None):
        url = self.base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.key:
            headers[AUTH_HEADER] = AUTH_PREFIX + self.key
        if idem:
            headers["Idempotency-Key"] = idem
        data = json.dumps(body).encode() if body is not None else None
        for attempt in range(self.retries):
            limiter_for(self.key).wait()
            wait = self.backoff * 2 ** attempt + random.random() * self.backoff
            try:
                req = urllib.request.Request(url, data=data, headers=headers, method=method)
                with urllib.request.urlopen(req, timeout=15) as res:
                    text = res.read().decode() or "{}"
                    return json.loads(text)
            except urllib.error.HTTPError as e:
                if e.code != 429 and e.code < 500:
                    raise TMSError(e.code, e.read().decode(errors="replace")[:500])
                if e.code == 429:
                    wait = max(wait, float(e.headers.get("Retry-After") or 2))
                status = e.code
            except (urllib.error.URLError, OSError, ValueError) as e:
                status = type(e).__name__
            log.warning("TMS %s %s failed (%s), attempt %d", method, path.split("?")[0], status, attempt + 1)
            if attempt < self.retries - 1:
                time.sleep(wait)
        raise TMSError(status)

    def ndr_events(self, status=None):
        """Yield every NDR event, 50 per page, until next_page is null."""
        page = 1
        while page:
            params = {"page": page, "per_page": 50}
            if status:
                params["status"] = status
            res = self.request("GET", PATHS["ndr"], params=params)
            rows = rows_of(res)
            yield from rows
            if isinstance(res, dict) and "next_page" in res:
                nxt = res["next_page"]
                page = (page + 1 if not str(nxt).isdigit() else int(nxt)) if nxt else None
            else:
                page = page + 1 if len(rows) == 50 else None

    def find_ndr(self, awb):
        try:
            res = self.request("GET", PATHS["ndr"], params={"awb": awb})
        except TMSError as e:
            if e.status == 404:
                return None
            raise
        return next((e for e in rows_of(res) if e.get("awb") == awb), None)

    def pincode(self, pincode):
        """Details if serviceable, False if not, None if the TMS could not say."""
        try:
            res = self.request("GET", PATHS["pincode"].format(pincode=pincode))
        except TMSError as e:
            return False if e.status in (400, 404, 422) else None
        return res if res.get("serviceable", True) else False

    def write(self, action, ndr, payload):
        path = PATHS[action].format(awb=urllib.parse.quote(ndr["awb"]))
        body = request_body(action, payload)
        key = idempotency_key(ndr["ndr_id"], action, body, ndr.get("seq", 0))
        return self.request("POST", path, body=body, idem=key)

    def create_tenant(self, name):
        """Sandbox only: returns a new API key."""
        self.key = ""  # this call needs no auth
        return self.request("POST", "/v1/sandbox/tenants", body={"name": name})

    def register_webhook(self, url):
        return self.request("POST", PATHS["webhooks"], body={"url": url},
                            idem=hashlib.sha256(url.encode()).hexdigest())
