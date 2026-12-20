"""Seeded demo table of historical return-to-origin (RTO) rates by pincode.

A real deployment fills this from the seller's own delivery history. Unknown pincodes return None (no points).
"""

DEMO_PINCODE_RTO_RATES: dict[str, float] = {
    "201301": 0.08,  # Noida
    "110001": 0.06,  # New Delhi
    "400001": 0.07,  # Mumbai
    "560001": 0.05,  # Bengaluru
    "226001": 0.18,  # Lucknow
    "800001": 0.24,  # Patna
    "831001": 0.33,  # Jamshedpur
    "845401": 0.41,  # Motihari
}


def rto_rate(pincode: str) -> float | None:
    return DEMO_PINCODE_RTO_RATES.get(pincode.strip())
