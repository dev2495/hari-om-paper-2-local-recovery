"""Vendor ↔ material links (30 Nov 2026, plan section 3).

One row per plant, vendor and material code: "this vendor supplies this material". PO create, open PO create and
a manual GRN list only the picked vendor's materials (with "Show all" for the buying roles). Materials keep their
codes (``item_code`` is the stock item code of the inventory service), so nothing else moves.

Every insert, change and removal goes to the audit outbox through the session (``shared/audit_outbox``), and the
router also emits a readable audit event. A new table, so ``create_all`` makes it on live at startup.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID

from .database import Base

# How a link was made: by hand in Masters › Vendors, from purchase history (day-one seed), or from the
# "Link <material> to <vendor>?" prompt on a PO / open PO / manual GRN.
LINK_SOURCES = ("HAND", "HISTORY", "PROMPT")


class VendorMaterialLink(Base):
    __tablename__ = "vendor_material_link"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plant_id = Column(String(50), nullable=False, index=True)
    supplier_id = Column(UUID(as_uuid=True), ForeignKey("supplier.id"), nullable=False, index=True)
    # Our material code (inventory item_code), the same code as on the PO and in stock.
    item_code = Column(String(50), nullable=False)
    # The inventory item id and name / type when the link was made (display and filter only; the code is the key).
    item_id = Column(String(64), nullable=True)
    item_name = Column(String(200), nullable=True)
    material_type = Column(String(30), nullable=True)
    # The vendor's own name for it (optional), e.g. "KRAFT 230 NS".
    vendor_item_name = Column(String(200), nullable=True)
    source = Column(String(20), nullable=False, default="HAND")
    added_by = Column(String(200), nullable=True)
    added_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_by = Column(String(200), nullable=True)
    updated_at = Column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("plant_id", "supplier_id", "item_code", name="uq_vendor_material_link"),
        Index("ix_vendor_material_link_plant_item", "plant_id", "item_code"),
    )
