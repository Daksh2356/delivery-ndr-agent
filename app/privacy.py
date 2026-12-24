"""PII masking. No customer data is sent to any third-party AI; this protects our own logs."""
import hashlib, re

def mask(text):
    text = re.sub(r"(?<!\d)(\+?91[\s-]?)?[6-9]\d{9}(?!\d)", "[phone]", str(text))
    text = re.sub(r"(?<!\d)\d{5,6}(?!\d)", "[pin]", text)
    return re.sub(r"(?i)(address|flat|house|plot|पता|முகவரி)\b.*", "[address]", text)

def mask_phone(p):
    return ("******" + str(p)[-4:]) if p else ""

def phone_hash(p):
    digits = re.sub(r"\D", "", str(p or ""))[-10:]
    return hashlib.sha256(digits.encode()).hexdigest() if len(digits) == 10 else ""
