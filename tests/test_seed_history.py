from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.models import Job, Order
from scripts.seed_history import seed


def test_seed_runs_sample_orders_through_the_real_flow_and_sends_nothing(
    factory: sessionmaker[Session], settings: Settings,
) -> None:
    with factory() as session:
        count = seed(session, settings)
        orders = session.scalars(select(Order)).all()
        stages = {o.stage for o in orders}
        assert count == len(orders) >= 25
        assert all(o.order_id.startswith("DEMO-") and o.phone.startswith("+9190000") for o in orders)
        assert {"delivered", "cancelled", "on_hold", "rescue_scheduled", "needs_human"} <= stages
        assert any("rescued" in o.tags for o in orders)
        assert session.scalar(select(Job).where(Job.status == "pending")) is None  # the worker never sends these


def test_seed_is_idempotent(factory: sessionmaker[Session], settings: Settings) -> None:
    with factory() as session:
        first = seed(session, settings)
        assert seed(session, settings) == 0
        assert len(session.scalars(select(Order)).all()) == first
