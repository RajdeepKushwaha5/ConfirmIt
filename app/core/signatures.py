"""Webhook signature checks (constant-time).

- Shopify: header X-Shopify-Hmac-SHA256 = base64(HMAC-SHA256(secret, raw body)).
- Razorpay and our courier simulator: hex(HMAC-SHA256(secret, raw body)).
"""

import base64
import hashlib
import hmac


def _digest(secret: str, body: bytes) -> bytes:
    return hmac.new(secret.encode(), body, hashlib.sha256).digest()


def sign_base64(secret: str, body: bytes) -> str:
    return base64.b64encode(_digest(secret, body)).decode()


def sign_hex(secret: str, body: bytes) -> str:
    return _digest(secret, body).hex()


def verify_base64(secret: str, body: bytes, header: str | None) -> bool:
    if not secret or not header:
        return False
    return hmac.compare_digest(sign_base64(secret, body), header.strip())


def verify_hex(secret: str, body: bytes, header: str | None) -> bool:
    if not secret or not header:
        return False
    return hmac.compare_digest(sign_hex(secret, body), header.strip().lower())
