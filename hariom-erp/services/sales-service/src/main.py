from fastapi import FastAPI
from sqlalchemy import text
from .database import engine, Base
from . import number_series  # noqa: F401
from .routers import sales_orders
from .routers import release_returns

Base.metadata.create_all(bind=engine)


def _ensure_schema_compatibility():
    # Backward-compatible patch for long-lived local DB volumes.
    with engine.begin() as connection:
        connection.execute(
            text("ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS parchment_color VARCHAR(100)")
        )
        connection.execute(
            text("ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS line_no DOUBLE PRECISION DEFAULT 1")
        )
        connection.execute(
            text("ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS product_code VARCHAR(120)")
        )
        connection.execute(
            text("ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS rate_per_pc DOUBLE PRECISION")
        )
        connection.execute(
            text("ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS plant_id UUID")
        )
        connection.execute(
            text("ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS po_number VARCHAR(100)")
        )
        connection.execute(
            text("ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS po_date DATE")
        )
        connection.execute(
            text("ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS origin VARCHAR(20)")
        )
        connection.execute(
            text("ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS origin_review_required BOOLEAN DEFAULT FALSE")
        )
        connection.execute(
            text("ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS internal_order_date DATE")
        )
        connection.execute(
            text("ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS parchment_required BOOLEAN")
        )
        connection.execute(
            text("ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS parchment_color_id UUID")
        )
        connection.execute(
            text("ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS schedule_revision INTEGER DEFAULT 0")
        )
        for statement in (
            "ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS expiry_date DATE",
            # Owner / Admin approving an order they entered themselves (user decision 2026-10-30).
            "ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS self_approved_role VARCHAR(20)",
            "ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS hold_reason TEXT",
            "ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS held_at TIMESTAMP",
            "ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS held_by VARCHAR(200)",
            "ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS hold_prev_status VARCHAR(40)",
            # Customer hold & close takes an order cancel / short close reason code too (2026-10-26).
            "ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS hold_reason_code VARCHAR(40)",
            "ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS hold_qty DOUBLE PRECISION NOT NULL DEFAULT 0",
            "ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS size_label VARCHAR(160)",
            # Delivery date is optional everywhere (client 2026-10-28).
            "ALTER TABLE sales_order_lines ALTER COLUMN due_date DROP NOT NULL",
            "ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS closure_kind VARCHAR(20)",
            "ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS closure_reason_code VARCHAR(40)",
            "ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS closure_reason VARCHAR(200)",
            "ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS closure_note TEXT",
            "ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS closure_by VARCHAR(200)",
            "ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS closure_at TIMESTAMP",
            # Reasons are master codes (owner decision 4, 1 Nov 2026): every customer hold, resume and
            # hold ended by a cancel / short close is kept here (code, label, note, who, when) for the timeline.
            "ALTER TABLE sales_orders ADD COLUMN IF NOT EXISTS hold_history JSONB",
            "CREATE INDEX IF NOT EXISTS ix_sales_orders_closure_reason_code ON sales_orders (closure_reason_code)",
            "CREATE INDEX IF NOT EXISTS ix_sales_orders_closure_kind ON sales_orders (closure_kind)",
            "ALTER TABLE sales_order_lines ADD COLUMN IF NOT EXISTS short_closed_qty DOUBLE PRECISION NOT NULL DEFAULT 0",
            "CREATE INDEX IF NOT EXISTS ix_sales_orders_expiry_date ON sales_orders (expiry_date)",
            # Color breakup per line + one color per release lot (job card = one color).
            "ALTER TABLE sales_order_release_lots ADD COLUMN IF NOT EXISTS parchment_color VARCHAR(100)",
            "ALTER TABLE sales_order_release_lots ADD COLUMN IF NOT EXISTS parchment_color_id UUID",
            "ALTER TABLE sales_order_release_lots ADD COLUMN IF NOT EXISTS release_remark VARCHAR(240)",
            "ALTER TABLE sales_order_number_counters ALTER COLUMN date_key TYPE VARCHAR(64)",
            "ALTER TABLE sales_order_release_lots ADD COLUMN IF NOT EXISTS returned_qty DOUBLE PRECISION NOT NULL DEFAULT 0",
            "ALTER TABLE sales_order_release_lots ADD COLUMN IF NOT EXISTS source_release_lot_id UUID",
            # Balance returned by a job card force close / stage short close carries the master reason that
            # production checked (owner decision 4, 1 Nov 2026): code, label at the time, note, "Label — note".
            "ALTER TABLE sales_order_release_lots ADD COLUMN IF NOT EXISTS returned_reason TEXT",
            "ALTER TABLE sales_order_release_lots ADD COLUMN IF NOT EXISTS returned_reason_code VARCHAR(40)",
            "ALTER TABLE sales_order_release_lots ADD COLUMN IF NOT EXISTS returned_reason_label VARCHAR(200)",
            "ALTER TABLE sales_order_release_lots ADD COLUMN IF NOT EXISTS returned_reason_note TEXT",
            "ALTER TABLE sales_order_release_lot_returns ADD COLUMN IF NOT EXISTS reason_code VARCHAR(40)",
            "ALTER TABLE sales_order_release_lot_returns ADD COLUMN IF NOT EXISTS reason_label VARCHAR(200)",
            "ALTER TABLE sales_order_release_lot_returns ADD COLUMN IF NOT EXISTS reason_note TEXT",
            "ALTER TABLE sales_order_release_lot_returns ADD COLUMN IF NOT EXISTS reverse_reason_code VARCHAR(40)",
            "ALTER TABLE sales_order_release_lot_returns ADD COLUMN IF NOT EXISTS reverse_reason_label VARCHAR(200)",
            "CREATE INDEX IF NOT EXISTS ix_sales_order_line_colors_line ON sales_order_line_colors (sales_order_line_id)",
            # Colour-wise commercial rate (NULL = the line rate applies).
            "ALTER TABLE sales_order_line_colors ADD COLUMN IF NOT EXISTS rate_per_pc DOUBLE PRECISION",
            # Existing single-color lines become one split for the full line qty (behaviour unchanged).
            "INSERT INTO sales_order_line_colors (id, sales_order_line_id, color_id, color, qty, created_at) "
            "SELECT md5('hariom-line-color:' || l.id::text)::uuid, l.id, l.parchment_color_id, l.parchment_color, l.qty, NOW() "
            "FROM sales_order_lines l "
            "WHERE COALESCE(l.parchment_required, FALSE) AND l.parchment_color IS NOT NULL AND btrim(l.parchment_color) <> '' "
            "AND NOT EXISTS (SELECT 1 FROM sales_order_line_colors c WHERE c.sales_order_line_id = l.id)",
            "UPDATE sales_order_release_lots r SET parchment_color = l.parchment_color, parchment_color_id = l.parchment_color_id "
            "FROM sales_order_lines l WHERE r.sales_order_line_id = l.id AND r.parchment_color IS NULL "
            "AND COALESCE(l.parchment_required, FALSE) AND l.parchment_color IS NOT NULL",
            # Default validity for orders created before expiry existed: PO/order date + 45 days.
            "UPDATE sales_orders SET expiry_date = COALESCE(po_date, internal_order_date, created_at::date) + 45 "
            "WHERE expiry_date IS NULL AND COALESCE(po_date, internal_order_date, created_at::date) IS NOT NULL",
        ):
            connection.execute(text(statement))
        # Historical origin: a blank PO number is not evidence the order was internal.
        connection.execute(
            text(
                """
                UPDATE sales_orders
                SET origin = 'CUSTOMER_PO', origin_review_required = FALSE
                WHERE origin IS NULL
                  AND po_number IS NOT NULL
                  AND btrim(po_number) <> ''
                """
            )
        )
        connection.execute(
            text(
                """
                UPDATE sales_orders
                SET origin = 'REVIEW', origin_review_required = TRUE
                WHERE origin IS NULL
                """
            )
        )
        connection.execute(
            text("ALTER TABLE sales_orders ALTER COLUMN origin SET DEFAULT 'CUSTOMER_PO'")
        )
        connection.execute(
            text(
                """
                UPDATE sales_order_lines
                SET parchment_required = TRUE
                WHERE parchment_required IS NULL
                  AND parchment_color IS NOT NULL
                  AND btrim(parchment_color) <> ''
                """
            )
        )
        connection.execute(
            text(
                """
                UPDATE sales_order_lines
                SET parchment_required = FALSE
                WHERE parchment_required IS NULL
                """
            )
        )
        connection.execute(
            text("ALTER TABLE sales_order_lines ALTER COLUMN parchment_required SET DEFAULT FALSE")
        )
        connection.execute(
            text(
                "CREATE TABLE IF NOT EXISTS sales_order_delivery_schedules ("
                "id UUID PRIMARY KEY, "
                "sales_order_id UUID NOT NULL REFERENCES sales_orders(id), "
                "sales_order_line_id UUID NOT NULL REFERENCES sales_order_lines(id), "
                "plant_id VARCHAR(50) NOT NULL, "
                "delivery_date DATE NOT NULL, "
                "quantity DOUBLE PRECISION NOT NULL, "
                "status VARCHAR(30) NOT NULL DEFAULT 'committed', "
                "revision INTEGER NOT NULL DEFAULT 1, "
                "created_by VARCHAR(200), "
                "created_at TIMESTAMP, "
                "updated_at TIMESTAMP"
                ")"
            )
        )
        connection.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_delivery_schedules_line_date "
                "ON sales_order_delivery_schedules (sales_order_line_id, delivery_date)"
            )
        )
        connection.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_delivery_schedules_plant_status "
                "ON sales_order_delivery_schedules (plant_id, status)"
            )
        )
        connection.execute(
            text(
                "CREATE TABLE IF NOT EXISTS sales_order_schedule_allocations ("
                "id UUID PRIMARY KEY, "
                "delivery_schedule_id UUID NOT NULL REFERENCES sales_order_delivery_schedules(id), "
                "release_lot_id UUID NOT NULL REFERENCES sales_order_release_lots(id), "
                "quantity DOUBLE PRECISION NOT NULL, "
                "created_at TIMESTAMP, "
                "CONSTRAINT uq_schedule_release_alloc UNIQUE (delivery_schedule_id, release_lot_id)"
                ")"
            )
        )


