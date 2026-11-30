import pytest
from fastapi import HTTPException

from src.routers import deep_cuts
from src import utils


def test_item_velocity_uses_full_source_aggregate_instead_of_invalid_ledger_page(monkeypatch):
    def get(url, token, **kwargs):
        assert kwargs['required'] is True
        if url.endswith('/all-balances'):
            return {'items': [{'item_code': 'RM-1', 'name': 'Paper', 'available_qty': 100}]}
        assert url.endswith('/transactions/aggregate-by-item')
        assert kwargs['params']['transaction_types'] == 'ISSUE_PRODUCTION,DISPATCH'
        return [{'item_code': 'RM-1', 'issued_kg': 3000, 'txn_count': 7001}]
    monkeypatch.setattr(deep_cuts, 'service_get', get)
    result = deep_cuts.item_velocity(horizon_days=30, token='test', plant_scope={'selected_plant_id': 'plant'})
    assert result['rows'][0]['issued_30d'] == 3000
    assert result['rows'][0]['burn_per_day'] == 100
    assert result['rows'][0]['tone'] == 'critical'


# 30 Nov 2026 Reports R2: Customer 360 moved onto the report-builder pattern; its tests are in test_customer_360_r2.py
# (the per-customer figures, dispatch logs included, are counted by the sales service: sales-service/tests/test_customer_feed_r2.py).


class _BadResponse:
    status_code = 404
    text = "not found"


def test_required_upstream_contract_failure_is_not_reported_as_empty(monkeypatch):
    monkeypatch.setattr(utils.requests, "get", lambda *args, **kwargs: _BadResponse())
    with pytest.raises(HTTPException) as caught:
        utils.service_get("http://sales/sales-orders", "token", required=True)
    assert caught.value.status_code == 502
    assert "404" in caught.value.detail
