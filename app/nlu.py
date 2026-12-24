"""Rule-based understanding for English, Hinglish, Hindi and Tamil. Zero cost, no data leaves the server."""
import re

def has(text, *patterns):
    return any(re.search(p, text) for p in patterns)

def language(text, current="en"):
    if re.search(r"[\u0B80-\u0BFF]", text):
        return "ta"
    if re.search(r"[\u0900-\u097F]", text):
        return "hi"
    t = text.lower()
    if has(t, r"\b(hai|hain|nahi|nahin|haan|karo|kal|parso|bhej|chahiye|mein|tha|kya|maine|aap|lunga|hoon|bhaiya|batao)\b"):
        return "hinglish"
    if current != "en" and (len(t.split()) < 3 or has(t, r"^\s*stop\W*$")):
        return current
    return "en"

def is_opt_out(t):
    return has(t, r"^\W*(please\s+)?stop(\s+(it|messaging.*|sending.*|these messages.*))?\W*$",
               r"\bunsubscribe\b", r"\bopt[\s-]?out\b", r"stop bhejna", r"(message|msg|sms)\w* (bhejna |karna )?(band|mat) ",
               r"(do not|don'?t) (message|text|contact) me", r"மெசேஜ் அனுப்பாதீர்கள்", r"(मैसेज|संदेश).*(बंद|मत भेज)")

def pincode_of(text):
    """Returns the pincode-like digit string the customer gave (may be invalid)."""
    m = re.search(r"(?i)(?:pin\s*code|pincode|\bpin|पिन\s*कोड|पिन|பின்கோடு|பின்)\D{0,8}?(\d{4,8})(?!\d)", text)
    if not m:
        m = re.search(r"(?<![\w-])(\d{5,7})(?!\w)", text)
    return m.group(1) if m else None

def address_of(text):
    body = re.sub(r"(?is)^.*?(it is(?=\s+\D*\d*,)|full address\s*:|address galat hai\.?|address is wrong\.?|number missing tha\.?|पता गलत है।?|முகவரி தவறு\.?)", "", text).strip()
    body = re.sub(r"(?i)^it is\s+", "", body)
    line, landmark = [], None
    for part in [p.strip(" .।") for p in body.split(",") if p.strip(" .।")]:
        m = (re.match(r"(?i)^(?:near|landmark|opp\.?|opposite|behind)\s*:?\s+(.+)$", part)
             or re.match(r"(?i)^(.+?)\s+(?:ke paas|ke pass|के पास|அருகில்|के सामने)$", part))
        if m:
            landmark = m.group(1).strip()
        elif re.search(r"(?i)pin|पिन|பின்", part) or re.fullmatch(r"\D{0,12}\d{4,8}\D{0,8}", part):
            continue
        else:
            line.append(part)
    line1 = ", ".join(line)
    looks_like_line = bool(re.search(r"\d|(?i:flat|house|plot|road|street|nagar|colony|sector|apartment|park)", line1))
    return (line1 if looks_like_line else None), landmark

def day_of(t):
    if has(t, r"day after( tomorrow)?", r"\bparso+n?\b", r"परसों", r"நாளை மறுநாள்", r"நாளான்னிக்கு"):
        return 2
    if has(t, r"\btomorrow\b", r"\btmrw?\b", r"\bkal\b", r"कल(?![\u0900-\u097F])", r"நாளை"):
        return 1
    if has(t, r"\btoday\b", r"\baaj\b", r"आज", r"இன்று"):
        return 0
    m = re.search(r"(\d+)\s*(days?|din|दिन|நாள்)", t)
    return int(m.group(1)) if m else None

def slot_of(t):
    if has(t, r"morning", r"\bsubah\b", r"सुबह", r"காலை"):
        return "morning"
    if has(t, r"after\s?noon", r"\bdop[ae]har\b", r"दोपहर", r"மதியம்"):
        return "afternoon"
    if has(t, r"evening", r"\bsh?aa?m\b", r"शाम", r"மாலை"):
        return "evening"
    return None

def parse(text):
    """Returns {intent, ...slots}. Safety intents are checked first."""
    t = text.lower().strip()
    if is_opt_out(t):
        return {"intent": "opt_out"}
    if has(t, r"discount", r"refund", r"cash ?back", r"coupon", r"free (delivery|shipping)", r"छूट", r"रिफंड", r"தள்ளுபடி", r"பணத்தைத் திருப்பி"):
        return {"intent": "no_promise"}
    if has(t, r"useless", r"idiot", r"stupid", r"worst", r"go to hell", r"fraud", r"bekaa?r", r"pagal", r"dimaa?g", r"बेकार", r"पागल", r"பயனற்ற", r"தொல்லை", r"wasting my time"):
        return {"intent": "abuse"}
    if has(t, r"cricket", r"\bmatch\b", r"\bscore\b", r"good phone", r"phone batao", r"weather", r"\bjoke\b", r"मैच", r"மேட்ச்"):
        return {"intent": "off_topic"}
    if has(t, r"never ordered", r"(did ?n.?t|not) order", r"order (hi )?nahi", r"\bcancel", r"don'?t want", r"do not want", r"not interested",
           r"\breturn (it|this|the)", r"nahi+n? chahiye", r"wapas", r"नहीं चाहिए", r"वापस", r"रद्द", r"ऑर्डर नहीं", r"ரத்து", r"வேண்டாம்", r"ஆர்டர் செய்யவில்லை"):
        return {"intent": "rto"}
    if has(t, r"pay online", r"online (pay|payment)", r"\bupi\b", r"prepaid", r"payment link", r"\bgpay\b", r"phonepe", r"paytm",
           r"ऑनलाइन", r"ஆன்லைன"):
        return {"intent": "prepaid"}
    pin = pincode_of(text)
    line1, landmark = address_of(text)
    day, slot = day_of(t), slot_of(t)
    if day is None and (pin or landmark or (line1 and has(t, r"address", r"flat", r"house", r"plot", r"पता", r"முகவரி", r"nagar", r"road", r"sector"))):
        only_pin = pin and len(text.split()) <= 5 and not landmark
        return {"intent": "address", "pincode": pin, "line1": None if only_pin else line1, "landmark": landmark}
    if day is not None or slot:
        return {"intent": "reattempt", "day_offset": day, "slot": slot}
    if has(t, r"^\W*(no\b|nahi|nope|wrong|galat)", r"^\W*(नहीं|गलत)", r"^\W*(இல்லை|தவறு)"):
        return {"intent": "no"}
    if has(t, r"\b(yes|yeah|yep|correct|confirm(ed)?|ok(ay)?|sure|haa+n?|han ji|sahi|theek|thik)\b", r"हाँ|हां|सही|ठीक", r"ஆம்|சரி|ஆமாம்"):
        return {"intent": "yes"}
    return {"intent": "unknown"}
