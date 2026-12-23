"""Add a sample order history so the dashboard is not empty in a demo.

    uv run python -m scripts.seed_history

Every sample order goes through the real code (risk scoring, buyer actions, courier events, the deadline rule), but
its Kipps jobs are marked done instead of run, so nothing is ever sent. Sample orders are easy to tell apart: their
ids start with DEMO- and their phones are +91 90000 xxxxx. Running it again adds nothing.
"""

from datetime import date, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import init_db, make_engine, make_session_factory
from app.models import Job, Order
from app.services.actions import apply_action
from app.services.courier import apply_courier_event
from app.services.deadline import run_confirm_deadline
from app.services.orders import NewOrder, create_order

PREFIX = "DEMO-"
NAMES = ("Priya", "Rahul", "Sunita", "Amit", "Neha", "Vikram", "Pooja", "Arjun", "Kavita", "Ravi")
ITEMS = (("1 x Cotton Kurta (M)", 799), ("2 x Printed Saree", 1899), ("1 x Silk Dupatta", 649),
         ("1 x Men's Kurta Set", 1299), ("3 x Cotton Leggings", 597), ("1 x Lehenga", 6499))
GOOD_ADDRESS = "Flat {n}, Green Park Society, Sector 21, Noida"
STORIES = (  # (what happens to the order, how many orders)
    ("delivered", 10), ("cancelled", 4), ("address", 2), ("on_hold", 4),
    ("rescued", 3), ("rescued_delivered", 3), ("dispute", 2),
)


def _new(i: int, story: str) -> NewOrder:
    item, amount = ITEMS[5] if story == "on_hold" else ITEMS[i % 5]
    risky = story in ("on_hold", "cancelled")
    return NewOrder(
        order_id=f"{PREFIX}{1001 + i}", phone=f"90000{10000 + i}", first_name=NAMES[i % len(NAMES)],
        items_summary=item, amount=amount,
        address="near temple" if risky else GOOD_ADDRESS.format(n=10 + i),
        pincode="845401" if risky else "201301", language="hi" if i % 3 == 0 else "en", payment="cod", consent=True,
    )


def _play(session: Session, settings: Settings, order: Order, story: str, i: int) -> None:
    def say(action: str, **data: str) -> None:
        apply_action(session, order, action, data, "customer")

    def courier(event: str, reason: str = "") -> None:
        apply_courier_event(session, settings, order.order_id, event, reason=reason,
                            event_id=f"{order.order_id}-{event}-{order.ndr_attempt}")

    if story == "cancelled":
        say("cancel", reason="ordered by mistake")
        return
    if story == "on_hold":
        order.risk_band = "high"
        run_confirm_deadline(session, order)
        return
    if story == "address":
        say("change_address", address=GOOD_ADDRESS.format(n=40 + i) + ", Block C", pincode="201301")
    else:
        say("confirm")
    courier("shipped")
    courier("out_for_delivery")
    if story in ("delivered", "address"):
        courier("delivered")
        return
    courier("ndr", "customer not available")
    if story == "dispute":
        say("no_call", statement="Nobody called me, I was at home all day")
        return
    say("new_date", date=(date.today() + timedelta(days=1)).isoformat())
    if story == "rescued_delivered":
        courier("out_for_delivery")
        courier("delivered")


def seed(session: Session, settings: Settings) -> int:
    """Add the sample orders that are not there yet. Returns how many were added."""
    added, i = 0, 0
    for story, count in STORIES:
        for _ in range(count):
            new = _new(i, story)
            i += 1
            if session.scalar(select(Order.id).where(Order.order_id == new.order_id)) is not None:
                continue
            order, _ = create_order(session, new, settings)
            _play(session, settings, order, story, i)
            added += 1
    demo_orders = select(Order.id).where(Order.order_id.like(f"{PREFIX}%"))
    session.execute(update(Job).where(Job.order_pk.in_(demo_orders), Job.status == "pending")
                    .values(status="done", last_error="sample order: not sent"))
    session.commit()
    return added


def main() -> None:
    settings = get_settings()
    engine = make_engine(settings.database_url)
    init_db(engine)
    with make_session_factory(engine)() as session:
        print(f"added {seed(session, settings)} sample orders (ids start with {PREFIX})")


if __name__ == "__main__":
    main()
