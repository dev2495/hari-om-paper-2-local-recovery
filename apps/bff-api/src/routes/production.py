from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
import os

from src.middleware.auth import get_token
from src.services.books_guard import assert_not_backdated, invalidate_books_cache
from src.services.http_client import proxy_to_service
from src.services import handoff_events, quality_events
from src.services.workspace import response_body_json

router = APIRouter()
PRODUCTION_SERVICE_URL = os.getenv("PRODUCTION_SERVICE_URL", "http://127.0.0.1:18004")
MASTER_SERVICE_URL = os.getenv("MASTER_SERVICE_URL", "http://127.0.0.1:18002")


@router.get("/job-cards/{card_id}/flow")
async def continuous_flow(card_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/job-cards/{card_id}/flow", request, token)


@router.get("/job-cards/{card_id}/boxes")
async def card_boxes(card_id: str, request: Request, token: str = Depends(get_token)):
    """The card's packed boxes (box code, pcs, part box, QC flags, stock posting, challan)."""
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/job-cards/{card_id}/boxes", request, token)


@router.get("/boxes/labels")
async def box_labels(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/boxes/labels", request, token)


@router.post("/boxes/labels/printed")
async def box_labels_printed(request: Request, token: str = Depends(get_token)):
    """Counts a label print / reprint on each box (audit only; never stock)."""
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/boxes/labels/printed", request, token)


@router.get("/box-labels/queue")
async def box_label_queue(request: Request, token: str = Depends(get_token)):
    """Open job cards with their box-label plan and print record (Store, Planner, supervisor)."""
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/box-labels/queue", request, token)


@router.get("/box-labels/cards/{card_id}")
async def box_label_card(card_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/box-labels/cards/{card_id}", request, token)


@router.post("/box-labels/cards/{card_id}/prints")
async def box_label_print(card_id: str, request: Request, token: str = Depends(get_token)):
    """Record a box-label print (a reprint needs a LABEL_REPRINT reason) before the browser prints it."""
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/box-labels/cards/{card_id}/prints", request, token)


@router.put("/job-cards/{card_id}/denier")
async def job_card_denier(card_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/job-cards/{card_id}/denier", request, token)


@router.put("/job-cards/{card_id}/remark")
async def job_card_remark(card_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/job-cards/{card_id}/remark", request, token)


@router.get("/boxes/by-code/{box_code}")
async def box_by_code(box_code: str, request: Request, token: str = Depends(get_token)):
    """The box page behind a box label's QR code."""
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/boxes/by-code/{box_code}", request, token)


@router.get("/entries/qc-due")
async def in_process_qc_due(request: Request, token: str = Depends(get_token)):
    """QC's in-process queue: batches whose stage QC is not accepted yet."""
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/entries/qc-due", request, token)


@router.api_route("/job-cards/{card_id}/entries", methods=["GET", "POST"])
@router.api_route("/job-cards/{card_id}/entries/{path:path}", methods=["GET", "POST", "PATCH"])
async def continuous_entries(card_id: str, request: Request, path: str = "", token: str = Depends(get_token)):
    if request.method in ("POST", "PATCH"):
        body = await request.json()
        plant_id = request.headers.get("X-Plant-ID")
        if plant_id and body.get("business_date"):
            await assert_not_backdated(token, plant_id, effective_date=body["business_date"])
        for step in body.get("steps",[]):
            if plant_id and step.get("entry",{}).get("business_date"):
                await assert_not_backdated(token,plant_id,effective_date=step["entry"]["business_date"])
    response = await proxy_to_service(PRODUCTION_SERVICE_URL, f"/job-cards/{card_id}/entries" + (f"/{path}" if path else ""), request, token)
    if request.method in ("POST", "PATCH"):
        # Batch QC due / failed (held for the plant head) / accepted → actionable notifications.
        handoff_events.run_in_background(lambda: quality_events.notify_entry(response, request, token, card_id, path))
    return response


@router.post("/job-cards/{card_id}/stages/{stage}/{action}")
async def continuous_close(card_id: str, stage: str, action: str, request: Request, token: str = Depends(get_token)):
    response = await proxy_to_service(PRODUCTION_SERVICE_URL, f"/job-cards/{card_id}/stages/{stage}/{action}", request, token)
    handoff_events.run_in_background(lambda: quality_events.notify_stage_closed(response, request, token, card_id, stage, action))
    return response


@router.get("/reports/plan-vs-actual")
async def plan_vs_actual(request: Request, token: str = Depends(get_token)):
    """Each floor run against the slot the planner gave it (production reports)."""
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/reports/plan-vs-actual", request, token)


@router.get("/job-cards/{card_id}/history")
async def job_card_history(card_id: str, request: Request, token: str = Depends(get_token)):
    """One card's history: release, plan, runs, QC (with flags), holds, closes, splits, edits, dispatch."""
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/job-cards/{card_id}/history", request, token)


@router.get("/sales-orders/{order_id}/card-history")
async def sales_order_card_history(order_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/sales-orders/{order_id}/card-history", request, token)


@router.get("/quality/flags")
async def qc_flag_register(request: Request, token: str = Depends(get_token)):
    """QC readings outside their band, stage by stage (flagged, never held)."""
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/quality/flags", request, token)


@router.get("/planning/overview")
async def planning_overview(request: Request, token: str = Depends(get_token)):
    """Planned slots of a period against the floor log, machine load and queues (production planning_overview)."""
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/planning/overview", request, token)


@router.get("/reports/planning")
async def planning_report(request: Request, token: str = Depends(get_token)):
    """How well the plan held for a period (production planning_overview)."""
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/reports/planning", request, token)


@router.get("/job-cards/{card_id}/plan")
async def job_card_plan(card_id: str, request: Request, token: str = Depends(get_token)):
    """A card's planner slots and what the floor logged in each."""
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/job-cards/{card_id}/plan", request, token)


@router.post("/planning/board/move-bulk")
async def move_many_planning_cards(request: Request, token: str = Depends(get_token)):
    """Several queue cards onto the board at once, all or nothing."""
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/planning/board/move-bulk", request, token)


@router.api_route("/planning/views", methods=["GET", "POST"])
async def planner_views(request: Request, token: str = Depends(get_token)):
    """Saved planner queue views (yours and the plant's)."""
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/planning/views", request, token)


@router.api_route("/planning/views/{view_id}", methods=["PATCH", "DELETE"])
async def planner_view(view_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/planning/views/{view_id}", request, token)


@router.post("/job-cards/{card_id}/batch-entry")
async def switch_to_batch_entry(card_id: str, request: Request, token: str = Depends(get_token)):
    """Old-form card (released before batch entry) moves to batch entry; see production planning."""
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/job-cards/{card_id}/batch-entry", request, token)


@router.get("/job-cards/{card_id}/effects")
@router.post("/job-cards/{card_id}/effects/{path:path}")
async def continuous_effects(card_id:str,request:Request,path:str="",token:str=Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL,f"/job-cards/{card_id}/effects"+(f"/{path}" if path else ""),request,token)


@router.post("/job-cards/{card_id}/residual-wip/{residual_id}/resolve")
async def continuous_residual(card_id:str,residual_id:str,request:Request,token:str=Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL,f"/job-cards/{card_id}/residual-wip/{residual_id}/resolve",request,token)


@router.get("/jobs")
async def get_jobs(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/jobs/", request, token)


@router.post("/jobs")
async def create_job(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/jobs/", request, token)


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/jobs/{job_id}", request, token)


@router.get("/jobs/{job_id}/print-card")
async def get_job_print_card(job_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/jobs/{job_id}/print-card", request, token)


@router.get("/jobs/{job_id}/loss")
async def get_job_loss(job_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/jobs/{job_id}/loss", request, token)


@router.get("/jobs/{job_id}/summary")
async def get_job_summary(job_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/jobs/{job_id}/summary", request, token)


@router.put("/jobs/{job_id}")
async def update_job(job_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/jobs/{job_id}", request, token)


@router.post("/jobs/{job_id}/validate")
async def validate_job(job_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/jobs/{job_id}/validate", request, token)


@router.post("/jobs/{job_id}/close")
async def close_job(job_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/jobs/{job_id}/close", request, token)


@router.post("/jobs/{job_id}/reels")
async def add_reel_issue(job_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/jobs/{job_id}/reels", request, token)


@router.get("/jobs/{job_id}/reels")
async def list_reel_issues(job_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/jobs/{job_id}/reels", request, token)


@router.get("/machines")
async def get_machines(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(MASTER_SERVICE_URL, "/master/machines/", request, token)


@router.get("/quality/inspections")
async def list_quality_inspections(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/quality/inspections", request, token)


@router.get("/quality/instruments")
async def list_qc_instruments(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/quality/instruments", request, token)


@router.post("/quality/instruments")
async def upsert_qc_instrument(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/quality/instruments", request, token)


@router.get("/quality/analytics")
async def production_quality_analytics(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/quality/analytics", request, token)


@router.get("/quality/summary")
async def get_quality_summary(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/quality/summary", request, token)


@router.post("/quality/inspections")
async def create_quality_inspection(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/quality/inspections", request, token)


@router.get("/quality/job-cards/{job_card_id}/template")
async def get_job_qc_template(job_card_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/quality/job-cards/{job_card_id}/template", request, token)


@router.post("/quality/job-cards/{job_card_id}/complete")
async def complete_job_card_qc(job_card_id: str, request: Request, token: str = Depends(get_token)):
    response = await proxy_to_service(PRODUCTION_SERVICE_URL, f"/quality/job-cards/{job_card_id}/complete", request, token)
    handoff_events.notify_qc_complete(response, request, token, job_card_id)
    return response


@router.post("/quality/job-cards/{job_card_id}/attach-qc-profile")
async def attach_job_card_qc_profile(job_card_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/quality/job-cards/{job_card_id}/attach-qc-profile", request, token)


@router.post("/quality/supervisor/inspections")
async def create_supervisor_quality_inspection(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/quality/supervisor/inspections", request, token)


@router.post("/quality/eod/inspections")
async def create_eod_quality_inspection(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/quality/eod/inspections", request, token)


@router.post("/quality/inspections/import")
async def import_quality_inspections(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/quality/inspections/import", request, token)


@router.post("/quality/legacy/inspections")
async def create_legacy_quality_inspection(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/quality/legacy/inspections", request, token)


@router.get("/quality/holds")
async def list_quality_holds(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/quality/holds", request, token)


@router.post("/quality/holds")
async def create_quality_hold(request: Request, token: str = Depends(get_token)):
    response = await proxy_to_service(PRODUCTION_SERVICE_URL, "/quality/holds", request, token)
    if request.method == "POST":
        handoff_events.notify_hold(response, request, token, released=False)
    return response


@router.post("/quality/holds/{hold_id}/release")
async def release_quality_hold(hold_id: str, request: Request, token: str = Depends(get_token)):
    response = await proxy_to_service(PRODUCTION_SERVICE_URL, f"/quality/holds/{hold_id}/release", request, token)
    handoff_events.notify_hold(response, request, token, released=True)
    return response


@router.post("/machines")
async def create_machine(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(MASTER_SERVICE_URL, "/master/machines/", request, token)


@router.put("/machines/{machine_id}")
async def update_machine(machine_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(MASTER_SERVICE_URL, f"/master/machines/{machine_id}", request, token)


@router.delete("/machines/{machine_id}")
async def delete_machine(machine_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(MASTER_SERVICE_URL, f"/master/machines/{machine_id}", request, token)


@router.post("/sales-orders")
async def create_planning_sales_order(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/sales-orders", request, token)


@router.post("/job-cards")
async def create_planning_job_card(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/job-cards", request, token)


@router.post("/sales-orders/{sales_order_id}/release-sync")
async def release_sync_sales_order(sales_order_id: str, request: Request, token: str = Depends(get_token)):
    response = await proxy_to_service(PRODUCTION_SERVICE_URL, f"/sales-orders/{sales_order_id}/release-sync", request, token)
    handoff_events.notify_release_sync(response, request, token, sales_order_id)
    return response


@router.post("/sales-orders/{sales_order_id}/release-preflight")
async def preflight_sales_order_release(sales_order_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/sales-orders/{sales_order_id}/release-preflight", request, token)


@router.get("/job-cards")
async def list_planning_job_cards(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/job-cards", request, token)


@router.get("/job-cards/aggregates")
async def get_job_card_aggregates(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/job-cards/aggregates", request, token)


@router.get("/job-cards/pending-by-order")
async def get_job_cards_pending_by_order(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/job-cards/pending-by-order", request, token)


@router.get("/job-cards/export")
async def export_job_cards(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/job-cards/export", request, token)


@router.get("/job-cards/{job_card_id}")
async def get_planning_job_card(job_card_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/job-cards/{job_card_id}", request, token)


@router.get("/genealogy/job-cards/{job_card_id}")
async def get_job_card_genealogy(job_card_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/genealogy/job-cards/{job_card_id}", request, token)


@router.get("/planning/queues")
async def get_planning_queues(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/planning/queues", request, token)


@router.get("/planning/board")
async def get_planning_board(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/planning/board", request, token)


@router.patch("/planning/queues/reorder")
async def reorder_planning_queue(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/planning/queues/reorder", request, token)


@router.post("/planning/board/move")
@router.patch("/planning/board/move")
async def move_planning_board(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/planning/board/move", request, token, force_method="PATCH")


@router.post("/job-cards/{job_card_id}/assign-machine")
async def assign_planning_machine(job_card_id: str, request: Request, token: str = Depends(get_token)):
    try:
        body = await request.json()
    except Exception:
        body = None
    response = await proxy_to_service(
        PRODUCTION_SERVICE_URL,
        f"/job-cards/{job_card_id}/assign-machine",
        request,
        token,
        json_body=body if isinstance(body, dict) else None,
    )
    handoff_events.notify_machine_assigned(response, request, token, job_card_id, body)
    return response


@router.post("/job-cards/{job_card_id}/stage-output")
async def post_planning_stage_output(job_card_id: str, request: Request, token: str = Depends(get_token)):
    # Books-guard: a stage entry with an `end_time` that falls into a closed
    # period is rejected here (HTTP 422 BOOKS_LOCKED) before it reaches the
    # production-service. The guard is a no-op when end_time is absent (real-
    # time entry) — the guard returns immediately on None.
    #
    # NOTE: `await request.json()` consumes the request body stream, so we
    # must forward the parsed body via `json_body=` rather than letting
    # `proxy_to_service` re-read `request.body()` (which would return empty).
    try:
        body = await request.json()
    except Exception:
        body = None
    plant_id = request.headers.get("X-Plant-ID") or ""
    if isinstance(body, dict):
        candidate = body.get("end_time") or body.get("actual_end") or body.get("work_date")
        if candidate:
            await assert_not_backdated(token, plant_id, effective_date=candidate)
    response = await proxy_to_service(
        PRODUCTION_SERVICE_URL,
        f"/job-cards/{job_card_id}/stage-output",
        request,
        token,
        json_body=body if isinstance(body, dict) else None,
    )
    handoff_events.notify_stage_output(response, request, token, job_card_id)
    return response


@router.post("/job-cards/{job_card_id}/stage-outputs/batch")
async def post_planning_stage_outputs_batch(job_card_id: str, request: Request, token: str = Depends(get_token)):
    """Whole-card entry (all stages in one production transaction); books guard on every stage."""
    try:
        body = await request.json()
    except Exception:
        body = None
    plant_id = request.headers.get("X-Plant-ID") or ""
    entries = body.get("entries") if isinstance(body, dict) else None
    for entry in entries or []:
        if isinstance(entry, dict):
            candidate = entry.get("end_time") or entry.get("actual_end") or entry.get("work_date")
            if candidate:
                await assert_not_backdated(token, plant_id, effective_date=candidate)
    response = await proxy_to_service(
        PRODUCTION_SERVICE_URL,
        f"/job-cards/{job_card_id}/stage-outputs/batch",
        request,
        token,
        json_body=body if isinstance(body, dict) else None,
    )
    result = response_body_json(response) if 200 <= response.status_code < 300 else None
    if isinstance(result, dict) and not result.get("replayed"):
        for row in result.get("results") or []:
            per_stage = JSONResponse({**row, "entry_saved": True, "current_stage": result.get("current_stage"),
                                      "job_card_status": result.get("job_card_status")})
            handoff_events.notify_stage_output(per_stage, request, token, job_card_id)
    return response


@router.post("/job-cards/{job_card_id}/fg-inward/retry")
async def retry_job_card_fg_inward(job_card_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/job-cards/{job_card_id}/fg-inward/retry", request, token)


@router.get("/planning/order-trail")
async def get_order_production_trail(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/planning/order-trail", request, token)


@router.get("/job-cards/{job_card_id}/lifecycle")
async def get_job_card_lifecycle(job_card_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/job-cards/{job_card_id}/lifecycle", request, token)


@router.post("/job-cards/{job_card_id}/amend")
async def amend_job_card(job_card_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/job-cards/{job_card_id}/amend", request, token)


@router.post("/job-cards/{job_card_id}/split")
async def split_job_card(job_card_id: str, request: Request, token: str = Depends(get_token)):
    response = await proxy_to_service(PRODUCTION_SERVICE_URL, f"/job-cards/{job_card_id}/split", request, token)
    handoff_events.notify_lifecycle(response, request, token, job_card_id, "split")
    return response


@router.post("/job-cards/{job_card_id}/force-close")
async def force_close_job_card(job_card_id: str, request: Request, token: str = Depends(get_token)):
    response = await proxy_to_service(PRODUCTION_SERVICE_URL, f"/job-cards/{job_card_id}/force-close", request, token)
    handoff_events.notify_lifecycle(response, request, token, job_card_id, "force_close")
    return response


@router.post("/job-cards/{job_card_id}/running-entry")
async def post_running_entry(job_card_id: str, request: Request, token: str = Depends(get_token)):
    try:
        body = await request.json()
    except Exception:
        body = None
    plant_id = request.headers.get("X-Plant-ID") or ""
    if isinstance(body, dict) and body.get("entry_date"):
        await assert_not_backdated(token, plant_id, effective_date=body.get("entry_date"))
    return await proxy_to_service(
        PRODUCTION_SERVICE_URL,
        f"/job-cards/{job_card_id}/running-entry",
        request,
        token,
        json_body=body if isinstance(body, dict) else None,
    )


@router.post("/planning/emergency-insert")
async def emergency_insert(request: Request, token: str = Depends(get_token)):
    try:
        body = await request.json()
    except Exception:
        body = None
    response = await proxy_to_service(
        PRODUCTION_SERVICE_URL, "/planning/emergency-insert", request, token, json_body=body if isinstance(body, dict) else None
    )
    job_card_id = str((body or {}).get("job_card_id") or "") if isinstance(body, dict) else ""
    if job_card_id:
        handoff_events.notify_lifecycle(response, request, token, job_card_id, "emergency")
    return response


@router.post("/planning/missed-slots/sweep")
async def sweep_missed_slots(request: Request, token: str = Depends(get_token)):
    response = await proxy_to_service(PRODUCTION_SERVICE_URL, "/planning/missed-slots/sweep", request, token)
    handoff_events.notify_missed_slots(response, request, token)
    return response


@router.get("/planning/missed-slots")
async def list_missed_slots(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/planning/missed-slots", request, token)


@router.get("/planning/winder-load")
async def get_winder_load(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/planning/winder-load", request, token)


@router.get("/planning/time-reconciliation")
async def get_stage_time_reconciliation(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/planning/time-reconciliation", request, token)


@router.get("/planning/export")
async def export_planning_board(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/planning/export", request, token)


@router.post("/planning/board/split")
async def split_planning_segment(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/planning/segments/split", request, token)


@router.post("/shift-material-ledger")
async def create_shift_material_ledger(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/reconciliation/shift-ledger", request, token)


@router.get("/shift-material-ledger")
async def get_shift_material_ledger(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/reconciliation/shift-ledger", request, token)


@router.get("/shift-material-retally")
async def get_shift_material_retally(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/reconciliation/shift-ledger/retally", request, token)


@router.get("/plant-retally-summary")
async def get_plant_retally_summary(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/reconciliation/summary", request, token)


@router.get("/monthly-material-summary")
async def get_monthly_material_summary(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/reconciliation/monthly-summary", request, token)


@router.get("/monthly-close-state")
async def get_monthly_close_state(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/reconciliation/monthly-close", request, token)


@router.get("/monthly-close-history")
async def get_monthly_close_history(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/reconciliation/monthly-close/history", request, token)


@router.post("/import-monthly-actuals")
async def import_monthly_actuals(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/reconciliation/monthly-actuals/import", request, token)


@router.post("/approve-monthly-close")
async def approve_monthly_close(request: Request, token: str = Depends(get_token)):
    response = await proxy_to_service(PRODUCTION_SERVICE_URL, "/reconciliation/monthly-close/approve", request, token)
    # Bust the books-locked cache so the next mutation in /inventory sees the
    # newly locked period without a 60-second stale window.
    if 200 <= response.status_code < 300:
        plant_id = request.headers.get("X-Plant-ID", "")
        if plant_id:
            await invalidate_books_cache(plant_id)
        else:
            await invalidate_books_cache(None)
    return response


# ──────────────────────────────────────────────────────────────────────────
# Lifecycle gaps — new BFF endpoints
# ──────────────────────────────────────────────────────────────────────────


@router.get("/period-state/{month}")
async def get_period_state(month: str, request: Request, token: str = Depends(get_token)):
    """Gap 4: joint cert+reco posture for a month."""
    return await proxy_to_service(
        PRODUCTION_SERVICE_URL, f"/reconciliation/period-state/{month}", request, token
    )


@router.get("/count-consumption/{month}")
async def get_count_consumption(month: str, request: Request, token: str = Depends(get_token)):
    """Month consumption per item from the certified stock count: opening + received - counted."""
    return await proxy_to_service(
        PRODUCTION_SERVICE_URL, f"/reconciliation/count-consumption/{month}", request, token
    )


@router.get("/weekly-drift")
async def get_weekly_drift(request: Request, token: str = Depends(get_token)):
    """Gap 9: read-only early-warning drift for a 7-day window."""
    return await proxy_to_service(
        PRODUCTION_SERVICE_URL, "/reconciliation/weekly-drift", request, token
    )


@router.get("/books-state")
async def get_books_state(request: Request, token: str = Depends(get_token)):
    """Gap 10: workspace-wide books-locked posture."""
    return await proxy_to_service(
        PRODUCTION_SERVICE_URL, "/reconciliation/books-state", request, token
    )


@router.get("/tolerance-settings")
async def get_tolerance_settings(request: Request, token: str = Depends(get_token)):
    """Variance tolerance values surfaced for the UI."""
    return await proxy_to_service(
        PRODUCTION_SERVICE_URL, "/reconciliation/tolerance-settings", request, token
    )


@router.put("/tolerance-settings")
async def put_tolerance_settings(request: Request, token: str = Depends(get_token)):
    """Owner/Admin only — upsert the per-plant tolerance row."""
    return await proxy_to_service(
        PRODUCTION_SERVICE_URL, "/reconciliation/tolerance-settings", request, token
    )


# ──────────────────────────────────────────────────────────────────────────
# Month-end close (client 2026-10-28): the page, past months, financial year, sources, notes, close and
# re-open, usage limits. Close / re-open change the closed months, so the dated-write guard cache drops.
# ──────────────────────────────────────────────────────────────────────────


@router.get("/month-end/{view}")
async def get_month_end(view: str, request: Request, token: str = Depends(get_token)):
    if view not in {"overview", "months", "year", "sources", "limits"}:
        return JSONResponse(status_code=404, content={"detail": "Not found"})
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/reconciliation/month-end/{view}", request, token)


@router.put("/month-end/notes")
async def put_month_end_note(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/reconciliation/month-end/notes", request, token)


@router.put("/month-end/limits")
async def put_month_end_limits(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/reconciliation/month-end/limits", request, token)


@router.post("/month-end/{action}")
async def post_month_end(action: str, request: Request, token: str = Depends(get_token)):
    if action not in {"close", "reopen"}:
        return JSONResponse(status_code=404, content={"detail": "Not found"})
    response = await proxy_to_service(PRODUCTION_SERVICE_URL, f"/reconciliation/month-end/{action}", request, token)
    if 200 <= response.status_code < 300:
        await invalidate_books_cache(request.headers.get("X-Plant-ID") or None)
    return response


# ──────────────────────────────────────────────────────────────────────────
# Operations honesty endpoints
# ──────────────────────────────────────────────────────────────────────────


@router.post("/operations/short-close/{job_card_id}")
async def post_short_close(job_card_id: str, request: Request, token: str = Depends(get_token)):
    """Close a job card with a gap, reason code, and decision."""
    response = await proxy_to_service(
        PRODUCTION_SERVICE_URL, f"/operations/short-close/{job_card_id}", request, token
    )
    handoff_events.notify_short_close(response, request, token, job_card_id)
    return response


@router.get("/operations/short-close")
async def list_short_close(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/operations/short-close", request, token)


@router.get("/operations/short-close/holds")
async def list_short_close_holds(request: Request, token: str = Depends(get_token)):
    """List HOLD short-closes still awaiting a final decision (plant-scoped)."""
    return await proxy_to_service(
        PRODUCTION_SERVICE_URL, "/operations/short-close/holds", request, token
    )


@router.post("/operations/short-close/{short_close_id}/resolve-hold")
async def post_resolve_hold(short_close_id: str, request: Request, token: str = Depends(get_token)):
    """Resolve an open HOLD short-close with a final CARRY_FORWARD or SHORT_CLOSE_SO decision."""
    return await proxy_to_service(
        PRODUCTION_SERVICE_URL,
        f"/operations/short-close/{short_close_id}/resolve-hold",
        request,
        token,
    )


@router.post("/operations/downtime")
async def post_downtime(request: Request, token: str = Depends(get_token)):
    response = await proxy_to_service(PRODUCTION_SERVICE_URL, "/operations/downtime", request, token)
    handoff_events.notify_downtime(response, request, token)
    return response


@router.put("/operations/downtime/{downtime_id}")
async def put_downtime(downtime_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(
        PRODUCTION_SERVICE_URL, f"/operations/downtime/{downtime_id}", request, token
    )


@router.get("/operations/downtime")
async def list_downtime(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/operations/downtime", request, token)


@router.get("/operations/downtime/reschedule-queue")
async def get_downtime_reschedule_queue(request: Request, token: str = Depends(get_token)):
    """Downtime rows with affected job cards still needing a reschedule decision."""
    return await proxy_to_service(
        PRODUCTION_SERVICE_URL, "/operations/downtime/reschedule-queue", request, token
    )


@router.put("/operations/downtime/{downtime_id}/reschedule-status")
async def put_downtime_reschedule_status(
    downtime_id: str, request: Request, token: str = Depends(get_token)
):
    """Mark a downtime's reschedule follow-up as DONE or DISMISSED."""
    return await proxy_to_service(
        PRODUCTION_SERVICE_URL,
        f"/operations/downtime/{downtime_id}/reschedule-status",
        request,
        token,
    )


@router.get("/operations/data-entry-lag")
async def get_data_entry_lag(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/operations/data-entry-lag", request, token)


@router.get("/reports/employees")
async def employee_performance(request: Request, token: str = Depends(get_token)):
    """Per operator: runs, made, good, rejected, reject %, flagged QC readings, shifts (owner decision 7)."""
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/reports/employees", request, token)


# ── FG Box QR Audit & Separate FG Audit Ledger ─────────────────────────────────────────────────
@router.api_route("/fg-audits", methods=["GET", "POST"])
async def fg_audits_root(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/production/fg-audits", request, token)


@router.api_route("/fg-audits/{path:path}", methods=["GET", "POST"])
async def fg_audits_subpath(path: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/production/fg-audits/{path}", request, token)


# ── Read-Only Floor WIP Snapshot (Kgs + Live RM-Cost ₹ Valuation) ──────────────────────────────
@router.get("/wip-summary")
async def wip_summary_valued(request: Request, token: str = Depends(get_token)):
    """Read-only Floor WIP snapshot enriched with live RM standard/avg unit costs (₹/kg)."""
    import asyncio
    import httpx

    inventory_url = os.getenv("INVENTORY_SERVICE_URL", "http://127.0.0.1:18005")
    headers = {"Authorization": f"Bearer {token}"}
    plant_id = request.headers.get("X-Plant-ID")
    if plant_id:
        headers["X-Plant-ID"] = plant_id

    async with httpx.AsyncClient(timeout=15.0) as client:
        wip_resp, items_resp = await asyncio.gather(
            client.get(f"{PRODUCTION_SERVICE_URL}/production/wip-summary", headers=headers),
            client.get(f"{inventory_url}/items/", headers=headers),
            return_exceptions=True,
        )

    if isinstance(wip_resp, Exception):
        return JSONResponse(status_code=502, content={"detail": f"Production service error: {wip_resp}"})
    if wip_resp.status_code != 200:
        try:
            err_body = wip_resp.json()
        except Exception:
            err_body = {"detail": wip_resp.text}
        return JSONResponse(status_code=wip_resp.status_code, content=err_body)

    data = wip_resp.json()

    # Build live RM cost index (₹/kg) by exact code, uppercase name fragment, and category average fallback
    cost_by_code: dict[str, float] = {}
    cat_costs: dict[str, list[float]] = {"RAW_PAPER": [], "ADHESIVE": [], "PARCHMENT": []}
    if not isinstance(items_resp, Exception) and items_resp.status_code == 200:
        raw_items = items_resp.json()
        item_list = raw_items if isinstance(raw_items, list) else (raw_items.get("items") or [])
        for it in item_list:
            rate = float(it.get("unit_cost") or 0.0)
            if rate <= 0:
                continue
            code = str(it.get("item_code") or "").strip().upper()
            itype = str(it.get("type") or "").strip().upper()
            if code:
                cost_by_code[code] = rate
            if itype in cat_costs:
                cat_costs[itype].append(rate)

    cat_avg: dict[str, float] = {
        k: (sum(vals) / len(vals) if vals else 0.0) for k, vals in cat_costs.items()
    }
    overall_rm_avg = (
        sum(cat_avg[k] for k in ("RAW_PAPER", "ADHESIVE", "PARCHMENT") if cat_avg[k] > 0)
        / max(1, sum(1 for k in ("RAW_PAPER", "ADHESIVE", "PARCHMENT") if cat_avg[k] > 0))
    )

    stage_val = {"WINDER_TO_OVEN": 0.0, "OVEN_TO_PROCESS": 0.0, "PROCESS_UNBOXED": 0.0}
    total_val = 0.0

    for card in data.get("cards") or []:
        bom_rows = card.pop("bom_materials_per_bamboo", None) or []
        pcs_per_b = max(int(card.get("pcs_per_bamboo") or 1), 1)
        exact_hits = 0
        bom_cost_per_bamboo = 0.0
        for row in bom_rows:
            kg = float(row.get("kg_per_bamboo") or 0.0)
            if kg <= 0:
                continue
            code = str(row.get("code") or "").strip().upper()
            cat = str(row.get("category") or "RAW_PAPER").upper()
            rate = cost_by_code.get(code, 0.0)
            if rate > 0:
                exact_hits += 1
            else:
                rate = cat_avg.get(cat, 0.0) or overall_rm_avg
            bom_cost_per_bamboo += kg * rate

        if bom_cost_per_bamboo > 0:
            cost_per_pc = bom_cost_per_bamboo / pcs_per_b
            basis = "EXACT_RM_COST" if exact_hits == len(bom_rows) else "BLENDED_RM_COST"
        else:
            tube_kg = float(card.get("tube_weight_g") or 0.0) / 1000.0
            paper_avg = cat_avg.get("RAW_PAPER") or overall_rm_avg
            cost_per_pc = tube_kg * paper_avg
            basis = "CATEGORY_AVG_RM_COST" if paper_avg > 0 else "NO_RM_COST_SET"

        w_val = round(float(card.get("winder_wip_pcs") or 0) * cost_per_pc, 2)
        o_val = round(float(card.get("oven_wip_pcs") or 0) * cost_per_pc, 2)
        p_val = round(float(card.get("process_unboxed_pcs") or 0) * cost_per_pc, 2)
        c_val = round(w_val + o_val + p_val, 2)

        card["winder_wip_value_inr"] = w_val
        card["oven_wip_value_inr"] = o_val
        card["process_unboxed_value_inr"] = p_val
        card["est_wip_value_inr"] = c_val
        card["cost_per_pc_inr"] = round(cost_per_pc, 4)
        card["cost_basis"] = basis

        stage_val["WINDER_TO_OVEN"] = round(stage_val["WINDER_TO_OVEN"] + w_val, 2)
        stage_val["OVEN_TO_PROCESS"] = round(stage_val["OVEN_TO_PROCESS"] + o_val, 2)
        stage_val["PROCESS_UNBOXED"] = round(stage_val["PROCESS_UNBOXED"] + p_val, 2)
        total_val = round(total_val + c_val, 2)

    for stg in data.get("stages") or []:
        sk = stg.get("stage_key")
        if sk in stage_val:
            stg["est_value_inr"] = stage_val[sk]

    if "totals" in data:
        data["totals"]["total_est_value_inr"] = total_val
    data["rm_rates_available"] = bool(cost_by_code)
    return data


# ── Controlled Job Card Log Editing (Owner-Approved · 7-Day & Open Stock Count Windows) ────────
@router.get("/job-cards/{card_id}/edit-eligibility")
async def get_job_card_edit_eligibility(card_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/job-cards/{card_id}/edit-eligibility", request, token)


@router.post("/job-cards/{card_id}/edit-requests/preview")
async def preview_job_card_edit(card_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/job-cards/{card_id}/edit-requests/preview", request, token)


@router.post("/job-cards/{card_id}/edit-requests")
async def create_job_card_edit_request(card_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/job-cards/{card_id}/edit-requests", request, token)


@router.get("/job-card-edit-requests")
async def list_job_card_edit_requests(request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, "/job-card-edit-requests", request, token)


@router.post("/job-card-edit-requests/{request_id}/approve")
async def approve_job_card_edit_request(request_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/job-card-edit-requests/{request_id}/approve", request, token)


@router.post("/job-card-edit-requests/{request_id}/reject")
async def reject_job_card_edit_request(request_id: str, request: Request, token: str = Depends(get_token)):
    return await proxy_to_service(PRODUCTION_SERVICE_URL, f"/job-card-edit-requests/{request_id}/reject", request, token)
