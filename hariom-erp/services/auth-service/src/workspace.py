from __future__ import annotations

from typing import Iterable

LANDING_PRIORITY = [
    "Owner",
    "Admin",
    "PlantManager",
    "QC",
    "Planner",
    "Store",
    "Dispatch",
    "Sales",
    # Transport desk (R3, 29 Nov 2026): trips, fuel, maintenance, driver pay, transport reports. Lands on /transport/trips.
    "Transport",
    # Accounts (29 Nov 2026, plan decision 12): reads the transport cost reports. Lands on /transport/reports.
    "Accounts",
    # Narrow desk roles (client request 2026-10-11): each owns one store/quality desk.
    "InwardQC",
    # In-process (stage) QC desk role (client request 2026-10-18).
    "InProcessQC",
    "GRN",
    "RMIssue",
    "Operator",
    # Gate desk only (6 Nov 2026): visitors in and out, bill-in photos, goods-out photos. Last, so a person
    # who holds another role as well lands on that role's desk.
    "Watchman",
]

BUSINESS_ROLE_ORDER = LANDING_PRIORITY.copy()
BUSINESS_ROLE_SET = set(BUSINESS_ROLE_ORDER)

ROLE_TO_LANDING = {
    "Owner": "Owner",
    "Admin": "Admin",
    "PlantManager": "PlantManager",
    "Planner": "Planner",
    "SpecMaker": "Planner",
    "SpecApprover": "Planner",
    "Production": "PlantManager",
    "Operator": "Operator",
    "SupervisorEntry": "PlantManager",
    "Store": "Store",
    "Dispatch": "Dispatch",
    "DispatchMaker": "Dispatch",
    "DispatchApprover": "Dispatch",
    "Sales": "Sales",
    "SOMaker": "Sales",
    "SOApprover": "Sales",
    "QC": "QC",
    "InwardQC": "InwardQC",
    "InProcessQC": "InProcessQC",
    "GRN": "GRN",
    "RMIssue": "RMIssue",
    "Watchman": "Watchman",
    "Transport": "Transport",
    "Accounts": "Accounts",
}

LEGACY_ROLE_NAMES = sorted({role for role in ROLE_TO_LANDING if role not in BUSINESS_ROLE_SET})

LANDING_LABELS = {
    "Owner": "Owner",
    "Admin": "Admin",
    "PlantManager": "Plant Manager",
    "QC": "Quality Control",
    "Planner": "Planner",
    "Store": "Store",
    "Dispatch": "Dispatch",
    "Sales": "Sales",
    "InwardQC": "Inward QC",
    "InProcessQC": "In-process QC",
    "GRN": "GRN / Goods Receipt",
    "RMIssue": "Raw Material Issue",
    "Operator": "Operator",
    "Watchman": "Watchman (gate)",
    "Transport": "Transport",
    "Accounts": "Accounts",
}

