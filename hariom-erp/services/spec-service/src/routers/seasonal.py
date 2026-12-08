"""Season commands. Configuration and release authorization share one lock."""
from copy import deepcopy
from datetime import date, datetime
import json
import os
import uuid
import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, text, or_, and_
from sqlalchemy.orm import Session, selectinload
from ..database import get_db
from ..models import SpecificationSheet, RecipeHeader, RecipeLayer, TrialResult
from ..season_models import SeasonState, RuleVersion, OverlayVersion, RecipeBinding, SeasonEvent, SeasonReceipt, ReleaseAuthorization, SpecReadiness
from ..utils.auth import get_current_user, get_current_plant, get_current_plant_scope, apply_plant_scope, require_role
from .. import spec_math
from ..calculators import generate_bom, calculate_yield, calculate_weights
from ..packing import packing_blockers
from ..provisional import provisional_blockers, provisional_open, provisional_until
from .specs import SpecCreate, SpecUpdate, _serialize_spec, _dynamic_field_map, _upsert_dynamic_values, _upsert_compat_dynamic_values, _compat_dynamic_values_from_payload, _validate_recipe_profile_limits, _replacement_spec_from_payload, _merged_dynamic_fields_for_replacement, _enforce_live_spec_edit_lock
from ..final_limits import merge_canonical_into_payload
from ..reasons import ReasonChoice, reason_input, resolve_reason, token_of
from season_quality import SEASONS, RuleError, initial_rules, validate_rules, resolve_profile, fingerprint, potentially_loosens

router = APIRouter(tags=["seasonal manufacturing"])


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=8, max_length=100)
    expected_version: int | None = None
    note: str = ""
    # Commands that ask "why" (publish QC rules, overrides, spec-sheet QC values, recipe revisions, season
    # switch) take a code from Masters › Reason codes (owner decision 4, 1 Nov 2026) and an optional note.
    reason_code: str | None = Field(default=None, max_length=80)
    reason_note: str | None = Field(default=None, max_length=1000)


class RuleDraft(Command):
    rules: list[dict]


class Switch(Command):
    to: str
    preview_fingerprint: str
    acknowledge_blocked:bool=False


class Document(Command):
    spec: dict
    recipes: dict[str, dict] = Field(default_factory=dict)
    trial: dict | None = None


class RecipeEdit(Command):
    layers: list[dict]
    sheet_rows: list[dict] = Field(default_factory=list)
    confirm: bool = False


class OverlayDraft(RuleDraft):
    target_type: str
    target_id: uuid.UUID
    season: str


class Authorize(Command):
    quantity: int = Field(gt=0,strict=True)
    sales_order_line_id: uuid.UUID


class AuthorizationAck(Command):
    job_card_id:uuid.UUID
    bundle_hash:str


def season_key(value):
    if value not in SEASONS:
        raise HTTPException(422, "Season must be ROY or MONSOON")
    return value


def lock_state(db):
    db.execute(text("INSERT INTO production_season_state (id,active_season,epoch) VALUES ('ORGANIZATION','ROY',1) ON CONFLICT (id) DO NOTHING"))
    return db.query(SeasonState).filter_by(id="ORGANIZATION").with_for_update().one()


def checked_rules(rows, overlay=False):
    try:
        return validate_rules(rows, overlay=overlay)
    except RuleError as exc:
        raise HTTPException(422, str(exc)) from exc


def receipt(db, key, payload):
    prior = db.query(SeasonReceipt).filter_by(operation_key=key).first()
    digest = fingerprint(jsonable_encoder(payload))
    if prior:
        if prior.fingerprint != digest:
            raise HTTPException(409, "Request key was already used for a different command")
        return prior.response
    return None


def reason_choice(payload, category, user, what, plant=None, required=True) -> ReasonChoice | None:
    """The reason picked for this command (owner decision 4). Free text in ``note`` alone is never enough:
    a required reason needs a code, and an optional one typed without a code is refused."""
    code, note = reason_input(payload, note_keys=("reason_note",))
    if not code and not required and str(getattr(payload, "note", "") or "").strip():
        raise HTTPException(422, f"Choose a reason for {what} from the list (Masters › Reason codes).")
    return resolve_reason(category=category, code=code, note=note, plant_id=plant, token=token_of(user), required=required, what=what)


def complete(db, key, payload, response, user, action, note="", spec_ids=None, reason: ReasonChoice | None = None):
    result = jsonable_encoder(response)
    db.add(SeasonReceipt(operation_key=key, fingerprint=fingerprint(jsonable_encoder(payload)), response=result))
    db.add(SeasonEvent(action=action, actor=str(user["sub"]), note=reason.text if reason else note, payload=result,
                       reason_code=reason.code if reason else None, reason_label=reason.label if reason else None,
                       reason_note=reason.note if reason else None))
    db.flush()
    if action not in ("production_season_switched","season_release_authorized","season_release_acknowledged"):
        # Spec-scoped commands refresh only the specs they touched.
        refresh_readiness(db, spec_ids)
    db.commit()
    return result


def version_check(actual, expected):
    if expected is None or actual != expected:
        raise HTTPException(409, {"code": "STALE_VERSION", "current_version": actual, "message": "Refresh before changing this record"})


def rule_dict(row):
    return {"id": str(row.id), "season": row.season, "version": row.version, "status": row.status, "rules": row.rules, "fingerprint": row.fingerprint, "row_version": row.row_version, "change_note": row.change_note, "created_by": row.created_by, "created_at": row.created_at, "published_by": row.published_by, "published_at": row.published_at}


def published_rules(db, season):
    row = db.query(RuleVersion).filter_by(scope_id="ORGANIZATION", season=season, status="PUBLISHED").first()
    if not row:
        raise HTTPException(409, {"code": "QC_RULES_NOT_PUBLISHED", "season": season, "message": "QC must publish the seasonal rules"})
    return row


def overlays_for(db, spec, season):
    rows = db.query(OverlayVersion).filter(OverlayVersion.plant_id == spec.plant_id, OverlayVersion.status == "PUBLISHED", OverlayVersion.season.in_(["BOTH", season]), or_(and_(OverlayVersion.target_type=="CUSTOMER", OverlayVersion.target_id==spec.customer_id), and_(OverlayVersion.target_type=="SPEC", OverlayVersion.target_id==(spec.lineage_id or spec.id)))).all()
    selected = [r for r in rows if r.target_type == "CUSTOMER" and r.target_id == spec.customer_id or r.target_type == "SPEC" and r.target_id == (spec.lineage_id or spec.id)]
    selected.sort(key=lambda r: (0 if r.target_type == "CUSTOMER" else 1, 0 if r.season == "BOTH" else 1))
    return [{"id": str(r.id), "version": r.version, "rows": r.rules, "parent_fingerprint":r.parent_fingerprint} for r in selected]


def spec_values(spec, db):
    data = _serialize_spec(spec)
    data["mandrel_diameter_mm"] = spec.mandrel_diameter_mm
    length = calculate_yield(str(spec.id), None, db)
    data["selected_bamboo_length_mm"] = length.get("selected_bamboo_length_mm") or length.get("bamboo_max_length_mm")
    dynamic = _dynamic_field_map(spec)
    if not data["selected_bamboo_length_mm"]:
        profile = data.get("profile") or {}
        data["selected_bamboo_length_mm"] = (profile.get("manufacturing") or {}).get("selected_bamboo_length_mm") or dynamic.get("selected_bamboo_length_mm")
    return data


def resolved(db, spec, season, rules=None):
    row = rules or published_rules(db, season)
    dynamic = _dynamic_field_map(spec)
    overlays=overlays_for(db,spec,season)
    profile=resolve_profile(spec_values(spec, db), row.rules, overlays, season=season, provenance={"rule_set_id": str(row.id), "rule_set_version": row.version, "overlays":[{"id":o["id"],"version":o["version"]} for o in overlays]}, notching=bool(dynamic.get("notch_type") or dynamic.get("notch_depth_mm")))
    for overlay in overlays:
        stored=db.get(OverlayVersion,uuid.UUID(overlay["id"]))
        try:
            parent=overlay_parent_basis(db,stored)
        except HTTPException:
            parent=None
        if stored.parent_fingerprint!=parent:
            profile["conflicts"].append({"overlay_id":overlay["id"],"message":"Overlay parent changed; publish a reviewed revision"})
    profile["fingerprint"]=fingerprint({k:v for k,v in profile.items() if k!="fingerprint"})
    return profile


def overlay_parent_basis(db,row):
    seasons=[s for s in SEASONS if row.season in (s,"BOTH")]
    parents=[]
    for season in seasons:
        base=published_rules(db,season)
        # Stable ordered parent heads: global, customer general, customer season,
        # spec general. Exclude this scope and all later precedence levels.
        heads=db.query(OverlayVersion).filter_by(plant_id=row.plant_id,status="PUBLISHED").all()
        affected=db.query(SpecificationSheet).filter_by(plant_id=row.plant_id,active=True)
        affected=affected.filter(SpecificationSheet.customer_id==row.target_id) if row.target_type=="CUSTOMER" else affected.filter(SpecificationSheet.lineage_id==row.target_id)
        customer_ids={s.customer_id for s in affected.all()}
        relevant=[]
        for head in heads:
            if head.target_type==row.target_type and head.target_id==row.target_id and head.season==row.season:continue
            if row.target_type=="CUSTOMER":
                include=head.target_type=="CUSTOMER" and head.target_id==row.target_id and row.season!="BOTH" and head.season=="BOTH"
            else:
                include=head.target_type=="CUSTOMER" and head.target_id in customer_ids and head.season in ("BOTH",season) or head.target_type=="SPEC" and head.target_id==row.target_id and row.season!="BOTH" and head.season=="BOTH"
            if include:relevant.append((str(head.id),head.fingerprint))
        parents.append((season,base.fingerprint,sorted(relevant)))
    return fingerprint(parents)


def load_spec(db, spec_id, plant_id, lock=False):
    query = db.query(SpecificationSheet).filter_by(id=spec_id, plant_id=plant_id)
    if lock:
        query = query.with_for_update()
    spec = query.first()
    if not spec:
        raise HTTPException(404, "Specification not found")
    return spec


def recipe_content_hash(layers,rows,notes):
    # Geometry and calculated mass belong to the specification revision, not
    # the independently versioned paper selection. Freeze master labels too.
    return fingerprint({"layers":layers,"rows":[{k:r.get(k) for k in ("paper_id","code","variety","gsm","bfPerPly","bulkFactor","plyCount","positionsText")} for r in rows],"notes":notes})


def recipe_hash(recipe):
    return recipe_content_hash([{"ply_no": l.ply_no, "paper_id": str(l.paper_id), "gsm_snapshot": l.gsm_snapshot, "bf_snapshot": l.bf_snapshot, "bulk_snapshot": l.bulk_snapshot} for l in sorted(recipe.layers, key=lambda l: l.ply_no)],recipe.sheet_rows or [],recipe.notes)


def recipe_dict(recipe):
    return {"id": str(recipe.id), "season": recipe.season, "season_revision": recipe.season_revision, "version": recipe.version, "status": recipe.status, "row_version": recipe.row_version, "content_hash": recipe.content_hash, "notes": recipe.notes, "change_note": recipe.change_note, "created_by": recipe.created_by, "created_at": recipe.created_at, "approved_by": recipe.approved_by, "sheet_rows": recipe.sheet_rows or [], "layers": [{"ply_no": l.ply_no, "paper_id": str(l.paper_id), "gsm_snapshot": l.gsm_snapshot, "bf_snapshot": l.bf_snapshot, "bulk_snapshot": l.bulk_snapshot} for l in sorted(recipe.layers, key=lambda l: l.ply_no)]}


def confirmation_hash(spec, recipe):
    return fingerprint({"content": recipe.content_hash, "spec_revision": spec.write_revision, "mandrel": spec.mandrel_diameter_mm})


def document_dict(db, spec):
    recipes = {}
    for binding in db.query(RecipeBinding).filter_by(spec_id=spec.id).all():
        recipe = db.get(RecipeHeader, binding.recipe_id)
        draft = db.get(RecipeHeader, binding.draft_recipe_id) if binding.draft_recipe_id else None
        confirmed=binding.confirmed_hash == confirmation_hash(spec, draft or recipe) or (not draft and binding.approved and binding.approved_context == confirmation_hash(spec,recipe))
        recipes[binding.season] = {**recipe_dict(recipe), "confirmed": confirmed, "approved": binding.approved, "draft": recipe_dict(draft) if draft else None}
    return {"spec": {**_serialize_spec(spec), "seasonal_model": spec.seasonal_model, "lineage_id": str(spec.lineage_id or spec.id)}, "recipes": recipes}


