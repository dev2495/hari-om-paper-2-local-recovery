from fastapi import APIRouter, Depends, Request
import os

from src.middleware.auth import get_token
from src.services.http_client import proxy_to_service
from src.services.workspace import emit_from_response, response_body_json

router = APIRouter()
SPEC_SERVICE_URL = os.getenv("SPEC_SERVICE_URL", "http://127.0.0.1:18003")


@router.api_route("/season", methods=["GET"])
@router.api_route("/season/{path:path}", methods=["GET", "POST"])
async def season_proxy(request: Request, path: str = "", token: str = Depends(get_token)):
    endpoint = "/season" + (f"/{path}" if path else "")
    return await proxy_to_service(SPEC_SERVICE_URL, endpoint, request, token)


@router.api_route("/qc-rules", methods=["GET"])
@router.api_route("/qc-rules/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def seasonal_rules_proxy(request: Request, path: str = "", token: str = Depends(get_token)):
    response = await proxy_to_service(SPEC_SERVICE_URL, "/qc-rules" + (f"/{path}" if path else ""), request, token)
    if request.method == "POST" and path.endswith("draft/publish"):
        payload = response_body_json(response) or {}
        published = payload.get("published") if isinstance(payload, dict) else {}
        season = (published or {}).get("season") or request.query_params.get("season") or ""
        await emit_from_response(
            response,
            token=token,
            event_type="QC_RULES_VERSION_PUBLISHED",
            title=f"Process stage rules: {'Monsoon' if season == 'MONSOON' else 'Rest of year'} version {(published or {}).get('version') or ''} in use",
            message=f"{(published or {}).get('change_note') or 'Stage tolerances changed.'} Job cards released from now on use it; released cards keep their version.",
            href="/quality/stage-rules",
            recipient_roles=["QC", "InProcessQC", "PlantManager", "Planner", "Owner"],
            payload={"season": season, "version": (published or {}).get("version"), "action": "review", "priority": "info", "scope": "GLOBAL"},
        )
    return response


@router.api_route("/qc-overlays", methods=["GET"])
@router.api_route("/qc-overlays/{path:path}", methods=["GET", "POST", "PUT"])
async def seasonal_overlays_proxy(request: Request, path: str = "", token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, "/qc-overlays" + (f"/{path}" if path else ""), request, token)


@router.get("/specifications/summary")
async def seasonal_spec_summary(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, "/specs/summary", request, token)


@router.get("/specifications/packing-setup")
async def packing_setup_rows(request: Request, token: str = Depends(get_token)):
    """Packing setup page: every active spec with its packing (Owner/Admin)."""
    return await proxy_to_service(SPEC_SERVICE_URL, "/specs/packing-setup", request, token)


@router.put("/specifications/{spec_id}/packing")
async def amend_specification_packing(spec_id: str, request: Request, token: str = Depends(get_token)):
    """Packing-only amendment of a live spec; spec-service pushes it into open job cards."""
    return await proxy_to_service(SPEC_SERVICE_URL, f"/specs/{spec_id}/packing", request, token)


@router.get("/specifications/{spec_id}/packing-amendments")
async def specification_packing_amendments(spec_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, f"/specs/{spec_id}/packing-amendments", request, token)


@router.post("/specifications/document")
async def seasonal_spec_create(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, "/specs/document", request, token)


@router.post("/specifications/import-approved")
async def seasonal_spec_import(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, "/specs/import-approved", request, token)


@router.api_route("/specifications/{spec_id}/document", methods=["PUT"])
@router.api_route("/specifications/{spec_id}/return-to-draft", methods=["POST"])
@router.api_route("/specifications/{spec_id}/season-blockers", methods=["GET"])
@router.api_route("/specifications/{spec_id}/qc-overview", methods=["GET"])
@router.api_route("/specifications/{spec_id}/qc-spec-values", methods=["PUT"])
@router.api_route("/specifications/{spec_id}/season-document", methods=["GET"])
@router.api_route("/specifications/{spec_id}/season-review", methods=["POST"])
@router.api_route("/specifications/{spec_id}/season-approve", methods=["POST"])
@router.api_route("/specifications/{spec_id}/provisional-approve", methods=["POST"])
@router.api_route("/specifications/{spec_id}/qc-resolved", methods=["GET"])
async def seasonal_spec_command(spec_id: str, request: Request, token: str = Depends(get_token)):
    endpoint = request.url.path.split(f"/specifications/{spec_id}/", 1)[1]
    return await proxy_to_service(SPEC_SERVICE_URL, f"/specs/{spec_id}/{endpoint}", request, token)


@router.api_route("/specifications/{spec_id}/recipes/{season}/{action}", methods=["GET", "POST", "PUT"])
async def seasonal_recipe_command(spec_id: str, season: str, action: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, f"/specs/{spec_id}/recipes/{season}/{action}", request, token)


@router.get("/specifications")
async def get_specifications(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, "/specs/", request, token)


@router.post("/specifications/qc-profile/assign-preview")
async def preview_qc_profile_assign(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, "/specs/qc-profile/assign-preview", request, token)


@router.post("/specifications/qc-profile/assign")
async def apply_qc_profile_assign(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, "/specs/qc-profile/assign", request, token)


@router.put("/specifications/{spec_id}/final-limits")
async def update_specification_final_limits(spec_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, f"/specs/{spec_id}/final-limits", request, token)


@router.post("/specifications")
async def create_specification(request: Request, token: str = Depends(get_token)):
    response = await proxy_to_service(SPEC_SERVICE_URL, "/specs/", request, token)
    payload = response_body_json(response) or {}
    await emit_from_response(
        response,
        token=token,
        event_type="SPEC_CREATED",
        title=f"Specification created: {payload.get('spec_no') or payload.get('id') or 'draft'}",
        message=f"{payload.get('customer_name') or 'Customer'} specification draft entered workflow.",
        href="/specifications",
        recipient_roles=["Owner", "Admin", "Planner", "Sales"],
        payload={"spec_id": str(payload.get('id') or '')},
    )
    return response


@router.get("/specifications/{spec_id}")
async def get_specification(spec_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, f"/specs/{spec_id}", request, token)


@router.put("/specifications/{spec_id}")
async def update_specification(spec_id: str, request: Request, token: str = Depends(get_token)):
    response = await proxy_to_service(SPEC_SERVICE_URL, f"/specs/{spec_id}", request, token)
    payload = response_body_json(response) or {}
    await emit_from_response(
        response,
        token=token,
        event_type="SPEC_UPDATED",
        title=f"Specification updated: {payload.get('spec_no') or spec_id}",
        message=f"{payload.get('customer_name') or 'Specification'} details changed.",
        href=f"/specifications/{spec_id}",
        recipient_roles=["Owner", "Admin", "Planner", "Sales"],
        payload={"spec_id": spec_id},
    )
    return response


@router.put("/specifications/{spec_id}/qc-profile")
async def upsert_specification_qc_profile(spec_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, f"/specs/{spec_id}/qc-profile", request, token)


@router.post("/specifications/{spec_id}/qc-profile/approve")
async def approve_specification_qc_profile(spec_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, f"/specs/{spec_id}/qc-profile/approve", request, token)


@router.get("/qc-parameter-dictionary")
async def get_qc_parameter_dictionary(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, "/specs/qc-parameter-dictionary", request, token)


@router.post("/specifications/{spec_id}/submit-review")
async def submit_specification_for_review(spec_id: str, request: Request, token: str = Depends(get_token)):
    response = await proxy_to_service(SPEC_SERVICE_URL, f"/specs/{spec_id}/submit-review", request, token)
    await emit_from_response(
        response,
        token=token,
        event_type="SPEC_REVIEW_REQUESTED",
        title=f"Specification ready for Owner review: {spec_id}",
        message="The draft passed its release checks and is locked for Owner approval.",
        href=f"/specifications/{spec_id}",
        recipient_roles=["Owner"],
        payload={"spec_id": spec_id},
    )
    return response


@router.post("/specifications/{spec_id}/approve")
async def approve_specification(spec_id: str, request: Request, token: str = Depends(get_token)):
    response = await proxy_to_service(SPEC_SERVICE_URL, f"/specs/{spec_id}/approve", request, token)
    payload = response_body_json(response) or {}
    await emit_from_response(
        response,
        token=token,
        event_type="SPEC_APPROVED",
        title=f"Specification approved: {payload.get('spec_no') or spec_id}",
        message="Commercial and planning flows can now consume this approved spec.",
        href=f"/specifications/{spec_id}",
        recipient_roles=["Owner", "Admin", "Planner", "Sales"],
        payload={"spec_id": spec_id},
    )
    return response


@router.post("/specifications/{spec_id}/obsolete")
async def obsolete_specification(spec_id: str, request: Request, token: str = Depends(get_token)):
    response = await proxy_to_service(SPEC_SERVICE_URL, f"/specs/{spec_id}/obsolete", request, token)
    payload = response_body_json(response) or {}
    await emit_from_response(
        response,
        token=token,
        event_type="SPEC_OBSOLETED",
        title=f"Specification obsoleted: {payload.get('spec_no') or spec_id}",
        message="This spec is no longer active for new demand.",
        href=f"/specifications/{spec_id}",
        recipient_roles=["Owner", "Admin", "Planner", "Sales"],
        payload={"spec_id": spec_id},
    )
    return response


@router.get("/spec-fields")
async def get_spec_fields(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, "/spec-fields/", request, token)


@router.post("/spec-fields")
async def create_spec_field(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, "/spec-fields/", request, token)


@router.put("/spec-fields/{field_id}")
async def update_spec_field(field_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, f"/spec-fields/{field_id}", request, token)


@router.delete("/spec-fields/{field_id}")
async def delete_spec_field(field_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, f"/spec-fields/{field_id}", request, token)


@router.get("/constants")
async def get_spec_constants(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, "/specs/constants", request, token)


@router.get("/defaults")
async def get_spec_defaults(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, "/specs/defaults", request, token)


@router.put("/defaults")
async def update_spec_defaults(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, "/specs/defaults", request, token)


@router.post("/recipes/{spec_id}")
async def create_recipe(spec_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, f"/recipes/{spec_id}", request, token)


@router.put("/recipes/{recipe_id}")
async def update_recipe(recipe_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, f"/recipes/{recipe_id}", request, token)


@router.get("/recipes/spec/{spec_id}")
async def get_recipes_for_spec(spec_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, f"/recipes/spec/{spec_id}", request, token)


@router.get("/recipes/{recipe_id}")
async def get_recipe(recipe_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, f"/recipes/{recipe_id}", request, token)


@router.post("/recipes/{recipe_id}/layers")
async def add_recipe_layer(recipe_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, f"/recipes/{recipe_id}/layers", request, token)


@router.post("/recipes/{recipe_id}/approve")
async def approve_recipe(recipe_id: str, request: Request, token: str = Depends(get_token)):
    response = await proxy_to_service(SPEC_SERVICE_URL, f"/recipes/{recipe_id}/approve", request, token)
    payload = response_body_json(response) or {}
    await emit_from_response(
        response,
        token=token,
        event_type="RECIPE_APPROVED",
        title=f"Recipe approved: {payload.get('id') or recipe_id}",
        message="Production planning can now consume this approved recipe snapshot.",
        href="/specifications",
        recipient_roles=["Owner", "Admin", "Planner"],
        payload={"recipe_id": recipe_id, "spec_id": str(payload.get("spec_id") or "")},
    )
    return response


@router.post("/trials/{recipe_id}")
async def create_trial(recipe_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, f"/trials/{recipe_id}", request, token)


@router.get("/trials/{recipe_id}")
async def get_trials(recipe_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, f"/trials/{recipe_id}", request, token)


@router.get("/calculate/yield/{spec_id}")
async def calculate_yield(spec_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, f"/calculate/yield/{spec_id}", request, token)


@router.get("/calculate/weight/{recipe_id}")
async def calculate_weight(recipe_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, f"/calculate/weight/{recipe_id}", request, token)


@router.get("/calculate/bom/{recipe_id}")
async def calculate_bom(recipe_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, f"/calculate/bom/{recipe_id}", request, token)


@router.get("/calculate/bom-for-spec/{spec_id}")
async def calculate_bom_for_spec(spec_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, f"/calculate/bom-for-spec/{spec_id}", request, token)


@router.post("/calculate/preview")
async def calculate_preview(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(SPEC_SERVICE_URL, "/calculate/preview", request, token)
