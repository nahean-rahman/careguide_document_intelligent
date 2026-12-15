import os
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://careguide:careguide@localhost:5432/careguide_test")
os.environ["JOB_MODE"] = "sync"
os.environ["EMBEDDING_BACKEND"] = "hash"
os.environ["LLM_PROVIDER"] = "none"
os.environ["STORAGE_DIR"] = tempfile.mkdtemp(prefix="careguide-test-")

import pytest  # noqa: E402

from eval.generate_samples import Inv, Item  # noqa: E402


@pytest.fixture
def sample_invoice() -> Inv:
    return Inv(
        vendor="Brightpath Medical Supplies Ltd", vendor_addr="14 Harbour Road, Chattogram",
        number="INV-2024-0042", issued=date(2024, 3, 15), due=date(2024, 4, 14),
        customer="Riverside Family Clinic", currency="USD",
        items=[Item("Home nursing visit", Decimal("3"), Decimal("85.00")),
               Item("Wound dressing kit", Decimal("10"), Decimal("12.50")),
               Item("Telehealth consultation", Decimal("1"), Decimal("60.00"))],
        tax_rate=Decimal("10"),
    )


@pytest.fixture
def tmp_dir(tmp_path) -> Path:
    return tmp_path


@pytest.fixture(scope="session")
def db_ready():
    from sqlalchemy import text

    from app.db import engine, init_db

    init_db()
    yield
    with engine.begin() as c:
        c.execute(text("TRUNCATE corrections, line_items, invoices, ledger_entries, documents CASCADE"))


@pytest.fixture
def client(db_ready):
    from fastapi.testclient import TestClient
    from sqlalchemy import text

    from app.db import engine
    from app.main import app

    with engine.begin() as c:
        c.execute(text("TRUNCATE corrections, line_items, invoices, ledger_entries, documents CASCADE"))
    with TestClient(app) as tc:
        yield tc