def recipe_blockers(recipe, db, spec=None):
    problems = []
    distinct = len({l.paper_id for l in recipe.layers})
    if not spec_math.RECIPE_MIN_PAPERS <= distinct <= spec_math.RECIPE_MAX_PAPERS:
        problems.append(f"Select {spec_math.RECIPE_MIN_PAPERS}–{spec_math.RECIPE_MAX_PAPERS} distinct papers")
    if not 1 <= len(recipe.layers) <= spec_math.RECIPE_MAX_PLIES:
        problems.append("Invalid ply count")
    if not problems:
        current=spec or recipe.specification
        try:
            preview=spec_math.compute_preview(mandrel_od_mm=float(current.mandrel_diameter_mm or (float(current.id_min_mm)+float(current.id_max_mm))/2), tube_length_mm=(float(current.length_min_mm)+float(current.length_max_mm))/2, papers=[spec_math.RecipePaper(paper_id=str(l.paper_id),gsm=float(l.gsm_snapshot),bulk=float(l.bulk_snapshot or 1),ply_count=1) for l in sorted(recipe.layers,key=lambda l:l.ply_no)],target_dry_g=float(current.target_tube_weight),adhesive_percent=float(current.adhesive_percent),parchment_percent=float(current.parchment_percent or 0),moisture_loss_percent=float(current.moisture_loss_percent),parchment_allowed=bool(current.parchment_allowed))
            if not preview.validation.delta_ok:problems.append(f"Modelled dry-weight delta {preview.validation.delta_g:+.2f} g exceeds {spec_math.DELTA_ABS_G} g")
        except (ValueError,TypeError):problems.append("Recipe geometry is incomplete")
    return problems


def refresh_readiness(db, spec_ids=None):
    """Write-time projection; list filters and counts do not run recipe HTTP/math."""
    query=db.query(SpecificationSheet).filter_by(seasonal_model=True).options(selectinload(SpecificationSheet.dynamic_values))
    if spec_ids is not None:
        query=query.filter(SpecificationSheet.id.in_([i for i in spec_ids if i]))
    for spec in query.all():
        bindings={b.season:b for b in db.query(RecipeBinding).filter_by(spec_id=spec.id).all()}
        common=common_release_blockers(spec)
        for season in SEASONS:
            # Mirrors authorize_release: what would stop a job card being released now.
            blockers=[];warnings=[];binding=bindings.get(season);recipe=db.get(RecipeHeader,binding.recipe_id) if binding else None
            confirmed=bool(recipe and binding.confirmed_hash==confirmation_hash(spec,recipe))
            if not spec.active or spec.status!="approved":blockers.append("Specification approval required")
            blockers.extend(common)
            if not binding or not binding.approved:blockers.append("Season recipe approval required")
            elif recipe and binding.approved_context!=confirmation_hash(spec,recipe):blockers.append("Approve the selected recipe for the current specification")
            if recipe:
                for problem in recipe_blockers(recipe,db,spec):
                    # The weight model is a design check before approval; an approved recipe keeps it as a warning.
                    (warnings if binding and binding.approved and problem.startswith("Modelled dry-weight") else blockers).append(problem)
            else:blockers.append("Recipe missing")
            if season=="MONSOON" and not confirmed and not (binding and binding.approved):blockers.append("Monsoon confirmation required")
            qc_ready=False
            try:
                profile=resolved(db,spec,season);qc_ready=not profile["unresolved"] and not profile["conflicts"]
                if not qc_ready:blockers.append("QC references or overlay approval need attention")
            except (HTTPException,ValueError,RuleError):blockers.append("Season QC rules are not ready")
            row=db.get(SpecReadiness,(spec.id,season))
            if not row:row=SpecReadiness(spec_id=spec.id,season=season);db.add(row)
            row.ready=not blockers;row.details={"recipe_revision":recipe.season_revision if recipe else None,"recipe_approved":bool(binding and binding.approved),"draft_pending":bool(binding and binding.draft_recipe_id),"confirmed":confirmed,"qc_ready":qc_ready,"blockers":blockers,"warnings":warnings};row.updated_at=datetime.utcnow()


@router.get("/specs/summary")
def spec_summary(search:str="",status:str="all",view:str="active",season:str="ROY",readiness:str="all",customer_id:uuid.UUID|None=None,offset:int=Query(0,ge=0),limit:int=Query(25,ge=1,le=100),db:Session=Depends(get_db),scope:dict=Depends(get_current_plant_scope),user:dict=Depends(get_current_user)):
    season_key(season)
    query=apply_plant_scope(db.query(SpecificationSheet).outerjoin(SpecReadiness,and_(SpecReadiness.spec_id==SpecificationSheet.id,SpecReadiness.season==season)),SpecificationSheet.plant_id,scope)
    query=query.filter(SpecificationSheet.active==(view!="disabled"))
    if search.strip():
        term="%"+search.strip()+"%"
        query=query.filter(or_(SpecificationSheet.customer_name.ilike(term),SpecificationSheet.customer_name_snapshot.ilike(term),SpecificationSheet.tube_size_id.cast(__import__("sqlalchemy").String).ilike(term),SpecificationSheet.id.cast(__import__('sqlalchemy').String).ilike(term)))
    if customer_id:query=query.filter(SpecificationSheet.customer_id==customer_id)
    facets=dict(query.with_entities(SpecificationSheet.status,func.count(SpecificationSheet.id)).group_by(SpecificationSheet.status).all())
    if status!="all":query=query.filter(SpecificationSheet.status==status)
    if readiness=="ready":query=query.filter(SpecReadiness.ready==True)
    elif readiness=="blocked":query=query.filter(or_(SpecReadiness.ready==False,SpecReadiness.spec_id==None))
    total=query.count()
    rows=query.order_by(SpecificationSheet.updated_at.desc(),SpecificationSheet.id).offset(offset).limit(limit).all()
    projections={(r.spec_id,r.season):r for r in db.query(SpecReadiness).filter(SpecReadiness.spec_id.in_([r.id for r in rows])).all()}
    items=[]
    for spec in rows:
        seasons={s:({"ready":projections[(spec.id,s)].ready,**projections[(spec.id,s)].details} if (spec.id,s) in projections else {"ready":False,"blockers":["Seasonal configuration required"]}) for s in SEASONS}
        items.append({"id":str(spec.id),"plant_id":spec.plant_id,"customer_name":spec.customer_name_snapshot or spec.customer_name,"customer_id":str(spec.customer_id) if spec.customer_id else None,"tube_size_id":spec.tube_size_id,"version":spec.version,"status":spec.status,"write_revision":spec.write_revision,"updated_at":spec.updated_at,"required_cs":spec.required_cs,"target_tube_weight":spec.target_tube_weight,"id_min_mm":spec.id_min_mm,"id_max_mm":spec.id_max_mm,"od_min_mm":spec.od_min_mm,"od_max_mm":spec.od_max_mm,"length_min_mm":spec.length_min_mm,"length_max_mm":spec.length_max_mm,"seasonal_model":spec.seasonal_model,"seasons":seasons})
        items[-1]["active"]=spec.active
        if not spec.seasonal_model:
            items[-1]["qc_profile"]=spec.qc_profile
    return {"items":items,"total":total,"facets":facets,"offset":offset,"limit":limit,"season":season}


class BulkConfirm(Command):
    specifications:list[dict]=Field(min_length=1,max_length=100)


@router.post("/season/confirm-monsoon")
def bulk_confirm(payload:BulkConfirm,db:Session=Depends(get_db),plant:str=Depends(get_current_plant),user:dict=Depends(require_role(["Owner","Admin"]))):
    lock_state(db);key=f"bulk-confirm:{plant}:{payload.request_id}";prior=receipt(db,key,payload.model_dump())
    if prior:return prior
    result=[]
    for item in sorted(payload.specifications,key=lambda s:s["id"]):
        spec=load_spec(db,uuid.UUID(item["id"]),plant,True);version_check(spec.write_revision,item.get("expected_version"))
        binding=db.query(RecipeBinding).filter_by(spec_id=spec.id,season="MONSOON").first()
        if not binding:raise HTTPException(409,"Monsoon recipe missing")
        recipe=db.get(RecipeHeader,binding.draft_recipe_id or binding.recipe_id);blockers=recipe_blockers(recipe,db,spec)
        if blockers:raise HTTPException(409,{"spec_id":str(spec.id),"blockers":blockers})
        binding.confirmed_hash=confirmation_hash(spec,recipe);binding.confirmed_by=user["sub"];binding.confirmed_at=datetime.utcnow();result.append(str(spec.id))
    return complete(db,key,payload.model_dump(),{"confirmed":result},user,"monsoon_bulk_confirmed",payload.note,spec_ids=[uuid.UUID(i) for i in result])


