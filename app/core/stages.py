"""Order stages and the only transitions allowed between them.

The stage is mirrored on the Kipps Contact as the custom field `order_stage`.
"""

from enum import StrEnum


class Stage(StrEnum):
    PLACED = "placed"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    ADDRESS_FIXED = "address_fixed"
    CONFIRMED = "confirmed"
    PREPAID = "prepaid"
    ON_HOLD = "on_hold"
    CANCELLED = "cancelled"
    SHIPPED = "shipped"
    OUT_FOR_DELIVERY = "out_for_delivery"
    DELIVERY_FAILED = "delivery_failed"
    RESCUE_SCHEDULED = "rescue_scheduled"
    DELIVERED = "delivered"
    RETURNED = "returned"
    NEEDS_HUMAN = "needs_human"


S = Stage

ALLOWED: dict[Stage, frozenset[Stage]] = {
    S.PLACED: frozenset({S.AWAITING_CONFIRMATION, S.CONFIRMED, S.CANCELLED}),  # CONFIRMED: prepaid orders
    S.AWAITING_CONFIRMATION: frozenset(
        {S.CONFIRMED, S.ADDRESS_FIXED, S.CANCELLED, S.ON_HOLD, S.SHIPPED, S.NEEDS_HUMAN}
    ),
    S.ADDRESS_FIXED: frozenset({S.CONFIRMED, S.CANCELLED, S.NEEDS_HUMAN}),
    S.CONFIRMED: frozenset({S.PREPAID, S.SHIPPED, S.CANCELLED, S.NEEDS_HUMAN}),
    S.PREPAID: frozenset({S.SHIPPED, S.NEEDS_HUMAN}),
    S.ON_HOLD: frozenset({S.CONFIRMED, S.CANCELLED, S.NEEDS_HUMAN}),
    S.SHIPPED: frozenset({S.OUT_FOR_DELIVERY, S.DELIVERED, S.DELIVERY_FAILED}),
    S.OUT_FOR_DELIVERY: frozenset({S.DELIVERED, S.DELIVERY_FAILED}),
    S.DELIVERY_FAILED: frozenset({S.RESCUE_SCHEDULED, S.OUT_FOR_DELIVERY, S.RETURNED, S.NEEDS_HUMAN}),
    S.RESCUE_SCHEDULED: frozenset({S.OUT_FOR_DELIVERY, S.DELIVERED, S.DELIVERY_FAILED, S.NEEDS_HUMAN}),
    S.NEEDS_HUMAN: frozenset(
        {S.CONFIRMED, S.ADDRESS_FIXED, S.CANCELLED, S.ON_HOLD, S.SHIPPED, S.RESCUE_SCHEDULED, S.RETURNED}
    ),
    S.CANCELLED: frozenset(),
    S.DELIVERED: frozenset(),
    S.RETURNED: frozenset(),
}

TERMINAL = frozenset(stage for stage, nexts in ALLOWED.items() if not nexts)


class IllegalTransitionError(ValueError):
    def __init__(self, current: Stage, target: Stage) -> None:
        super().__init__(f"illegal stage change {current} -> {target}")
        self.current = current
        self.target = target


def can_move(current: Stage, target: Stage) -> bool:
    return target in ALLOWED[current]


def check_transition(current: Stage, target: Stage) -> Stage:
    """Return target if the move is allowed, else raise IllegalTransitionError."""
    if not can_move(current, target):
        raise IllegalTransitionError(current, target)
    return target
