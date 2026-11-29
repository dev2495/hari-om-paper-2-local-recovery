"""Transport & vehicle maintenance (R3, 29 Nov 2026): thin proxies, /api/transport/* → production-service /transport/*.

The contract is orchestration/TRANSPORT_CONTRACT.md; production-service checks roles, plant scope and every rule.
Path values are quoted before they are put back in the service URL, so a crafted id cannot leave /transport/.
Reminders (trip open over 24 h, expiring papers, service due) come from production-service's daily sweep.
"""
import os
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request

from src.middleware.auth import get_token
from src.services.http_client import proxy_to_service

router = APIRouter()
PRODUCTION_SERVICE_URL = os.getenv("PRODUCTION_SERVICE_URL", "http://127.0.0.1:18004")

ROUTES = (
    # Masters
    ("GET", "/vehicles"), ("POST", "/vehicles"), ("GET", "/vehicles/{vehicle_id}"), ("PATCH", "/vehicles/{vehicle_id}"),
    ("GET", "/vehicles/{vehicle_id}/open-trip"), ("GET", "/vehicles/{vehicle_id}/tyres"), ("POST", "/vehicles/{vehicle_id}/tyres/opening"),
    ("GET", "/drivers"), ("POST", "/drivers"), ("GET", "/drivers/{driver_id}"), ("PATCH", "/drivers/{driver_id}"),
    ("GET", "/transporters"), ("POST", "/transporters"), ("PATCH", "/transporters/{transporter_id}"),
    ("GET", "/fuel-stations"), ("POST", "/fuel-stations"), ("PATCH", "/fuel-stations/{station_id}"),
    ("GET", "/fuel-stations/{station_id}/ledger"), ("POST", "/fuel-stations/{station_id}/payments"),
    # Trips (match and attach-dispatch before /trips/{trip_id})
    ("GET", "/trips"), ("POST", "/trips"), ("GET", "/trips/match"), ("POST", "/trips/attach-dispatch/{dispatch_id}"),
    ("GET", "/trips/unlinked"), ("GET", "/gate-sightings"),
    ("GET", "/trips/{trip_id}"), ("PATCH", "/trips/{trip_id}"), ("POST", "/trips/{trip_id}/close"), ("POST", "/trips/{trip_id}/void"),
    # Fuel, maintenance, driver pay
    ("GET", "/fuel"), ("POST", "/fuel"), ("PATCH", "/fuel/{entry_id}"), ("POST", "/fuel/{entry_id}/void"),
    ("GET", "/maintenance"), ("POST", "/maintenance"), ("PATCH", "/maintenance/{event_id}"), ("POST", "/maintenance/{event_id}/void"),
    ("GET", "/driver-pay"), ("GET", "/driver-payments"), ("POST", "/driver-payments"), ("POST", "/driver-payments/{payment_id}/void"),
    # Reports
    ("GET", "/reports/customer-cost"), ("GET", "/reports/vehicle-monthly"), ("GET", "/reports/mileage"), ("GET", "/reports/km"),
    ("GET", "/reports/driver-benefit"), ("GET", "/reports/maintenance-history"), ("GET", "/reports/tyre-life"),
    ("GET", "/reports/transporter-payable"),
)


def _service_path(template: str, params: dict) -> str:
    return "/transport" + template.format(**{key: quote(str(value), safe="") for key, value in params.items()})


def _register(method: str, template: str) -> None:
    async def handler(request: Request, token: str = Depends(get_token)):
        return await proxy_to_service(PRODUCTION_SERVICE_URL, _service_path(template, request.path_params), request, token)

    handler.__name__ = "transport_" + method.lower() + template.replace("/", "_").replace("{", "").replace("}", "").replace("-", "_")
    router.add_api_route(template, handler, methods=[method])


for _method, _template in ROUTES:
    _register(_method, _template)