def backfill_order_number_counters() -> dict[str, int]:
    """Keep the atomic SO counter at or above existing ``order_no`` values.

    Pre-counter rows (and any inserts that raced a stale counter) can leave
    ``sales_order_number_counters.last_seq`` behind ``MAX(order_no)``. The next
    increment then 500s on ``sales_orders_order_no_key``. Idempotent: only
    raises last_seq, never rewrites order numbers.
    """
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS sales_order_number_counters (
                    date_key VARCHAR(8) PRIMARY KEY,
                    last_seq INTEGER NOT NULL DEFAULT 0
                )
                """
            )
        )
        result = connection.execute(
            text(
                """
                INSERT INTO sales_order_number_counters (date_key, last_seq)
                SELECT substring(order_no FROM 4 FOR 8) AS date_key,
                       MAX(CAST(substring(order_no FROM 13) AS INTEGER)) AS last_seq
                FROM sales_orders
                WHERE order_no ~ '^SO-[0-9]{8}-[0-9]{4}$'
                GROUP BY 1
                ON CONFLICT (date_key) DO UPDATE
                SET last_seq = GREATEST(
                    sales_order_number_counters.last_seq,
                    EXCLUDED.last_seq
                )
                """
            )
        )
        updated = int(result.rowcount or 0)
    print(f"[schema-compat] sales order number counter backfill rows={updated}")
    return {"counter_rows": updated}


_ensure_schema_compatibility()
backfill_order_number_counters()

app = FastAPI(
    title="Hari Om Paper ERP - Sales Service",
    description="Sales order lifecycle and fulfillment tracking",
    version="1.0.0",
)

# Remembers the caller's sign-in so a new parchment colour can be checked against the master.
from .parchment_master import RequestContextMiddleware  # noqa: E402

app.add_middleware(RequestContextMiddleware)
app.include_router(number_series.router)
app.include_router(release_returns.router)
app.include_router(sales_orders.router)


@app.get("/")
def health_check():
    return {
        "status": "healthy",
        "service": "sales-service",
        "version": "1.0.0",
        "endpoints": [
            "/sales-orders",
            "/sales-orders/{id}",
            "/sales-orders/{id}/approve",
            "/sales-orders/{id}/release",
            "/sales-orders/pending",
            "/sales-orders/pending/export",
            "/sales-orders/{id}/delivery-schedules",
            "/sales-orders/lines/{line_id}/validate-dispatch",
            "/sales-orders/lines/{line_id}/record-dispatch",
        ],
    }


@app.get("/health")
def detailed_health():
    return {
        "status": "healthy",
        "service": "sales-service",
        "database": "connected",
    }

# 30 Nov Stream E: sales figures for the analytics reports in one call (no caps, follows the period).
from .routers import analytics_feed as _analytics_feed  # noqa: E402

app.include_router(_analytics_feed.router)

# 30 Nov Reports R2: per-customer figures for Customer 360 (no caps; one customer's page).
from .routers import analytics_customers as _analytics_customers  # noqa: E402

app.include_router(_analytics_customers.router)
