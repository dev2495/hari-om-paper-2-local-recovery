"""Gate goods-out sighting (review 29 Nov 2026): one quick retry in the background if production-service is down,
then a log line. The gate's own save never waits for it."""
import asyncio
import json

import httpx

from src.routes import gate


def _run(monkeypatch, outcomes):
    calls = []

    async def post(url, **kwargs):
        calls.append(url)
        outcome = outcomes[len(calls) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return httpx.Response(outcome)

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(gate.http_client, "post", post)
    monkeypatch.setattr(gate, "_forward_headers", lambda token, request: {})
    monkeypatch.setattr(gate.asyncio, "sleep", no_sleep)

    async def main():
        upstream = httpx.Response(200, json={"entry": {"id": "e1"}})
        gate._note_goods_out("t", None, json.dumps({"vehicle_no": "GJ15AV7527"}).encode(), upstream)
        await asyncio.gather(*list(gate._BACKGROUND))

    asyncio.run(main())
    return calls


def test_a_down_production_service_gets_one_retry(monkeypatch):
    assert len(_run(monkeypatch, [httpx.ConnectError("down"), 200])) == 2


def test_a_second_failure_is_logged_not_raised(monkeypatch, caplog):
    with caplog.at_level("WARNING"):
        calls = _run(monkeypatch, [httpx.ConnectError("down"), 503])
    assert len(calls) == 2 and "not recorded by production-service" in caplog.text


def test_a_saved_sighting_is_sent_once(monkeypatch):
    assert len(_run(monkeypatch, [200])) == 1