ROLE_CAPABILITIES = {
    "Owner": {
        "summary": "Full company visibility, dashboards, approvals, specs, stock close, and system oversight.",
        "permissions": [
            "analytics:view",
            "reports:view",
            "spec:create",
            "so:create",
            "so:approve",
            "planning:schedule",
            "production:entry",
            "production:close",
            "inventory:inward",
            "inventory:reserve",
            "inventory:close",
            "dispatch:create",
            "dispatch:approve",
            "dispatch:validate",
            "master:manage",
            "supplier:manage",
            "location:manage",
            "system:manage",
            "qc:disposition:approve",
        ],
    },
    "Admin": {
        "summary": "System setup, users, plants, machines, locations, masters, and role governance.",
        "permissions": [
            "analytics:view",
            "reports:view",
            "spec:create",
            "so:create",
            "so:approve",
            "planning:schedule",
            "production:entry",
            "production:close",
            "inventory:inward",
            "inventory:reserve",
            "inventory:close",
            "dispatch:create",
            "dispatch:approve",
            "dispatch:validate",
            "master:manage",
            "supplier:manage",
            "location:manage",
            "system:manage",
            "qc:disposition:approve",
        ],
    },
    "Sales": {
        "summary": "Customer PO, sales orders, release requests, and commercial tracking.",
        "permissions": ["so:create", "so:approve", "reports:view"],
    },
    "Planner": {
        "summary": "Release queue, three-day machine planning, tracker, MRP signals, and schedule reports.",
        "permissions": ["planning:schedule", "so:approve", "analytics:view", "reports:view"],
    },
    "PlantManager": {
        "summary": "Supervisor entry, machine execution, stage completion, decisions on QC-held batches, and reconciliation.",
        "permissions": ["production:entry", "production:close", "inventory:reserve", "qc:disposition:approve", "analytics:view", "reports:view"],
    },
    "QC": {
        "summary": "Assigned item, spec, job, and receipt quality context; inspections; holds; proposed dispositions; and permitted quality reports.",
        "permissions": [
            "qc:inspect",
            "qc:hold:create",
            "qc:disposition:propose",
            "reports:view",
        ],
    },
    "Store": {
        "summary": "RM inward, reel issue, locations, stock risk, opening load, and stock close support.",
        "permissions": ["inventory:inward", "inventory:reserve", "inventory:close", "supplier:manage", "reports:view"],
    },
    "Dispatch": {
        "summary": "Finished-goods readiness, challans, dispatch validation, and customer handoff.",
        "permissions": ["dispatch:create", "dispatch:approve", "dispatch:validate", "reports:view"],
    },
    "InwardQC": {
        "summary": "Incoming (inward) QC only: inspect received reels and lots against the approved material standards, release or reject them.",
        "permissions": ["qc:inspect:incoming", "qc:hold:create", "reports:view"],
    },
    "InProcessQC": {
        "summary": "In-process (stage) QC only: record winding, oven and process readings on each batch so the next stage can take it; raise holds on failures for the plant head's decision.",
        "permissions": ["qc:inspect:stage", "qc:hold:create", "reports:view"],
    },
    "GRN": {
        "summary": "Goods receipt only: receive supplier deliveries against approved POs, weigh reels/coils, print labels and keep the GRN register.",
        "permissions": ["inventory:inward", "inventory:grn", "reports:view"],
    },
    "RMIssue": {
        "summary": "Raw material issue only: issue reels and materials to job cards and machines, take returns, and trace issued stock.",
        "permissions": ["inventory:issue", "inventory:reserve", "reports:view"],
    },
    "Operator": {
        "summary": "QR scan, assigned job card, and simple floor input only.",
        "permissions": ["operator:scan", "production:entry"],
    },
    "Transport": {
        "summary": "Company vehicles and trips: close trips with km and expenses, fuel log, maintenance, tyres and batteries, driver pay, and the transport cost reports.",
        "permissions": ["transport:manage", "reports:view"],
    },
    "Accounts": {
        "summary": "Read-only accounts view: the transport cost reports (₹/kg per customer, vehicle cost, mileage, transporter payable).",
        "permissions": ["reports:view"],
    },
    "Watchman": {
        "summary": "Gate desk only: let visitors in and out, photograph bills coming in and goods going out with the Tally bill number. Sees only their own gate entries of the day.",
        "permissions": ["gate:desk"],
    },
}

OVERRIDE_RIGHTS = [
    {"key": "sales", "label": "Sales order rights", "roles": ["Sales"]},
    {"key": "planner", "label": "Planner board rights", "roles": ["Planner"]},
    {"key": "plant_floor", "label": "Supervisor / plant floor rights", "roles": ["PlantManager"]},
    {"key": "qc", "label": "Quality control rights", "roles": ["QC"]},
    {"key": "store", "label": "Inventory and stock-close rights", "roles": ["Store"]},
    {"key": "dispatch", "label": "Dispatch rights", "roles": ["Dispatch"]},
    {"key": "box_labels", "label": "Box label printing (before packing)", "roles": ["Store", "Planner", "PlantManager"]},
    {"key": "inward_qc", "label": "Inward QC rights", "roles": ["InwardQC"]},
    {"key": "in_process_qc", "label": "In-process QC rights", "roles": ["InProcessQC"]},
    {"key": "grn", "label": "Goods receipt (GRN) rights", "roles": ["GRN"]},
    {"key": "rm_issue", "label": "Raw material issue rights", "roles": ["RMIssue"]},
    {"key": "operator", "label": "QR operator rights", "roles": ["Operator"]},
    {"key": "watchman", "label": "Gate desk (watchman) rights", "roles": ["Watchman"]},
    {"key": "transport", "label": "Transport (trips, fuel, maintenance) rights", "roles": ["Transport"]},
    {"key": "accounts", "label": "Accounts (transport cost reports, read only)", "roles": ["Accounts"]},
    {"key": "reports", "label": "Reports and analytics visibility", "roles": ["Owner"]},
    {"key": "system", "label": "System setup rights", "roles": ["Admin"]},
]


def canonical_role_name(role: str | None) -> str | None:
    if not role:
        return None
    text = str(role).strip()
    return ROLE_TO_LANDING.get(text, text if text in BUSINESS_ROLE_SET else None)


def resolve_landing_role(role_names: Iterable[str]) -> str | None:
    normalized = {canonical_role_name(role) for role in role_names if canonical_role_name(role)}
    for landing in LANDING_PRIORITY:
        if landing in normalized:
            return landing
    return None


def landing_label(landing_role: str | None) -> str | None:
    if not landing_role:
        return None
    return LANDING_LABELS.get(landing_role, landing_role)


def seeded_role_groups() -> list[dict[str, object]]:
    grouped: list[dict[str, object]] = []
    for landing_role in LANDING_PRIORITY:
        grouped.append(
            {
                "landing_role": landing_role,
                "landing_label": landing_label(landing_role),
                "roles": [landing_role],
                "summary": ROLE_CAPABILITIES[landing_role]["summary"],
                "permissions": ROLE_CAPABILITIES[landing_role]["permissions"],
            }
        )
    return grouped
