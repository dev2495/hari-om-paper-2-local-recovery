"""Open PO routes answer bad input with 422 in plain sentences, never a 500 (R2 review, 29 Nov 2026)."""
import uuid
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, Field

from src.routers import purchase_open
from src.utils.plain_validation import PlainValidationRoute


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    qty_kg: Decimal = Field(ge=Decimal("0.001"), decimal_places=3)
    rate: Optional[Decimal] = Field(default=None, decimal_places=2)


def _client():
    router = APIRouter(route_class=PlainValidationRoute)

    @router.post("/x")
    def take(body: Body):
        return {"ok": True}

    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_raw_nan_and_tiny_kg_are_plain_422s():
    client = _client()
    nan = client.post("/x", content=b'{"qty_kg": NaN}', headers={"Content-Type": "application/json"})
    assert nan.status_code == 422 and nan.json()["detail"] == "Quantity (kg): must be a plain number."
    tiny = client.post("/x", json={"qty_kg": 0.0001})
    assert tiny.status_code == 422 and "Quantity (kg)" in tiny.json()["detail"] and isinstance(tiny.json()["detail"], str)
    rate = client.post("/x", json={"qty_kg": 1, "rate": 50.125})
    assert rate.json()["detail"] == "Rate (₹ / kg): use at most 2 decimal places."
    assert client.post("/x", json={"qty_kg": 1, "rate": 50.12}).status_code == 200


def test_the_open_po_router_uses_the_plain_route():
    assert purchase_open.router.route_class is PlainValidationRoute
    assert all(isinstance(route, PlainValidationRoute) for route in purchase_open.router.routes)


def test_models_keep_rates_to_paisa_and_kg_to_grams():
    line = purchase_open.OpenLineIn(item_id=uuid.uuid4(), rate=35.35, qty_kg=7200.125)
    assert line.rate == Decimal("35.35") and line.qty_kg == Decimal("7200.125")