@router.get("/season")
def read_season(db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    row = db.get(SeasonState, "ORGANIZATION")
    return {"scope": "Both plants", "active_season": row.active_season if row else "ROY", "epoch": row.epoch if row else 0, "switched_by": row.switched_by if row else None, "switched_at": row.switched_at if row else None, "initialized": bool(row)}


@router.post("/season/bootstrap")
def bootstrap(payload: Command, db: Session = Depends(get_db), user: dict = Depends(require_role(["QC", "Admin", "Owner"]))):
    state = lock_state(db)
    key = f"bootstrap:{payload.request_id}"
    prior = receipt(db, key, payload.model_dump())
    if prior: return prior
    ensure_default_rules(db, actor=str(user["sub"]))
    state = lock_state(db)
    return complete(db, key, payload.model_dump(), {"initialized": True, "active_season": state.active_season, "epoch": state.epoch}, user, "season_initialized")


def _legacy_winder_cs(row):
    """The first shipped template had winding C.S. min = C.S./2.5 + 10 (a zero-width band)."""
    if (row.get("stage"), row.get("parameter")) != ("WINDER", "cs"):
        return False
    lower = row.get("lower") or []
    try:
        return len(lower) == 1 and lower[0].get("ref") == "CUSTOMER_CS" and float(lower[0].get("factor", 1)) == 0.4 and float(lower[0].get("offset", 0)) == 10
    except (TypeError, ValueError):
        return False


def corrected_rules(rows):
    fixed = deepcopy(rows)
    changed = False
    for row in fixed:
        if _legacy_winder_cs(row):
            row["lower"] = [{"ref": "CUSTOMER_CS", "factor": 0.4, "offset": -10}]
            changed = True
    return fixed, changed


def ensure_default_rules(db, actor="system"):
    """The client's seasonal rules are published and active for both seasons.

    Later edits stay versioned (draft -> publish). Idempotent; safe at every start.
    """
    lock_state(db)
    published_now = []
    for season in SEASONS:
        published = db.query(RuleVersion).filter_by(scope_id="ORGANIZATION", season=season, status="PUBLISHED").first()
        draft = db.query(RuleVersion).filter_by(scope_id="ORGANIZATION", season=season, status="DRAFT").first()
        if draft:
            rows, fixed = corrected_rules(draft.rules)
            if fixed:
                draft.rules, draft.fingerprint = rows, fingerprint(rows)
                draft.row_version += 1
        if published:
            rows, fixed = corrected_rules(published.rules)
            if not fixed:
                continue
            note = "Client rule correction: required winding C.S. = customer C.S. / 2.5 within ±10"
        else:
            rows = None
            if draft:
                try:
                    rows = validate_rules(draft.rules)
                except RuleError:
                    rows = None
            if rows is not None:
                draft.status = "PUBLISHED"; draft.published_at = datetime.utcnow(); draft.published_by = actor
                draft.change_note = draft.change_note or "Client default seasonal QC rules"
                db.flush(); published_now.append(rule_dict(draft))
                continue
            rows = initial_rules()
            note = "Client default seasonal QC rules (active by default; edit and publish a new version to change)"
        head = db.query(func.max(RuleVersion.version)).filter_by(scope_id="ORGANIZATION", season=season).scalar() or 0
        if draft:
            # Keep the open draft the newest version in history.
            draft.version = head + 2
            db.flush()
        if published:
            published.status = "SUPERSEDED"
            db.flush()
        row = RuleVersion(season=season, version=head + 1, status="PUBLISHED", rules=rows, fingerprint=fingerprint(rows), change_note=note, created_by=actor, published_by=actor, published_at=datetime.utcnow())
        db.add(row); db.flush()
        published_now.append(rule_dict(row))
    if published_now:
        db.add(SeasonEvent(action="qc_rules_published", actor=actor, note="Client default seasonal QC rules active", payload=jsonable_encoder(published_now)))
        db.flush()
        refresh_readiness(db)
    db.commit()
    return published_now


@router.get("/qc-rules")
def read_rules(season: str = "ROY", db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    season_key(season)
    rows = db.query(RuleVersion).filter_by(season=season).order_by(RuleVersion.version.desc()).limit(100).all()
    return {"season": season, "versions": [rule_dict(r) for r in rows], "published": next((rule_dict(r) for r in rows if r.status == "PUBLISHED"), None), "draft": next((rule_dict(r) for r in rows if r.status == "DRAFT"), None)}


@router.put("/qc-rules/draft")
def save_rules(payload: RuleDraft, season: str, db: Session = Depends(get_db), user: dict = Depends(require_role(["QC", "Admin", "Owner"]))):
    season_key(season); lock_state(db)
    key = f"rules:{season}:{payload.request_id}"
    prior = receipt(db, key, payload.model_dump())
    if prior: return prior
    why = reason_choice(payload, "QC_RULE_CHANGE", user, "this QC rule change", required=False)
    note = why.text if why else ""
    rows = checked_rules(payload.rules)
    draft = db.query(RuleVersion).filter_by(season=season, status="DRAFT").first()
    if draft:
        version_check(draft.row_version, payload.expected_version)
        draft.rules, draft.fingerprint = rows, fingerprint(rows)
        draft.row_version += 1
        draft.change_note = note
    else:
        head = db.query(func.max(RuleVersion.version)).filter_by(season=season).scalar() or 0
        draft = RuleVersion(season=season, version=head+1, rules=rows, fingerprint=fingerprint(rows), change_note=note, created_by=user["sub"])
        db.add(draft); db.flush()
    return complete(db, key, payload.model_dump(), rule_dict(draft), user, "qc_rule_draft_saved", note, reason=why)


def impact(db, season, candidate):
    specs = db.query(SpecificationSheet).filter_by(active=True, seasonal_model=True).options(selectinload(SpecificationSheet.dynamic_values)).all()
    blocked = []
    for spec in specs:
        try:
            profile = resolved(db, spec, season, candidate)
        except (ValueError, TypeError, RuleError) as exc:
            # One incomplete specification must not stop a rule publication.
            blocked.append({"spec_id": str(spec.id), "customer": spec.customer_name, "plant_id": spec.plant_id, "unresolved": [{"message": f"Specification data incomplete: {exc}"}], "conflicts": []})
            continue
        if profile["unresolved"] or profile["conflicts"]:
            blocked.append({"spec_id": str(spec.id), "customer": spec.customer_name, "plant_id": spec.plant_id, "unresolved": profile["unresolved"], "conflicts": profile["conflicts"]})
    return {"specs_checked": len(specs), "blocked_count": len(blocked), "blocked": blocked[:50]}


@router.post("/qc-rules/draft/impact")
def rule_impact(season: str, db: Session = Depends(get_db), user: dict = Depends(require_role(["QC", "Admin", "Owner"]))):
    season_key(season)
    draft = db.query(RuleVersion).filter_by(season=season, status="DRAFT").first()
    if not draft: raise HTTPException(404, "No draft")
    return impact(db, season, draft)


@router.post("/qc-rules/draft/publish")
def publish_rules(payload: Command, season: str, db: Session = Depends(get_db), user: dict = Depends(require_role(["QC", "Admin", "Owner"]))):
    season_key(season); lock_state(db)
    key = f"publish:{season}:{payload.request_id}"
    prior = receipt(db, key, payload.model_dump())
    if prior: return prior
    why = reason_choice(payload, "QC_RULE_CHANGE", user, "publishing these QC rules")
    draft = db.query(RuleVersion).filter_by(season=season, status="DRAFT").first()
    if not draft: raise HTTPException(404, "No draft")
    version_check(draft.row_version, payload.expected_version)
    checked_rules(draft.rules)
    report = impact(db, season, draft)
    for old in db.query(RuleVersion).filter_by(season=season, status="PUBLISHED").all(): old.status = "SUPERSEDED"
    db.flush()
    draft.status = "PUBLISHED"; draft.published_at = datetime.utcnow(); draft.published_by = user["sub"]; draft.change_note = why.text
    return complete(db, key, payload.model_dump(), {"published": rule_dict(draft), "impact": report}, user, "qc_rules_published", why.text, reason=why)


@router.get("/qc-overlays")
def read_overlays(db: Session = Depends(get_db), scope: dict = Depends(get_current_plant_scope), user: dict = Depends(get_current_user)):
    rows = apply_plant_scope(db.query(OverlayVersion), OverlayVersion.plant_id, scope).order_by(OverlayVersion.created_at.desc()).limit(200).all()
    return [{"id": str(r.id), "target_type": r.target_type, "target_id": str(r.target_id), "season": r.season, "version": r.version, "status": r.status, "rules": r.rules, "row_version": r.row_version, "reason": r.reason, "loosens": r.loosens, "published_by": r.published_by} for r in rows]


@router.put("/qc-overlays/draft")
def save_overlay(payload: OverlayDraft, db: Session = Depends(get_db), plant: str = Depends(get_current_plant), user: dict = Depends(require_role(["QC", "Admin", "Owner"]))):
    if payload.target_type not in ("CUSTOMER", "SPEC") or payload.season not in (*SEASONS, "BOTH"):
        raise HTTPException(422, "Invalid overlay scope")
    why = reason_choice(payload, "QC_RULE_CHANGE", user, "this customer / spec override", plant=plant)
    key=f"overlay:{plant}:{payload.request_id}"
    prior=receipt(db,key,payload.model_dump())
    if prior:return prior
    if payload.target_type == "SPEC":
        if not db.query(SpecificationSheet).filter(SpecificationSheet.plant_id == plant, SpecificationSheet.lineage_id == payload.target_id).first(): raise HTTPException(404, "Spec lineage not found in this plant")
    else:
        url = os.getenv("MASTERDATA_SERVICE_URL", "http://127.0.0.1:18002")
        try:response = httpx.get(f"{url}/master/customers/{payload.target_id}", headers={"Authorization": f"Bearer {user.get('token','')}", "X-Plant-ID": plant}, timeout=8)
        except httpx.HTTPError as exc:raise HTTPException(503,"Could not validate the selected customer") from exc
        if response.status_code != 200: raise HTTPException(404, "Customer not found in this plant")
    lock_state(db)
    key=f"overlay:{plant}:{payload.request_id}"; prior=receipt(db,key,payload.model_dump())
    if prior: return prior
    query = db.query(OverlayVersion).filter_by(plant_id=plant, target_type=payload.target_type, target_id=payload.target_id, season=payload.season)
    row = query.filter_by(status="DRAFT").first()
    rules=checked_rules(payload.rules, True)
    if row:
        version_check(row.row_version,payload.expected_version); row.row_version+=1; row.rules=rules; row.reason=why.text; row.fingerprint=fingerprint(rules)
    else:
        row=OverlayVersion(plant_id=plant,target_type=payload.target_type,target_id=payload.target_id,season=payload.season,version=(query.with_entities(func.max(OverlayVersion.version)).scalar() or 0)+1,rules=rules,fingerprint=fingerprint(rules),reason=why.text,created_by=user["sub"])
        db.add(row); db.flush()
    return complete(db,key,payload.model_dump(),{"id":str(row.id),"row_version":row.row_version},user,"qc_overlay_saved",why.text,reason=why)


@router.post("/qc-overlays/{overlay_id}/publish")
def publish_overlay(overlay_id: uuid.UUID, payload: Command, db: Session=Depends(get_db), plant: str=Depends(get_current_plant), user: dict=Depends(require_role(["QC","Admin","Owner"]))):
    lock_state(db); key=f"overlay-publish:{plant}:{payload.request_id}"; prior=receipt(db,key,payload.model_dump())
    if prior: return prior
    # Publishing carries the reason the draft was saved with (row.reason); a code sent here is checked too.
    code, extra = reason_input(payload, note_keys=("reason_note",))
    why = resolve_reason(category="QC_RULE_CHANGE", code=code, note=extra, plant_id=plant, token=token_of(user), required=False, what="publishing this override")
    row=db.query(OverlayVersion).filter_by(id=overlay_id,plant_id=plant,status="DRAFT").first()
    if not row: raise HTTPException(404,"Draft overlay not found")
    version_check(row.row_version,payload.expected_version)
    parents=[published_rules(db,s) for s in SEASONS if row.season in (s,"BOTH")]
    parent_rows=[p.rules for p in parents]
    for head in db.query(OverlayVersion).filter_by(plant_id=plant,status="PUBLISHED").all():
        if head.id!=row.id and (head.target_id==row.target_id or row.target_type=="SPEC" and head.target_type=="CUSTOMER"):
            parent_rows.append(head.rules)
    row.loosens=any(potentially_loosens(p,row.rules) for p in parent_rows)
    if row.loosens and not ({"Owner","Admin"}&set(user.get("roles",[]))): raise HTTPException(403,"Potentially loosening overrides require Owner/Admin approval")
    for old in db.query(OverlayVersion).filter_by(plant_id=plant,target_type=row.target_type,target_id=row.target_id,season=row.season,status="PUBLISHED").all(): old.status="SUPERSEDED"
    db.flush(); row.status="PUBLISHED"; row.parent_fingerprint=overlay_parent_basis(db,row); row.published_by=user["sub"]; row.published_at=datetime.utcnow()
    return complete(db,key,payload.model_dump(),{"id":str(row.id),"status":row.status,"loosens":row.loosens},user,"qc_overlay_published",why.text if why else row.reason or "",reason=why)


@router.get("/specs/{spec_id}/qc-resolved")
def read_resolved(spec_id: uuid.UUID, season: str="ROY", db: Session=Depends(get_db), plant: dict=Depends(get_current_plant_scope), user: dict=Depends(get_current_user)):
    return resolved(db,load_visible_spec(db,spec_id,plant),season_key(season))


@router.get("/specs/{spec_id}/season-document")
def read_document(spec_id: uuid.UUID, db: Session=Depends(get_db), plant: dict=Depends(get_current_plant_scope), user: dict=Depends(get_current_user)):
    return document_dict(db,load_visible_spec(db,spec_id,plant))


def spec_sheet_overlay(db,spec):
    return db.query(OverlayVersion).filter_by(plant_id=spec.plant_id,target_type="SPEC",target_id=spec.lineage_id or spec.id,season="BOTH",status="PUBLISHED").first()


def constant_bound(terms):
    """A spec-sheet value is a single fixed number; anything else is a formula override."""
    if not terms:return None,False
    if len(terms)==1 and terms[0].get("ref")=="CONST":
        try:return float(terms[0].get("offset",0)),False
        except (TypeError,ValueError):return None,True
    return None,True


def qc_overview_dict(db,spec):
    overlay=spec_sheet_overlay(db,spec)
    sources={}
    for row in db.query(OverlayVersion).filter(OverlayVersion.plant_id==spec.plant_id,OverlayVersion.status=="PUBLISHED").all():
        sources[str(row.id)]="SPEC_SHEET" if overlay and row.id==overlay.id else ("CUSTOMER" if row.target_type=="CUSTOMER" else "SPEC_OVERRIDE")
    values=[]
    for row in (overlay.rules if overlay else []):
        low,low_formula=constant_bound(row.get("lower"));high,high_formula=constant_bound(row.get("upper"))
        values.append({"stage":row["stage"],"parameter":row["parameter"],"label":row.get("label"),"unit":row.get("unit"),"min":low,"max":high,"formula":low_formula or high_formula})
    seasons={}
    for season in SEASONS:
        try:profile=resolved(db,spec,season)
        except HTTPException as exc:
            seasons[season]={"error":exc.detail if isinstance(exc.detail,str) else (exc.detail or {}).get("message","Season QC rules are not published"),"parameters":[]}
            continue
        except (ValueError,TypeError,RuleError) as exc:
            seasons[season]={"error":f"Specification data is incomplete: {exc}","parameters":[]}
            continue
        parameters=[]
        for stage in ("WINDER","OVEN","PROCESS"):
            for rule in profile["stages"].get(stage,{}).get("parameters",[]):
                parameters.append({"stage":stage,"parameter":rule["code"],"label":rule["label"],"unit":rule["unit"],"mode":rule["mode"],"min":rule["min"],"max":rule["max"],"dynamic":rule.get("dynamic",False),"lower":rule.get("lower") if rule.get("dynamic") else None,"upper":rule.get("upper") if rule.get("dynamic") else None,"min_readings":rule["min_readings"],"applicable":rule["applicable"],"source":sources.get(str(rule.get("overlay_id")),"GLOBAL") if rule.get("overlay_id") else "GLOBAL","overlay_version":rule.get("overlay_version")})
        seasons[season]={"rule_set_version":profile["provenance"].get("rule_set_version"),"parameters":parameters,"unresolved":profile["unresolved"],"conflicts":profile["conflicts"]}
    return {"spec_id":str(spec.id),"lineage_id":str(spec.lineage_id or spec.id),"seasonal_model":bool(spec.seasonal_model),"overlay":{"id":str(overlay.id),"version":overlay.version,"reason":overlay.reason,"published_by":overlay.published_by,"published_at":overlay.published_at} if overlay else None,"values":values,"seasons":seasons}


@router.get("/specs/{spec_id}/qc-overview")
def read_qc_overview(spec_id: uuid.UUID,db: Session=Depends(get_db),plant: dict=Depends(get_current_plant_scope),user: dict=Depends(get_current_user)):
    return qc_overview_dict(db,load_visible_spec(db,spec_id,plant))


class SpecQcValue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stage: str
    parameter: str
    min: float | None = None
    max: float | None = None


class SpecQcValues(Command):
    values: list[SpecQcValue] = Field(default_factory=list, max_length=40)


@router.put("/specs/{spec_id}/qc-spec-values")
def save_spec_qc_values(spec_id: uuid.UUID,payload: SpecQcValues,db: Session=Depends(get_db),plant: str=Depends(get_current_plant),user: dict=Depends(require_role(["Owner","Admin"]))):
    """Stage QC values written on the spec sheet win over customer and global rules.

    Stored as the specification's published overlay (both seasons), so every
    change is versioned and released job cards keep the values they froze.
    """
    lock_state(db);key=f"spec-qc:{plant}:{payload.request_id}";prior=receipt(db,key,payload.model_dump())
    if prior:return prior
    why=reason_choice(payload,"QC_RULE_CHANGE",user,"these spec-sheet QC values",plant=plant,required=False)
    spec=load_spec(db,spec_id,plant,True)
    if not spec.active or spec.status=="obsolete":raise HTTPException(409,"This version is no longer live. Open the current version.")
    if not spec.seasonal_model:raise HTTPException(409,"This older specification keeps its own stage QC profile. Save it once from the spec sheet to move it to seasonal rules.")
    globals_=[published_rules(db,season) for season in SEASONS]
    base={(r["stage"],r["parameter"]):r for r in globals_[0].rules}
    current=spec_sheet_overlay(db,spec)
    rows={(r["stage"],r["parameter"]):r for r in (current.rules if current else [])}
    for value in payload.values:
        k=(value.stage,value.parameter)
        if k not in base:raise HTTPException(422,f"Unknown stage parameter {value.stage}/{value.parameter}")
        label=f"{value.stage.title()} {base[k]['label']}"
        if value.min is None and value.max is None:rows.pop(k,None);continue
        for bound_value in (value.min,value.max):
            if bound_value is not None and (bound_value!=bound_value or bound_value in (float("inf"),float("-inf")) or bound_value<0):raise HTTPException(422,f"{label}: enter a positive number")
        if value.min is not None and value.max is not None and value.min>value.max:raise HTTPException(422,f"{label}: minimum {value.min:g} is above maximum {value.max:g}")
        b=base[k]
        rows[k]={"rule_id":f"{value.stage}:{value.parameter}","stage":value.stage,"parameter":value.parameter,"mode":"BAND","lower":[{"ref":"CONST","factor":1,"offset":value.min}] if value.min is not None else [],"upper":[{"ref":"CONST","factor":1,"offset":value.max}] if value.max is not None else [],"required":True,"min_readings":b["min_readings"],"gating":b["gating"],"non_waivable":b.get("non_waivable",False),"applicability":b.get("applicability","ALWAYS"),"on_missing_ref":"BLOCK","requires_instrument":b.get("requires_instrument",False)}
    clean=checked_rules(list(rows.values()),True)
    note=why.text if why else "Stage QC values set on the spec sheet"
    target=spec.lineage_id or spec.id
    if current:current.status="SUPERSEDED";db.flush()
    created=None
    if clean:
        version=(db.query(func.max(OverlayVersion.version)).filter_by(plant_id=plant,target_type="SPEC",target_id=target,season="BOTH").scalar() or 0)+1
        created=OverlayVersion(plant_id=plant,target_type="SPEC",target_id=target,season="BOTH",version=version,status="PUBLISHED",rules=clean,fingerprint=fingerprint(clean),reason=note,loosens=any(potentially_loosens(g.rules,clean) for g in globals_),created_by=user["sub"],published_by=user["sub"],published_at=datetime.utcnow())
        db.add(created);db.flush();created.parent_fingerprint=overlay_parent_basis(db,created)
    db.flush()
    lineage=[r.id for r in db.query(SpecificationSheet.id).filter(SpecificationSheet.plant_id==plant,or_(SpecificationSheet.lineage_id==target,SpecificationSheet.id==target)).all()]
    return complete(db,key,payload.model_dump(),qc_overview_dict(db,spec),user,"spec_qc_values_saved",note,spec_ids=lineage,reason=why)


class ImportDocument(Document):
    import_key: str = Field(min_length=3, max_length=120)


@router.post("/specs/import-approved")
def import_approved(payload: ImportDocument,db: Session=Depends(get_db),plant: str=Depends(get_current_plant),user: dict=Depends(require_role(["Owner","Admin"]))):
    """Load a client-approved specification (workbook import) straight to approved.

    The client's approval is recorded as the import event. Recipes that were
    supplied are approved for both seasons; a specification whose recipe is still
    pending is approved for sales but production release stays blocked until a
    recipe revision is approved. Release-time checks are unchanged.
    """
    key=f"import:{plant}:{payload.import_key}"
    # The sheet row (import_key) is the idempotency key, not the per-call request id.
    content=payload.model_dump(exclude={"request_id"})
    def imported_before():
        prior=db.query(SeasonReceipt).filter_by(operation_key=key).first()
        if not prior:return None
        if prior.fingerprint==fingerprint(jsonable_encoder(content)):return {**(prior.response or {}),"replayed":True}
        raise HTTPException(409,{"code":"ALREADY_IMPORTED","spec_id":(prior.response or {}).get("spec_id"),"message":"This sheet row was already imported (with different content). Change that specification in the spec sheet instead."})
    prior=imported_before()
    if prior:return prior
    ensure_default_rules(db)
    data=payload.spec
    try:
        identity=(uuid.UUID(str(data["customer_id"])),uuid.UUID(str(data["tube_size_id"])),float(data["required_cs"]),float(data["target_tube_weight"]))
    except (KeyError,TypeError,ValueError) as exc:
        raise HTTPException(422,"Customer, tube size, required C.S. and tube weight are required") from exc
    duplicate=db.query(SpecificationSheet).filter(SpecificationSheet.plant_id==plant,SpecificationSheet.active==True,SpecificationSheet.status=="approved",SpecificationSheet.customer_id==identity[0],SpecificationSheet.tube_size_id==identity[1],SpecificationSheet.required_cs==identity[2],SpecificationSheet.target_tube_weight==identity[3]).first()
    if duplicate:
        raise HTTPException(409,{"code":"DUPLICATE_SPEC","spec_id":str(duplicate.id),"message":"An approved specification already exists for this customer, tube size, weight and C.S."})
    note=payload.note.strip() or "Client specification workbook import"
    document=Document(request_id=("import-"+fingerprint([plant,payload.import_key]))[:100],spec=payload.spec,recipes=payload.recipes,trial=payload.trial,note=note)
    saved=save_document_command(document,db,plant,user)
    lock_state(db)
    prior=imported_before()
    if prior:return prior
    spec=load_spec(db,uuid.UUID(str(saved["spec"]["id"])),plant,True)
    approved=[]
    for binding in db.query(RecipeBinding).filter_by(spec_id=spec.id).all():
        recipe=db.get(RecipeHeader,binding.recipe_id)
        if not recipe.layers:continue
        recipe.status="approved";recipe.approved_by=user["sub"]
        binding.confirmed_hash=confirmation_hash(spec,recipe);binding.confirmed_by=user["sub"];binding.confirmed_at=datetime.utcnow()
        binding.approved=True;binding.approved_context=confirmation_hash(spec,recipe);approved.append(binding.season)
    spec.status="approved";spec.approved_by=user["sub"];spec.approved_cs=spec.required_cs;spec.updated_at=datetime.utcnow()
    db.flush()
    warnings=seasonal_blockers(db,spec)
    result={"spec_id":str(spec.id),"status":spec.status,"version":spec.version,"recipe_approved_seasons":sorted(approved),"recipe_pending":len(approved)<len(SEASONS),"warnings":warnings}
    return complete(db,key,content,result,user,"spec_imported_approved",note,spec_ids=[spec.id])


class CustomerReassign(Command):
    from_customer_id: uuid.UUID
    to_customer_id: uuid.UUID


def master_customer(customer_id, user, plant):
    url=os.getenv("MASTERDATA_SERVICE_URL","http://127.0.0.1:18002")
    try:
        response=httpx.get(f"{url}/master/customers/{customer_id}",headers={"Authorization":f"Bearer {user.get('token','')}","X-Plant-ID":plant},timeout=8)
    except httpx.HTTPError as exc:
        raise HTTPException(503,"Could not check the customer in masterdata") from exc
    if response.status_code==404:raise HTTPException(422,f"Customer {customer_id} is not a customer of this plant")
    if response.status_code>=400:raise HTTPException(503,f"Could not check the customer in masterdata (answered {response.status_code})")
    return response.json()


@router.post("/specs/reassign-customer")
def reassign_customer(payload: CustomerReassign,db: Session=Depends(get_db),plant: str=Depends(get_current_plant),user: dict=Depends(require_role(["Owner","Admin"]))):
    """Correct a duplicate customer record: its specifications move to the customer they belong to.

    Only the customer link changes. Spec ids, versions, revisions and recipe approvals stay
    as they are (a recipe approval does not depend on the customer), so nothing needs
    re-approval. A moved approved specification that the customer already has approved
    (same tube size, weight and C.S.) is retired as a duplicate, exactly as the import
    skips a sheet row the customer already has; open order lines on it move to the
    customer's own specification. Customer QC overlays are not merged: the command refuses
    while the duplicate customer still has one.
    """
    key=f"reassign-customer:{plant}:{payload.request_id}"
    prior=receipt(db,key,payload.model_dump())
    if prior:return prior
    if payload.from_customer_id==payload.to_customer_id:raise HTTPException(422,"Choose two different customers")
    source=master_customer(payload.from_customer_id,user,plant);target=master_customer(payload.to_customer_id,user,plant)
    if not target.get("active",target.get("is_active",True)):raise HTTPException(422,f"Customer {target.get('name')} is inactive; move specifications to an active customer")
    name=str(target.get("name") or "").strip()
    if not name:raise HTTPException(422,"The customer has no name in masterdata")
    lock_state(db);prior=receipt(db,key,payload.model_dump())
    if prior:return prior
    overlays=db.query(OverlayVersion).filter(OverlayVersion.plant_id==plant,OverlayVersion.target_type=="CUSTOMER",OverlayVersion.target_id==payload.from_customer_id,OverlayVersion.status.in_(["DRAFT","PUBLISHED"])).count()
    if overlays:raise HTTPException(409,{"code":"CUSTOMER_OVERLAY","message":f"{source.get('name')} has its own stage QC overlay. Recreate it on {name} and retire it before moving the specifications."})
    specs=db.query(SpecificationSheet).filter(SpecificationSheet.plant_id==plant,SpecificationSheet.customer_id==payload.from_customer_id).order_by(SpecificationSheet.created_at).with_for_update().all()
    moved_ids=[spec.id for spec in specs]
    for spec in specs:
        spec.customer_id=payload.to_customer_id;spec.customer_name=name;spec.customer_name_snapshot=name;spec.updated_at=datetime.utcnow()
    db.flush()
    retired=[]
    for spec in specs:
        if not spec.active or spec.status!="approved":continue
        kept=duplicate_approved(db,spec,plant)
        if kept is None or kept.id in moved_ids:continue
        handed=hand_over_sales_lines(spec,kept,user,plant)
        spec.status="obsolete";spec.active=False;spec.updated_at=datetime.utcnow()
        for recipe in spec.recipes:
            if recipe.status=="approved":recipe.status="obsolete"
        retired.append({"spec_id":str(spec.id),"kept_spec_id":str(kept.id),"order_lines_moved":int((handed or {}).get("moved") or 0)})
    db.flush()
    result={"from_customer":{"id":str(payload.from_customer_id),"name":source.get("name")},"to_customer":{"id":str(payload.to_customer_id),"name":name},"moved":len(specs),"spec_ids":[str(i) for i in moved_ids],"retired_duplicates":retired}
    return complete(db,key,payload.model_dump(),result,user,"spec_customer_reassigned",payload.note or f"Duplicate customer {source.get('name')} merged into {name}",spec_ids=moved_ids)


def load_visible_spec(db,spec_id,plant):
    if not isinstance(plant,dict):return load_spec(db,spec_id,plant)
    spec=apply_plant_scope(db.query(SpecificationSheet).filter_by(id=spec_id),SpecificationSheet.plant_id,plant).first()
    if not spec:raise HTTPException(404,'Specification not found')
    return spec


def master_mandrel(data, user, plant):
    url=os.getenv("MASTERDATA_SERVICE_URL","http://127.0.0.1:18002")
    try:
        r=httpx.get(f"{url}/master/mandrels/{data['mandrel_id']}",headers={"Authorization":f"Bearer {user.get('token','')}","X-Plant-ID":plant},timeout=8)
        r.raise_for_status(); diameter=float(r.json()["outer_diameter_mm"])
    except (httpx.HTTPError,ValueError,KeyError,TypeError) as exc:
        raise HTTPException(503,"Could not validate the selected mandrel from masterdata") from exc
    if diameter<=0: raise HTTPException(422,"Mandrel diameter must be positive")
    return diameter


def fill_layers(recipe, layers, plant):
    if len(layers)>spec_math.RECIPE_MAX_PLIES: raise HTTPException(422,"Too many plies")
    positions=[int(l.get("ply_no",0)) for l in layers]
    if len(positions)!=len(set(positions)) or any(p<1 or p>spec_math.RECIPE_MAX_PLIES for p in positions): raise HTTPException(422,"Invalid or duplicate ply positions")
    recipe.layers.clear()
    for layer in layers:
        try:
            gsm=float(layer["gsm_snapshot"]); bf=float(layer["bf_snapshot"]); bulk=float(layer.get("bulk_snapshot") or 1)
            if not all(0<v<100000 for v in (gsm,bf,bulk)): raise ValueError()
            recipe.layers.append(RecipeLayer(plant_id=plant,ply_no=int(layer["ply_no"]),paper_id=uuid.UUID(str(layer["paper_id"])),gsm_snapshot=gsm,bf_snapshot=bf,bulk_snapshot=bulk))
        except (KeyError,ValueError,TypeError) as exc: raise HTTPException(422,"Invalid recipe layer") from exc


def canonical_recipe_rows(spec,layers,papers):
    """Freeze readable recipe rows from validated layers and authoritative math."""
    if not layers:return []
    ordered=sorted(layers,key=lambda l:int(l['ply_no']))
    try:
        length=(float(spec.length_min_mm)+float(spec.length_max_mm))/2
        preview=spec_math.compute_preview(mandrel_od_mm=float(spec.mandrel_diameter_mm),tube_length_mm=length,papers=[spec_math.RecipePaper(paper_id=str(l['paper_id']),gsm=float(l['gsm_snapshot']),bulk=float(l.get('bulk_snapshot') or 1),ply_count=1) for l in ordered],target_dry_g=float(spec.target_tube_weight),adhesive_percent=float(spec.adhesive_percent),parchment_percent=float(spec.parchment_percent or 0),moisture_loss_percent=float(spec.moisture_loss_percent),parchment_allowed=bool(spec.parchment_allowed))
    except (ValueError,TypeError,KeyError) as exc:raise HTTPException(422,"Recipe geometry is incomplete") from exc
    grouped={}
    for index,layer in enumerate(ordered):
        paper=papers.get(str(layer['paper_id']),{})
        key=(str(layer['paper_id']),float(layer['gsm_snapshot']),float(layer['bf_snapshot']),float(layer.get('bulk_snapshot') or 1))
        if key not in grouped:grouped[key]={"id":"paper-"+key[0],"paper_id":key[0],"code":paper.get('code') or paper.get('paper_code') or key[0],"variety":paper.get('variety') or 'Paper',"gsm":key[1],"bfPerPly":key[2],"bulkFactor":key[3],"thicknessPerPly":preview.per_ply_thickness_mm[index],"plyCount":0,"positions":[],"weightAllPly":0.0}
        row=grouped[key];row['plyCount']+=1;row['positions'].append(layer['ply_no']);row['weightAllPly']+=preview.target_per_ply_weight_per_mm_g[index]*length
    for row in grouped.values():
        row['positionsText']=','.join(str(p) for p in row.pop('positions'));row['weightAllPly']=round(row['weightAllPly'],6);row['weightPerPly']=row['weightAllPly']/row['plyCount']
    return list(grouped.values())


def new_recipe(db,spec,season,layers,rows,user,note,predecessor=None):
    version=(db.query(func.max(RecipeHeader.version)).filter_by(spec_id=spec.id).scalar() or 0)+1
    revision=(db.query(func.max(RecipeHeader.season_revision)).filter_by(lineage_id=spec.lineage_id,season=season).scalar() or 0)+1
    rows=canonical_recipe_rows(spec,layers,db.info.get('season_papers',{}))
    recipe=RecipeHeader(spec_id=spec.id,plant_id=spec.plant_id,version=version,season=season,lineage_id=spec.lineage_id,season_revision=revision,predecessor_id=predecessor.id if predecessor else None,status="trial",notes=note,change_note=note,sheet_rows=rows,created_by=user["sub"])
    fill_layers(recipe,layers,spec.plant_id); db.add(recipe); db.flush(); recipe.content_hash=recipe_hash(recipe)
    return recipe


def save_document_command(payload, db, plant, user, spec_id=None):
    key=f"document:{plant}:{payload.request_id}"
    prior=receipt(db,key,payload.model_dump())
    if prior: return prior
    if set(payload.recipes)-set(SEASONS):raise HTTPException(422,"Unknown recipe season")
    data=payload.spec.copy(); data.pop("save_operation_key",None); expected=data.pop("expected_revision",None) or payload.expected_version
    base=SpecUpdate(**data) if spec_id else SpecCreate(**data)
    _validate_recipe_profile_limits(base); merge_canonical_into_payload(base)
    diameter=master_mandrel(data,user,plant)
    url=os.getenv("MASTERDATA_SERVICE_URL","http://127.0.0.1:18002")
    requested={str(l.get("paper_id")) for patch in payload.recipes.values() for l in patch.get("layers",[])}
    if requested:
        try:
            response=httpx.get(f"{url}/master/papers/",headers={"Authorization":f"Bearer {user.get('token','')}","X-Plant-ID":plant},timeout=8);response.raise_for_status()
            db.info['season_papers']={str(row['id']):row for row in response.json() if row.get('active',row.get('is_active',True))}
            valid=set(db.info['season_papers'])
        except (httpx.HTTPError,ValueError,TypeError) as exc:raise HTTPException(503,"Could not verify paper selections") from exc
        if not requested<=valid:raise HTTPException(422,"Select active papers from this plant")
    previous=load_spec(db,spec_id,plant) if spec_id else None
    if previous and (not previous.active or previous.status=="obsolete"):
        raise HTTPException(409,"This version is no longer live and is read-only. Open the current version to make changes.")
    if previous and previous.status in ("approved","trial") and "Owner" not in set(user.get("roles") or [])|{user.get("role")}:
        raise HTTPException(403,"Only the Owner can start a revision of a live specification.")
    lock_state(db); key=f"document:{plant}:{payload.request_id}"; prior=receipt(db,key,payload.model_dump())
    if prior: return prior
    if previous:
        previous=load_spec(db,spec_id,plant,True); version_check(previous.write_revision,expected)
        if previous.status=="review": raise HTTPException(409,"This specification is waiting for approval. Use “Return to draft” before editing it.")
        in_place_provisional=previous.status=="approved" and bool(getattr(previous,"provisional",False))
        if previous.status=="draft" or in_place_provisional:
            # A provisional spec is completed in place (client 4 Dec 2026): same spec, its job cards and order
            # lines stay on it; full approval then clears the provisional mark.
            spec=previous
            for k,v in base.model_dump(exclude_unset=True).items():
                if k in SpecificationSheet.__table__.columns and k not in ("status","id","plant_id","version","write_revision"):
                    setattr(spec,k,uuid.UUID(v) if k=="customer_id" and v else v)
            spec.write_revision+=1
        else:
            # The live version stays approved and selectable for sales orders until
            # this revision is approved; approval then supersedes it.
            open_revision=db.query(SpecificationSheet).filter(SpecificationSheet.plant_id==plant,SpecificationSheet.supersedes_spec_id==previous.id,SpecificationSheet.active==True,SpecificationSheet.status.in_(["draft","review"])).first()
            if open_revision:
                raise HTTPException(409,{"code":"REVISION_OPEN","spec_id":str(open_revision.id),"message":f"Revision v{open_revision.version} of this specification is already open ({open_revision.status}). Continue that revision instead of starting another."})
            spec=_replacement_spec_from_payload(previous=previous,payload=base,plant_id=plant,current_user=user)
            spec.lineage_id=previous.lineage_id or previous.id; spec.supersedes_spec_id=previous.id; db.add(spec)
    else:
        values={k:v for k,v in base.model_dump().items() if k in SpecificationSheet.__table__.columns}
        values["customer_id"]=uuid.UUID(str(values["customer_id"])) if values.get("customer_id") else None
        values["customer_name"]=str(values.get("customer_name") or values.get("customer_name_snapshot") or "").strip()
        if not values["customer_name"]: raise HTTPException(422,"Customer is required")
        spec=SpecificationSheet(**values,plant_id=plant,created_by=user["sub"]); db.add(spec)
    spec.updated_at=datetime.utcnow();spec.seasonal_model=True; spec.mandrel_diameter_mm=diameter; db.flush(); spec.lineage_id=spec.lineage_id or spec.id
    dynamic=base.dynamic_fields
    if previous and spec.id!=previous.id: dynamic=_merged_dynamic_fields_for_replacement(previous,dynamic)
    _upsert_dynamic_values(spec.id,dynamic,plant,db); _upsert_compat_dynamic_values(spec.id,_compat_dynamic_values_from_payload(base),plant_id=plant,db=db)
    for season in SEASONS:
        patch=payload.recipes.get(season)
        binding=db.query(RecipeBinding).filter_by(spec_id=spec.id,season=season).first()
        if not binding and previous and spec.id!=previous.id:
            old=db.query(RecipeBinding).filter_by(spec_id=previous.id,season=season).first()
            if old: binding=RecipeBinding(spec_id=spec.id,plant_id=plant,season=season,recipe_id=old.recipe_id); db.add(binding)
        if not binding:
            source=patch or payload.recipes.get("ROY") or {}
            recipe=new_recipe(db,spec,season,source.get("layers",[]),source.get("sheet_rows",[]),user,source.get("notes") or payload.note)
            if season=="MONSOON":
                original=db.query(RecipeBinding).filter_by(spec_id=spec.id,season="ROY").first()
                if original and recipe.content_hash==db.get(RecipeHeader,original.recipe_id).content_hash:recipe.copied_from_id=original.recipe_id
            binding=RecipeBinding(spec_id=spec.id,plant_id=plant,season=season,recipe_id=recipe.id); db.add(binding)
        elif patch:
            patch={**patch,'sheet_rows':canonical_recipe_rows(spec,patch.get('layers',[]),db.info.get('season_papers',{}))}
            recipe=db.get(RecipeHeader,binding.recipe_id)
            candidate=recipe_content_hash([{"ply_no":int(l["ply_no"]),"paper_id":str(l["paper_id"]),"gsm_snapshot":float(l["gsm_snapshot"]),"bf_snapshot":float(l["bf_snapshot"]),"bulk_snapshot":float(l.get("bulk_snapshot") or 1)} for l in sorted(patch.get("layers",[]),key=lambda l:int(l["ply_no"]))],patch.get("sheet_rows",[]),patch.get("notes",recipe.notes))
            if candidate!=recipe.content_hash:
                if recipe.status!="trial" or recipe.spec_id!=spec.id:
                    recipe=new_recipe(db,spec,season,patch.get("layers",[]),patch.get("sheet_rows",[]),user,patch.get("notes",recipe.notes),recipe); binding.recipe_id=recipe.id
                else:
                    recipe.layers.clear();db.flush()
                    fill_layers(recipe,patch.get("layers",[]),plant); recipe.sheet_rows=patch.get("sheet_rows",[]); recipe.notes=patch.get("notes",recipe.notes); recipe.row_version+=1; db.flush(); recipe.content_hash=recipe_hash(recipe)
        else: recipe=db.get(RecipeHeader,binding.recipe_id)
        if previous and spec.id==previous.id and spec.status=="approved" and getattr(spec,"provisional",False):
            # Still released provisionally: the edited recipe stays the approved one for the floor.
            recipe.status="approved";recipe.approved_by=recipe.approved_by or user["sub"];binding.approved=True;binding.approved_context=confirmation_hash(spec,recipe)
        else:
            binding.approved=False
        if patch and patch.get("confirm"):
            binding.confirmed_hash=confirmation_hash(spec,recipe); binding.confirmed_by=user["sub"]; binding.confirmed_at=datetime.utcnow()
    db.flush()
    if payload.trial:
        roy=db.query(RecipeBinding).filter_by(spec_id=spec.id,season="ROY").one()
        fields={k:v for k,v in payload.trial.items() if k in ("actual_cs","actual_weight","actual_shrink","remarks")}
        db.add(TrialResult(recipe_id=roy.recipe_id,plant_id=plant,**fields))
    return complete(db,key,payload.model_dump(),document_dict(db,spec),user,"spec_document_saved",payload.note,spec_ids=[spec.id])


@router.post("/specs/document")
def create_document(payload: Document, db: Session=Depends(get_db), plant: str=Depends(get_current_plant), user: dict=Depends(require_role(["Owner","Admin"]))):
    return save_document_command(payload,db,plant,user)


@router.put("/specs/{spec_id}/document")
def update_document(spec_id: uuid.UUID,payload: Document, db: Session=Depends(get_db), plant: str=Depends(get_current_plant), user: dict=Depends(require_role(["Owner","Admin"]))):
    return save_document_command(payload,db,plant,user,spec_id)


@router.post("/specs/{spec_id}/recipes/{season}/confirm")
def confirm_recipe(spec_id: uuid.UUID,season: str,payload: Command,db: Session=Depends(get_db),plant: str=Depends(get_current_plant),user: dict=Depends(require_role(["Owner","Admin"]))):
    season_key(season);lock_state(db); key=f"confirm:{plant}:{spec_id}:{season}:{payload.request_id}"; prior=receipt(db,key,payload.model_dump())
    if prior:return prior
    spec=load_spec(db,spec_id,plant,True);version_check(spec.write_revision,payload.expected_version)
    binding=db.query(RecipeBinding).filter_by(spec_id=spec.id,season=season).one(); recipe=db.get(RecipeHeader,binding.draft_recipe_id or binding.recipe_id)
    errors=recipe_blockers(recipe,db,spec)
    if errors: raise HTTPException(409,{"code":"RECIPE_NOT_READY","blockers":errors})
    binding.confirmed_hash=confirmation_hash(spec,recipe);binding.confirmed_by=user["sub"];binding.confirmed_at=datetime.utcnow()
    return complete(db,key,payload.model_dump(),document_dict(db,spec),user,"season_recipe_confirmed",payload.note,spec_ids=[spec.id])


def common_release_blockers(spec):
    dynamic = _dynamic_field_map(spec)
    blockers=[]
    labels={"valid_upto":"Valid up to","prepared_by":"Prepared by","prepared_date":"Prepared date","sign_off_note":"Sign-off note"}
    for name in ("valid_upto", "prepared_by", "prepared_date", "sign_off_note"):
        if not str(dynamic.get(name) or "").strip(): blockers.append(f"Release footer: fill “{labels[name]}”")
    for name in ("valid_upto","prepared_date"):
        if not str(dynamic.get(name) or "").strip():continue
        try:
            value=date.fromisoformat(str(dynamic.get(name) or '')[:10])
            if name=='valid_upto' and value<date.today():blockers.append('Specification validity has expired — set a new “Valid up to” date')
            if name=='prepared_date' and value>date.today():blockers.append('Prepared date cannot be in the future')
        except ValueError:blockers.append(f'Release footer: “{labels[name]}” must be a date')
    try:
        adhesives=json.loads(dynamic.get("adhesive_components_json") or "[]")
        if not 1<=len(adhesives)<=6 or abs(sum(float(c.get("ratio_percent") or 0) for c in adhesives)-100)>.01: blockers.append("Adhesive: enter 1–6 adhesive components whose ratios total 100%")
    except (ValueError,TypeError,AttributeError): blockers.append("Adhesive: the adhesive component list is not valid — re-enter it")
    additions=float(spec.adhesive_percent or 0)
    if additions<=0 or spec.parchment_allowed and float(spec.parchment_percent or 0)>additions:blockers.append("Parchment share cannot exceed total additions (adhesive %)")
    return blockers


def seasonal_blockers(db,spec):
    blockers=common_release_blockers(spec)
    # Approval (not release) needs box + qty per box: live specs without packing keep releasing
    # while the Packing setup page fills them in (owner decision 5, 1 Nov 2026).
    blockers+=packing_blockers(_dynamic_field_map(spec))
    for season in SEASONS:
        binding=db.query(RecipeBinding).filter_by(spec_id=spec.id,season=season).first()
        if not binding: blockers.append(f"{season}: recipe missing");continue
        recipe=db.get(RecipeHeader,binding.recipe_id)
        blockers += [f"{season}: {b}" for b in recipe_blockers(recipe,db,spec)]
        if season=="MONSOON" and binding.confirmed_hash!=confirmation_hash(spec,recipe): blockers.append("MONSOON: recipe confirmation required")
        try:
            profile=resolved(db,spec,season)
            if profile["unresolved"] or profile["conflicts"]: blockers.append(f"{season}: QC references unresolved or conflicting")
        except HTTPException as exc: blockers.append(f"{season}: {exc.detail}")
    return blockers


@router.post("/specs/{spec_id}/season-review")
def review_spec(spec_id: uuid.UUID,payload: Command,db: Session=Depends(get_db),plant: str=Depends(get_current_plant),user: dict=Depends(require_role(["Owner","Admin"]))):
    lock_state(db);key=f"review:{plant}:{payload.request_id}";prior=receipt(db,key,payload.model_dump())
    if prior:return prior
    spec=load_spec(db,spec_id,plant,True);version_check(spec.write_revision,payload.expected_version)
    if spec.status!="draft":raise HTTPException(409,"Only drafts can enter review")
    blockers=seasonal_blockers(db,spec)
    if blockers:raise HTTPException(409,{"code":"SPEC_NOT_READY","blockers":blockers})
    spec.status="review"
    return complete(db,key,payload.model_dump(),document_dict(db,spec),user,"season_spec_review_requested",payload.note,spec_ids=[spec.id])


@router.post("/specs/{spec_id}/season-approve")
def approve_spec(spec_id: uuid.UUID,payload: Command,db: Session=Depends(get_db),plant: str=Depends(get_current_plant),user: dict=Depends(require_role(["Owner","Admin"]))):
    lock_state(db);key=f"approve:{plant}:{payload.request_id}";prior=receipt(db,key,payload.model_dump())
    if prior:return prior
    spec=load_spec(db,spec_id,plant,True);version_check(spec.write_revision,payload.expected_version)
    finishing_provisional=spec.status=="approved" and bool(getattr(spec,"provisional",False))
    if spec.status!="review" and not finishing_provisional:raise HTTPException(409,"Spec must be in review")
    blockers=seasonal_blockers(db,spec)
    if blockers:raise HTTPException(409,{"code":"SPEC_NOT_READY","blockers":blockers})
    previous=db.get(SpecificationSheet,spec.supersedes_spec_id) if spec.supersedes_spec_id else None
    if previous and (previous.plant_id!=plant or not previous.active or previous.status not in ("approved","trial")):previous=None
    duplicate=duplicate_approved(db,spec,plant,exclude=previous.id if previous else None)
    if duplicate:raise HTTPException(409,f"An approved specification (v{duplicate.version}) already has this customer, tube size, weight and C.S. Edit that one instead of approving a duplicate.")
    if previous:
        hand_over_sales_lines(previous,spec,user,plant)
        previous.active=False;previous.status="obsolete";previous.updated_at=datetime.utcnow()
    for binding in db.query(RecipeBinding).filter_by(spec_id=spec.id).all():
        recipe=db.get(RecipeHeader,binding.recipe_id); recipe.status="approved";recipe.approved_by=user["sub"];binding.approved=True;binding.approved_context=confirmation_hash(spec,recipe)
    spec.status="approved";spec.approved_by=user["sub"];spec.provisional=False
    roy=db.query(RecipeBinding).filter_by(spec_id=spec.id,season="ROY").one()
    trial=db.query(TrialResult).filter_by(recipe_id=roy.recipe_id,approved=True).order_by(TrialResult.tested_at.desc()).first()
    spec.approved_cs=float(trial.actual_cs) if trial and trial.actual_cs is not None else spec.required_cs
    return complete(db,key,payload.model_dump(),document_dict(db,spec),user,"season_spec_approved",payload.note,spec_ids=[spec.id]+([previous.id] if previous else []))


def duplicate_approved(db,spec,plant,exclude=None):
    query=db.query(SpecificationSheet).filter(SpecificationSheet.id!=spec.id,SpecificationSheet.active==True,SpecificationSheet.plant_id==plant,SpecificationSheet.customer_id==spec.customer_id,SpecificationSheet.tube_size_id==spec.tube_size_id,SpecificationSheet.required_cs==spec.required_cs,SpecificationSheet.target_tube_weight==spec.target_tube_weight,SpecificationSheet.status=="approved")
    if exclude:query=query.filter(SpecificationSheet.id!=exclude)
    return query.first()


def hand_over_sales_lines(previous,spec,user,plant):
    """Open order lines on the superseded version move to the approved revision.

    Lines with released quantity stay on the version their job cards were built
    from, so approval waits until those are finished or closed.
    """
    url=os.getenv("SALES_SERVICE_URL","http://127.0.0.1:18008")
    try:
        response=httpx.post(f"{url}/sales-orders/spec-supersede",json={"from_spec_id":str(previous.id),"to_spec_id":str(spec.id)},headers={"Authorization":f"Bearer {user.get('token','')}","X-Plant-ID":plant},timeout=10)
    except httpx.HTTPError as exc:
        raise HTTPException(503,"Could not move open sales order lines to the new version (sales service unreachable). Try again.") from exc
    if response.status_code==409:
        try:detail=response.json().get("detail")
        except ValueError:detail=None
        raise HTTPException(409,detail or "Open sales order lines still depend on the current version")
    if response.status_code>=400:
        raise HTTPException(503,f"Could not move open sales order lines to the new version (sales service answered {response.status_code}). Try again.")
    return response.json()


@router.post("/specs/{spec_id}/return-to-draft")
def return_to_draft(spec_id: uuid.UUID,payload: Command,db: Session=Depends(get_db),plant: str=Depends(get_current_plant),user: dict=Depends(require_role(["Owner","Admin"]))):
    lock_state(db);key=f"return-draft:{plant}:{payload.request_id}";prior=receipt(db,key,payload.model_dump())
    if prior:return prior
    spec=load_spec(db,spec_id,plant,True);version_check(spec.write_revision,payload.expected_version)
    if spec.status!="review":raise HTTPException(409,"Only a specification waiting for approval can return to draft")
    spec.status="draft";spec.updated_at=datetime.utcnow()
    return complete(db,key,payload.model_dump(),document_dict(db,spec),user,"spec_returned_to_draft",payload.note,spec_ids=[spec.id])


@router.post("/specs/{spec_id}/provisional-approve")
def provisional_approve(spec_id: uuid.UUID,payload: Command,db: Session=Depends(get_db),plant: str=Depends(get_current_plant),user: dict=Depends(require_role(["Owner","Admin"]))):
    """Approve on the client's minimum (customer, tube, papers, glue) so job cards can be released while the
    rest is filled in (client 4 Dec 2026). Open until PROVISIONAL_SPEC_UNTIL, then it locks by itself."""
    lock_state(db);key=f"provisional:{plant}:{payload.request_id}";prior=receipt(db,key,payload.model_dump())
    if prior:return prior
    spec=load_spec(db,spec_id,plant,True);version_check(spec.write_revision,payload.expected_version)
    if not provisional_open():raise HTTPException(409,f"Provisional approval closed on {provisional_until():%d %b %Y}. Complete the spec and send it for approval.")
    if spec.status not in ("draft","review"):raise HTTPException(409,"Only a draft or a spec waiting for approval can be approved provisionally")
    previous=None
    if spec.supersedes_spec_id:
        previous=db.get(SpecificationSheet,spec.supersedes_spec_id)
        if previous and (previous.plant_id!=plant or not previous.active or previous.status!="approved"):previous=None
        if previous and live_version_releases(db,previous):raise HTTPException(409,"This is a revision of a live spec: the live version keeps releasing. Approve the revision fully instead.")
    roy=db.query(RecipeBinding).filter_by(spec_id=spec.id,season="ROY").first()
    blockers=provisional_blockers(spec,db.get(RecipeHeader,roy.recipe_id) if roy else None,_dynamic_field_map(spec))
    if blockers:raise HTTPException(409,{"code":"SPEC_NOT_READY","blockers":blockers})
    duplicate=duplicate_approved(db,spec,plant,exclude=previous.id if previous else None)
    if duplicate:raise HTTPException(409,f"An approved specification (v{duplicate.version}) already has this customer, tube size, weight and C.S. Edit that one instead.")
    if previous:
        # The live version cannot release (client 8 Dec 2026: imported specs approved without papers or glue), so the
        # provisional revision takes over at once, exactly as a full approval would: open order lines move to it and
        # the old version is retired.
        hand_over_sales_lines(previous,spec,user,plant)
        previous.active=False;previous.status="obsolete";previous.updated_at=datetime.utcnow()
    for binding in db.query(RecipeBinding).filter_by(spec_id=spec.id).all():
        recipe=db.get(RecipeHeader,binding.recipe_id)
        if not recipe.layers and roy and binding.season!="ROY":
            # A season left empty follows the rest-of-year papers until the spec is completed.
            binding.recipe_id=roy.recipe_id;recipe=db.get(RecipeHeader,roy.recipe_id)
        recipe.status="approved";recipe.approved_by=user["sub"];binding.approved=True;binding.approved_context=confirmation_hash(spec,recipe)
    spec.status="approved";spec.active=True;spec.approved_by=user["sub"]
    spec.provisional=True;spec.provisional_by=user["sub"];spec.provisional_at=datetime.utcnow();spec.updated_at=datetime.utcnow()
    spec.approved_cs=spec.required_cs
    return complete(db,key,payload.model_dump(),document_dict(db,spec),user,"spec_provisionally_approved",payload.note,spec_ids=[spec.id]+([previous.id] if previous else []))


def live_version_releases(db,spec):
    """True when this approved version can release a job card in the active season now."""
    state=db.get(SeasonState,"ORGANIZATION");season=state.active_season if state else "ROY"
    try:return not release_blockers(db,spec,season)[0]
    except (HTTPException,ValueError,TypeError,RuleError):return False


def provisional_revision_allowed(db,spec):
    """A draft revision may be approved provisionally when the version it replaces cannot release (8 Dec 2026)."""
    if not spec.supersedes_spec_id or spec.status not in ("draft","review") or not provisional_open():return False
    previous=db.get(SpecificationSheet,spec.supersedes_spec_id)
    if not previous or previous.plant_id!=spec.plant_id or not previous.active or previous.status!="approved":return True
    return not live_version_releases(db,previous)


@router.get("/season/provisional-specs")
def list_provisional(db: Session=Depends(get_db),plant: dict=Depends(get_current_plant_scope),user: dict=Depends(get_current_user)):
    """Specs still provisional, with what each still needs for full approval."""
    query=apply_plant_scope(db.query(SpecificationSheet),SpecificationSheet.plant_id,plant).filter(SpecificationSheet.active==True,SpecificationSheet.provisional==True)
    rows=[]
    for spec in query.order_by(SpecificationSheet.updated_at.desc()).limit(500).all():
        try:missing=seasonal_blockers(db,spec)
        except (ValueError,TypeError,RuleError,HTTPException) as exc:missing=[f"Specification data is incomplete: {getattr(exc,'detail',exc)}"]
        rows.append({"id":str(spec.id),"customer_name":spec.customer_name,"version":spec.version,"provisional_at":spec.provisional_at,"provisional_by":spec.provisional_by,"missing":missing})
    return {"until":provisional_until().isoformat(),"open":provisional_open(),"specs":rows}


@router.get("/specs/{spec_id}/season-blockers")
def read_blockers(spec_id: uuid.UUID,db: Session=Depends(get_db),plant: dict=Depends(get_current_plant_scope),user: dict=Depends(get_current_user)):
    spec=load_visible_spec(db,spec_id,plant)
    if not spec.seasonal_model:return {"spec_id":str(spec.id),"status":spec.status,"seasonal_model":False,"blockers":[]}
    try:blockers=seasonal_blockers(db,spec)
    except (ValueError,TypeError,RuleError) as exc:blockers=[f"Specification data is incomplete: {exc}"]
    open_revision=db.query(SpecificationSheet).filter(SpecificationSheet.supersedes_spec_id==spec.id,SpecificationSheet.active==True,SpecificationSheet.status.in_(["draft","review"])).first()
    readiness={r.season:{"ready":r.ready,**(r.details or {})} for r in db.query(SpecReadiness).filter_by(spec_id=spec.id).all()}
    return {"spec_id":str(spec.id),"status":spec.status,"seasonal_model":True,"blockers":blockers,"ready_to_submit":not blockers,"open_revision":{"id":str(open_revision.id),"version":open_revision.version,"status":open_revision.status} if open_revision else None,"supersedes_spec_id":str(spec.supersedes_spec_id) if spec.supersedes_spec_id else None,"provisional_revision_allowed":provisional_revision_allowed(db,spec),"production":readiness}


@router.get("/specs/{spec_id}/recipes/{season}/history")
def recipe_history(spec_id: uuid.UUID,season: str,db: Session=Depends(get_db),plant: str=Depends(get_current_plant),user: dict=Depends(get_current_user)):
    spec=load_spec(db,spec_id,plant);season_key(season)
    rows=db.query(RecipeHeader).filter_by(lineage_id=spec.lineage_id,season=season).order_by(RecipeHeader.season_revision.desc()).limit(100).all()
    return [recipe_dict(r) for r in rows]


@router.put("/specs/{spec_id}/recipes/{season}/revision")
def save_revision(spec_id: uuid.UUID,season: str,payload: RecipeEdit,db: Session=Depends(get_db),plant: str=Depends(get_current_plant),user: dict=Depends(require_role(["Owner","Admin"]))):
    season_key(season);key=f"recipe-revision:{plant}:{payload.request_id}";prior=receipt(db,key,payload.model_dump())
    if prior:return prior
    try:
        response=httpx.get(f"{os.getenv('MASTERDATA_SERVICE_URL','http://127.0.0.1:18002')}/master/papers/",headers={"Authorization":f"Bearer {user.get('token','')}","X-Plant-ID":plant},timeout=8)
        response.raise_for_status();db.info['season_papers']={str(p['id']):p for p in response.json() if p.get('active',True)};active=set(db.info['season_papers'])
    except (httpx.HTTPError,ValueError) as exc:raise HTTPException(503,"Could not validate recipe papers") from exc
    if any(str(layer.get('paper_id')) not in active for layer in payload.layers):raise HTTPException(422,"Recipe paper must be active in this plant")
    lock_state(db);prior=receipt(db,key,payload.model_dump())
    if prior:return prior
    why=reason_choice(payload,"SPEC_REVISION",user,"this recipe revision",plant=plant)
    note=why.text
    spec=load_spec(db,spec_id,plant,True)
    if spec.status!="approved":raise HTTPException(409,"Use document save for draft spec recipes")
    binding=db.query(RecipeBinding).filter_by(spec_id=spec.id,season=season).one(); current=db.get(RecipeHeader,binding.draft_recipe_id or binding.recipe_id)
    version_check(current.row_version,payload.expected_version)
    if binding.draft_recipe_id:
        recipe=current;recipe.layers.clear();db.flush();fill_layers(recipe,payload.layers,plant);recipe.sheet_rows=canonical_recipe_rows(spec,payload.layers,db.info.get('season_papers',{}));recipe.notes=note;recipe.change_note=note;recipe.row_version+=1;db.flush();recipe.content_hash=recipe_hash(recipe)
    else:
        recipe=new_recipe(db,spec,season,payload.layers,payload.sheet_rows,user,note,current);binding.draft_recipe_id=recipe.id
    binding.confirmed_hash=confirmation_hash(spec,recipe) if payload.confirm else None
    return complete(db,key,payload.model_dump(),document_dict(db,spec),user,"season_recipe_revision_saved",note,spec_ids=[spec.id],reason=why)


@router.post("/specs/{spec_id}/recipes/{season}/approve")
def approve_revision(spec_id: uuid.UUID,season: str,payload: Command,db: Session=Depends(get_db),plant: str=Depends(get_current_plant),user: dict=Depends(require_role(["Owner","Admin"]))):
    season_key(season);lock_state(db);key=f"recipe-approve:{plant}:{payload.request_id}";prior=receipt(db,key,payload.model_dump())
    if prior:return prior
    spec=load_spec(db,spec_id,plant,True);binding=db.query(RecipeBinding).filter_by(spec_id=spec.id,season=season).one()
    if not binding.draft_recipe_id:raise HTTPException(409,"No open recipe revision")
    recipe=db.get(RecipeHeader,binding.draft_recipe_id);version_check(recipe.row_version,payload.expected_version)
    errors=recipe_blockers(recipe,db,spec)
    if binding.confirmed_hash!=confirmation_hash(spec,recipe):errors.append("Confirm the current recipe revision")
    profile=resolved(db,spec,season)
    if profile["unresolved"] or profile["conflicts"]:errors.append("QC profile is unresolved/conflicting")
    if errors:raise HTTPException(409,{"code":"RECIPE_NOT_READY","blockers":errors})
    recipe.status="approved";recipe.approved_by=user["sub"];binding.recipe_id=recipe.id;binding.draft_recipe_id=None;binding.approved=True;binding.approved_context=confirmation_hash(spec,recipe)
    return complete(db,key,payload.model_dump(),document_dict(db,spec),user,"season_recipe_revision_approved",payload.note,spec_ids=[spec.id])


def global_owner(user):
    allowed={str(v).upper() for v in user.get("allowed_plants",[])}
    a=bool(allowed&{"PLANT_A","00000000-0000-0000-0000-0000000000A1"})
    b=bool(allowed&{"PLANT_B","00000000-0000-0000-0000-0000000000B2"})
    if "Owner" not in user.get("roles",[]) or not(a and b):raise HTTPException(403,"Global Owner capability with both plants is required")


def switch_preview(db,to):
    state=db.get(SeasonState,"ORGANIZATION");blocked=[];ready=0;basis=[]
    for spec in db.query(SpecificationSheet).filter_by(active=True,status="approved").all():
        binding=db.query(RecipeBinding).filter_by(spec_id=spec.id,season=to,approved=True).first()
        problems=[]
        if not binding:problems.append("Approved season recipe missing")
        try:
            profile=resolved(db,spec,to)
            basis.append((str(spec.id),spec.write_revision,str(binding.recipe_id) if binding else None,db.get(RecipeHeader,binding.recipe_id).content_hash if binding else None,profile["fingerprint"]))
            if profile["unresolved"] or profile["conflicts"]:problems.append("QC references unresolved/conflicting")
        except HTTPException:problems.append("QC rules not published")
        except (ValueError,TypeError,RuleError) as exc:problems.append(f"Specification data incomplete: {exc}")
        if problems:blocked.append({"spec_id":str(spec.id),"customer":spec.customer_name,"plant_id":spec.plant_id,"blockers":problems})
        else:ready+=1
    authorizations=db.query(ReleaseAuthorization.status,ReleaseAuthorization.season,func.count(ReleaseAuthorization.id)).group_by(ReleaseAuthorization.status,ReleaseAuthorization.season).all()
    result={"to":to,"epoch":state.epoch if state else 0,"ready":ready,"blocked_count":len(blocked),"blocked":blocked[:50],"pending_authorizations":sum(n for status,season,n in authorizations if status=="AUTHORIZED"),"released_cards":sum(n for status,season,n in authorizations if status=="COMMITTED"),"frozen_releases":[{"status":status,"season":season,"count":n} for status,season,n in authorizations]}
    result["fingerprint"]=fingerprint({**result,"all_blocked":blocked,"basis":sorted(basis),"configuration":[(str(r.id),r.fingerprint) for r in db.query(RuleVersion).filter_by(status="PUBLISHED").order_by(RuleVersion.id).all()]});return result


@router.post("/season/switch/preview")
def preview_switch(body: dict,db: Session=Depends(get_db),user: dict=Depends(require_role(["Owner"]))):
    global_owner(user)
    return switch_preview(db,season_key(body.get("to")))


@router.post("/season/switch")
def switch_season(payload: Switch,db: Session=Depends(get_db),user: dict=Depends(require_role(["Owner"]))):
    global_owner(user)
    season_key(payload.to);state=lock_state(db);key=f"switch:{payload.request_id}";prior=receipt(db,key,payload.model_dump())
    if prior:return prior
    version_check(state.epoch,payload.expected_version)
    why=reason_choice(payload,"SEASON_SWITCH",user,"switching the production season")
    preview=switch_preview(db,payload.to)
    if preview["fingerprint"]!=payload.preview_fingerprint:raise HTTPException(409,"Season preview changed; review it again")
    if preview["blocked_count"] and not payload.acknowledge_blocked:raise HTTPException(409,"Acknowledge that listed specifications cannot release until their seasonal setup is ready")
    state.active_season=payload.to;state.epoch+=1;state.switched_by=user["sub"];state.switched_at=datetime.utcnow()
    return complete(db,key,payload.model_dump(),{"active_season":state.active_season,"epoch":state.epoch,"preview":preview},user,"production_season_switched",why.text,reason=why)


@router.get("/season/history")
def season_history(db: Session=Depends(get_db),user: dict=Depends(require_role(["Owner"]))):
    global_owner(user)
    return [{"action":r.action,"actor":r.actor,"note":r.note,"reason_code":r.reason_code,"reason_label":r.reason_label,"payload":r.payload,"created_at":r.created_at} for r in db.query(SeasonEvent).filter(SeasonEvent.action.in_(["production_season_switched","season_initialized"])).order_by(SeasonEvent.created_at.desc()).limit(100).all()]


@router.get("/season/release-authorizations")
def pending_release_bundles(db:Session=Depends(get_db),plant:str=Depends(get_current_plant),user:dict=Depends(get_current_user)):
    return [{"id":str(a.id),"operation_key":a.operation_key,"bundle":a.bundle,"status":a.status,"bundle_hash":a.bundle_hash} for a in db.query(ReleaseAuthorization).filter_by(plant_id=plant,status="AUTHORIZED").all()]


@router.post("/season/release-authorizations/{authorization_id}/acknowledge")
def acknowledge_release(authorization_id:uuid.UUID,payload:AuthorizationAck,db:Session=Depends(get_db),plant:str=Depends(get_current_plant),user:dict=Depends(get_current_user)):
    if user.get("service")!="production-effects" or "ProductionEffects" not in user.get("roles",[]):raise HTTPException(403,"Production service identity required")
    lock_state(db);a=db.query(ReleaseAuthorization).filter_by(id=authorization_id,plant_id=plant).with_for_update().first()
    if not a:raise HTTPException(404,"Release authorization not found")
    if a.bundle_hash!=payload.bundle_hash:raise HTTPException(409,"Release bundle hash changed")
    if a.status=="COMMITTED":
        if a.job_card_id!=payload.job_card_id:raise HTTPException(409,"Release already belongs to a different card")
        return {"authorization_id":str(a.id),"status":a.status,"job_card_id":str(a.job_card_id)}
    a.status="COMMITTED";a.job_card_id=payload.job_card_id;a.acknowledged_at=datetime.utcnow()
    return complete(db,f"release-ack:{a.id}",payload.model_dump(),{"authorization_id":str(a.id),"status":a.status,"job_card_id":str(a.job_card_id)},user,"season_release_acknowledged")


def release_blockers(db,spec,season):
    """Everything that stops a job card being released from this spec now, in one list."""
    blockers=[] if spec.status=="approved" and spec.active else ["Specification must be approved and live"]
    provisional=bool(getattr(spec,"provisional",False))
    if provisional and not provisional_open():
        blockers.append(f"Provisional spec: releases on incomplete specs stopped after {provisional_until():%d %b %Y}. Complete the spec and approve it fully.")
    # A provisional spec (client 4 Dec 2026) releases on the minimum: footer and QC gaps are listed on the card, not blockers.
    if not provisional:blockers+=common_release_blockers(spec)
    season_name="Monsoon" if season=="MONSOON" else "Rest of year"
    binding=db.query(RecipeBinding).filter_by(spec_id=spec.id,season=season,approved=True).first()
    recipe=db.get(RecipeHeader,binding.recipe_id) if binding else None
    if not binding:blockers.append(f"{season_name}: approved paper recipe required (add it as a recipe revision on the spec sheet)")
    elif recipe.status!='approved' or binding.approved_context!=confirmation_hash(spec,recipe):blockers.append(f"{season_name}: approve the selected recipe for the current specification before release")
    profile=resolved(db,spec,season)
    if provisional:return blockers,profile,binding,recipe
    for item in profile["unresolved"]:blockers.append(f"QC {item['stage'].title()} {item['parameter']}: missing {', '.join(item['refs'])} on the specification")
    for item in profile["conflicts"]:blockers.append(f"QC {item['stage'].title()} {item['parameter']}: minimum {item['min']:g} is above maximum {item['max']:g}")
    return blockers,profile,binding,recipe


@router.get("/specs/{spec_id}/release-readiness")
def release_readiness(spec_id: uuid.UUID,db: Session=Depends(get_db),plant: dict=Depends(get_current_plant_scope),user: dict=Depends(get_current_user)):
    """Live check used by the release dialog before Sales commits a release lot."""
    spec=load_visible_spec(db,spec_id,plant)
    if not spec.seasonal_model:return {"spec_id":str(spec.id),"seasonal_model":False,"ready":True,"blockers":[]}
    state=db.get(SeasonState,"ORGANIZATION");season=state.active_season if state else "ROY"
    try:blockers=release_blockers(db,spec,season)[0]
    except HTTPException as exc:blockers=[exc.detail if isinstance(exc.detail,str) else (exc.detail or {}).get("message","Season QC rules are not published")]
    except (ValueError,TypeError,RuleError) as exc:blockers=[f"Specification data is incomplete: {exc}"]
    return {"spec_id":str(spec.id),"seasonal_model":True,"season":season,"ready":not blockers,"blockers":blockers}


@router.post("/specs/{spec_id}/release-authorizations")
def authorize_release(spec_id: uuid.UUID,payload: Authorize,db: Session=Depends(get_db),plant: str=Depends(get_current_plant),user: dict=Depends(require_role(["Owner","Admin","Planner","PlantManager","Sales"]))):
    # Sales releases fully (user answer 30 Oct 2026): a Sales release makes the job card at once.
    prior=db.query(ReleaseAuthorization).filter_by(plant_id=plant,operation_key=payload.request_id).first()
    request_hash=fingerprint({"spec_id":str(spec_id),**payload.model_dump(mode="json")})
    if prior:
        if prior.request_hash!=request_hash:raise HTTPException(409,"Release key reused with different inputs")
        return {"authorization_id":str(prior.id),"bundle":prior.bundle,"bundle_hash":prior.bundle_hash,"replayed":True}
    try:
        response=httpx.get(f"{os.getenv('SALES_SERVICE_URL','http://127.0.0.1:18004')}/sales-orders/lines/{payload.sales_order_line_id}",headers={"Authorization":f"Bearer {user.get('token','')}","X-Plant-ID":plant},timeout=8)
        response.raise_for_status();line=response.json()
    except (httpx.HTTPError,ValueError) as exc:raise HTTPException(503,"Could not verify the sales release context") from exc
    if str(line.get("approved_spec_id"))!=str(spec_id) or payload.quantity>float(line.get("qty") or 0)-float(line.get("fulfilled_qty") or 0):raise HTTPException(409,"Sales line does not authorize this specification/quantity")
    state=lock_state(db)
    # Another release may have authorized this operation while references were read.
    prior=db.query(ReleaseAuthorization).filter_by(plant_id=plant,operation_key=payload.request_id).first()
    if prior:
        if prior.request_hash!=request_hash:raise HTTPException(409,"Release key reused with different inputs")
        return {"authorization_id":str(prior.id),"bundle":prior.bundle,"bundle_hash":prior.bundle_hash,"replayed":True}
    reserved=sum(int(a.bundle.get("quantity") or 0) for a in db.query(ReleaseAuthorization).filter_by(plant_id=plant).filter(ReleaseAuthorization.bundle["sales_order_line_id"].as_string()==str(payload.sales_order_line_id)).all())
    if reserved+payload.quantity>float(line.get("released_qty") or 0):raise HTTPException(409,"Season authorization exceeds the quantity released by Sales; synchronize or reconcile the existing release")
    spec=load_spec(db,spec_id,plant,True)
    if spec.status!="approved" or not spec.active:raise HTTPException(409,"Active approved specification required")
    if payload.expected_version is not None:version_check(spec.write_revision,payload.expected_version)
    blockers,profile,binding,recipe=release_blockers(db,spec,state.active_season)
    if blockers:raise HTTPException(409,{"code":"SPEC_NOT_READY","season":state.active_season,"blockers":blockers})
    data=spec_values(spec,db);data["qc_profile"]=profile
    frozen_recipe=recipe_dict(recipe)
    labels={str(r['paper_id']):{'code':r.get('code'),'variety':r.get('variety')} for r in recipe.sheet_rows or []}
    frozen_recipe['sheet_rows']=canonical_recipe_rows(spec,frozen_recipe['layers'],labels)
    if getattr(spec,"provisional",False):
        # Provisional spec (client 4 Dec 2026): theory may be incomplete; the card is marked, never blocked.
        try:bom=generate_bom(str(recipe.id),None,None,db,spec_override=spec)
        except (ValueError,TypeError,ZeroDivisionError,HTTPException):bom=None
        try:yld=calculate_yield(str(spec.id),None,db)
        except (ValueError,TypeError,ZeroDivisionError,HTTPException):yld=None
    else:
        bom=generate_bom(str(recipe.id),None,None,db,spec_override=spec);yld=calculate_yield(str(spec.id),None,db)
    bundle=jsonable_encoder({"schema_version":2,"entry_model":"V2","season":state.active_season,"season_epoch":state.epoch,"spec":data,"recipe":frozen_recipe,"qc_profile":profile,"bom":bom,"yield":yld,"provisional":bool(getattr(spec,"provisional",False)),"quantity":payload.quantity,"sales_order_line_id":str(payload.sales_order_line_id)})
    auth=ReleaseAuthorization(plant_id=plant,operation_key=payload.request_id,request_hash=request_hash,spec_id=spec.id,season=state.active_season,epoch=state.epoch,bundle=bundle,bundle_hash=fingerprint(bundle),authorized_by=user["sub"])
    db.add(auth);db.flush(); result={"authorization_id":str(auth.id),"bundle":bundle,"bundle_hash":auth.bundle_hash}
    return complete(db,f"authorization:{plant}:{payload.request_id}",payload.model_dump(),result,user,"season_release_authorized")
