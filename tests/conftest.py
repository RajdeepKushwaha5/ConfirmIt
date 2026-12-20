from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db import init_db, make_engine, make_session_factory
from app.integrations.kipps import RecordingKipps
from app.services.orders import NewOrder

GOOD_ADDRESS = "Flat 12B, Green Park Society, Sector 21, Noida 201301"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        kipps_callback_token="test-token-0123456789",
        shopify_webhook_secret="shopify-secret",
        courier_webhook_secret="courier-secret",
    )


@pytest.fixture
def factory(settings: Settings) -> Iterator[sessionmaker[Session]]:
    engine = make_engine(settings.database_url)
    init_db(engine)
    yield make_session_factory(engine)
    engine.dispose()


@pytest.fixture
def session(factory: sessionmaker[Session]) -> Iterator[Session]:
    with factory() as s:
        yield s


@pytest.fixture
def kipps() -> RecordingKipps:
    return RecordingKipps()


def new_order(**overrides: object) -> NewOrder:
    values: dict[str, object] = {
        "order_id": "CI-1001", "phone": "9876544459", "first_name": "Priya", "items_summary": "1 x Cotton Kurta (M)",
        "amount": 799, "address": GOOD_ADDRESS, "pincode": "201301", "language": "en", "payment": "cod",
        "consent": True,
    }
    values.update(overrides)
    return NewOrder(**values)  # type: ignore[arg-type]
