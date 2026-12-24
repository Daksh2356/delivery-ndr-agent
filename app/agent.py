"""Conversation orchestrator: understand -> propose -> confirm -> write back -> log."""
import json, logging, os, threading, time, uuid
from datetime import datetime, timedelta, timezone

from . import config, nlu, privacy
from .replies import SLOTS, say
from .tms import TMS, TMSError

log = logging.getLogger("agent")
IST = timezone(timedelta(hours=5, minutes=30))
RESCUE = ("reattempt", "address_update", "prepaid")


def rejected(e):
    """A 4xx other than 429 will fail again, so it is not retried."""
    return isinstance(e.status, int) and 400 <= e.status < 500 and e.status != 429


class Agent:
    def __init__(self, tms_factory=TMS, state_file=None, now=lambda: datetime.now(IST)):
        self.tms_factory, self.now = tms_factory, now
        self.state_file = state_file
        self.lock = threading.RLock()
        self.convs, self.opted_out, self.keys, self.locks = {}, set(), {}, {}
        if state_file and os.path.exists(state_file):
            with open(state_file, encoding="utf-8") as f:
                data = json.load(f)
            self.convs, self.opted_out = data["convs"], set(data["opted_out"])

    # ---------- helpers ----------
    def save(self):
        if not self.state_file:
            return
        with self.lock:
            tmp = self.state_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"convs": self.convs, "opted_out": sorted(self.opted_out)}, f, ensure_ascii=False, default=str)
            os.replace(tmp, self.state_file)

    def tms(self, c):
        return self.tms_factory(self.keys.get(c["id"]))

    def event(self, c, what):
        c["timeline"].append({"at": self.now().isoformat(timespec="seconds"), "event": what})
        log.info("conv=%s awb=%s %s", c["id"][:8], c["awb"], privacy.mask(what))

    def add(self, c, who, text, out=None):
        c["messages"].append({"from": who, "text": text, "at": self.now().isoformat(timespec="seconds")})
        c["updated"] = time.time()
        if out is not None:
            out.append({"text": text})

    def reply(self, c, out, key, **kw):
        self.add(c, "agent", say(key, c["lang"], **kw), out)

    def conv_lock(self, cid):
        with self.lock:
            return self.locks.setdefault(cid, threading.Lock())

    # ---------- start ----------
    def start(self, ndr, api_key=None, reuse=True):
        with self.lock:
            if reuse:
                for c in self.convs.values():
                    if c["ndr_id"] == ndr["ndr_id"]:
                        if api_key:
                            self.keys[c["id"]] = api_key
                        return c, []
            cid = uuid.uuid4().hex
            cust = ndr.get("customer") or {}
            c = {"id": cid, "ndr_id": ndr["ndr_id"], "awb": ndr["awb"], "brand": ndr.get("brand", ""),
                 "reason": ndr.get("reason_code", "CUSTOMER_NOT_REACHABLE"), "amount": ndr.get("cod_amount", ""),
                 "lang": cust.get("preferred_language") or "en", "phone": privacy.mask_phone(cust.get("phone")),
                 "phone_hash": privacy.phone_hash(cust.get("phone")) or "awb:" + ndr["awb"], "address": ndr.get("address") or {},
                 "status": "contacted", "outcome": None, "pending": None, "draft": {}, "unknown": 0,
                 "reminded": False, "messages": [], "timeline": [], "created": time.time(), "updated": time.time(),
                 "resolved_at": None, "failed_write": None, "seq": 0}
            self.convs[cid] = c
            if api_key:
                self.keys[cid] = api_key
        out = []
        if c["phone_hash"] in self.opted_out:
            c["status"] = "opted_out"
            self.event(c, "not contacted: customer opted out")
        else:
            key = "open_" + c["reason"]
            from .replies import T
            self.reply(c, out, key if key in T else "open_CUSTOMER_NOT_REACHABLE", brand=c["brand"], amount=c["amount"])
            self.event(c, "contacted: " + c["reason"])
        self.save()
        return c, out

    # ---------- incoming customer message ----------
    def handle(self, cid, text):
        c = self.convs[cid]
        with self.conv_lock(cid):
            out = []
            self.add(c, "customer", text)
            if c["status"] == "opted_out" or c["phone_hash"] in self.opted_out:
                self.save()
                return out
            lang = nlu.language(text, c["lang"])
            if lang in config.brand(c["brand"])["languages"]:
                c["lang"] = lang
            p = nlu.parse(text)
            if p["intent"] == "opt_out":
                self.opt_out(c, out)
            elif c["status"] != "human":
                self.step(c, p, out)
            self.save()
            return out

    def opt_out(self, c, out):
        self.opted_out.add(c["phone_hash"])
        c["status"], c["outcome"], c["pending"], c["failed_write"] = "opted_out", "opt_out", None, None
        try:
            self.tms(c).write("opt_out", c, {})
            self.event(c, "opted out (recorded in TMS)")
        except TMSError as e:
            c["failed_write"] = ["opt_out", {}]
            self.event(c, f"opted out locally; TMS write failed ({e.status}), will retry")
        self.reply(c, out, "opted_out")

    def step(self, c, p, out):
        intent = p["intent"]
        if intent == "no_promise":
            self.event(c, "asked for discount/refund: declined")
            return self.reply(c, out, "no_promise")
        if intent == "abuse":
            c["status"], c["pending"] = "needs_ops", None
            self.event(c, "closed politely")
            return self.reply(c, out, "close_politely")
        if intent == "off_topic":
            return self.reply(c, out, "redirect")
        if intent == "yes" and c["pending"]:
            return self.commit(c, out)
        if intent == "no" and c["pending"]:
            c["pending"], c["draft"] = None, {}
            return self.reply(c, out, "clarify")
        if intent in ("rto", "prepaid"):
            return self.propose(c, intent, {}, out)
        if intent == "address":
            return self.address(c, p, out)
        if intent == "reattempt":
            return self.reattempt(c, p, out)
        c["unknown"] += 1
        if c["unknown"] >= 3:
            c["status"] = "needs_ops"
            self.event(c, "handed to ops: could not understand")
            return self.reply(c, out, "to_ops")
        self.reply(c, out, "clarify")

    def address(self, c, p, out):
        d = c["draft"]
        for k in ("line1", "landmark", "pincode"):
            if p.get(k):
                d[k] = p[k]
        c["pending"] = None
        pin = d.get("pincode")
        info = None
        if pin and len(pin) == 6 and pin[0] != "0":
            info = self.tms(c).pincode(pin)
        if pin and (len(pin) != 6 or pin[0] == "0" or info is False):
            d.pop("pincode")
            self.event(c, "rejected pincode")
            return self.reply(c, out, "bad_pincode")
        if not d.get("line1"):
            # landmark-only fix keeps the street already on file
            if d.get("landmark") and c["address"].get("line1"):
                d["line1"] = c["address"]["line1"]
            else:
                return self.reply(c, out, "need_line1")
        if not d.get("pincode"):
            return self.reply(c, out, "need_pincode")
        payload = {k: d[k] for k in ("line1", "landmark", "pincode") if d.get(k)}
        payload["city"] = (info or {}).get("city") or c["address"].get("city", "")
        self.propose(c, "address_update", payload, out)

    def reattempt(self, c, p, out):
        d = c["draft"]
        if p.get("day_offset") is not None:
            d["day_offset"] = p["day_offset"]
        if p.get("slot"):
            d["slot"] = p["slot"]
        c["pending"] = None
        if d.get("day_offset") is None:
            return self.reply(c, out, "need_day")
        date = self.now().date() + timedelta(days=d["day_offset"])
        if d["day_offset"] > 3 or date.weekday() == 6:
            d.pop("day_offset")
            return self.reply(c, out, "need_day")
        if not d.get("slot"):
            return self.reply(c, out, "need_slot")
        self.propose(c, "reattempt", {"date": date.isoformat(), "slot": d["slot"]}, out)

    def propose(self, c, action, payload, out):
        if action not in config.brand(c["brand"])["allowed_actions"]:
            c["status"] = "needs_ops"
            self.event(c, f"{action} not allowed for brand: handed to ops")
            return self.reply(c, out, "to_ops")
        c["pending"], c["status"] = [action, payload], "in_progress"
        lang = c["lang"]
        kw = {}
        if action == "reattempt":
            kw = {"date": payload["date"], "slot": SLOTS[payload["slot"]][["en", "hinglish", "hi", "ta"].index(lang)]}
        elif action == "address_update":
            kw = {"address": ", ".join(payload[k] for k in ("line1", "landmark", "pincode") if payload.get(k))}
        self.reply(c, out, "confirm_" + action, **kw)

    def commit(self, c, out):
        action, payload = c["pending"]
        try:
            self.tms(c).write(action, c, payload)
        except TMSError as e:
            self.event(c, f"TMS write {action} failed ({e.status})")
            if rejected(e) and action == "address_update":
                c["pending"] = None
                c["draft"].pop("pincode", None)
                return self.reply(c, out, "bad_pincode")
            c["pending"], c["status"] = None, "needs_ops"
            c["failed_write"] = None if rejected(e) else [action, payload]
            return self.reply(c, out, "to_ops")
        self.resolve(c, action, payload)
        self.reply(c, out, "done_" + action)

    def resolve(self, c, action, payload):
        c["pending"], c["draft"], c["failed_write"] = None, {}, None
        c["seq"] = c.get("seq", 0) + 1
        c["status"], c["outcome"], c["resolved_at"] = "resolved", action, time.time()
        detail = f" {payload['date']} {payload['slot']}" if action == "reattempt" else ""
        self.event(c, {"reattempt": "re-attempt scheduled", "address_update": "address updated",
                       "rto": "RTO confirmed", "prepaid": "switched to prepaid"}[action] + detail)

    # ---------- background ----------
    def tick(self):
        """One reminder, then ops. Also retries failed writes with the same idempotency key."""
        for c in list(self.convs.values()):
            with self.conv_lock(c["id"]):
                if c.get("failed_write"):
                    action, payload = c["failed_write"]
                    try:
                        self.tms(c).write(action, c, payload)
                        if action == "opt_out":
                            c["failed_write"] = None
                        else:
                            self.resolve(c, action, payload)
                    except TMSError as e:
                        if rejected(e):
                            c["failed_write"] = None
                            self.event(c, f"TMS rejected {action} ({e.status}): desk to handle")
                silent = c["status"] == "contacted" and not any(m["from"] == "customer" for m in c["messages"])
                if silent and c["phone_hash"] not in self.opted_out and time.time() - c["updated"] > config.REMIND_AFTER_MIN * 60:
                    if not c["reminded"]:
                        c["reminded"] = True
                        self.reply(c, [], "reminder", brand=c["brand"])
                        self.event(c, "reminder sent")
                    else:
                        c["status"] = "needs_ops"
                        self.event(c, "no reply: handed to ops")
        self.save()

    def metrics(self):
        all_ = [c for c in self.convs.values() if c["messages"]]
        done = [c for c in all_ if c["resolved_at"]]
        times = sorted(c["resolved_at"] - c["created"] for c in done)
        rescued = sum(c["outcome"] in RESCUE for c in done)
        return {"contacted": len(all_), "resolved": len(done),
                "rescued_pct": round(100 * rescued / len(all_), 1) if all_ else 0,
                "median_minutes_to_resolve": round(times[len(times) // 2] / 60, 1) if times else 0}
