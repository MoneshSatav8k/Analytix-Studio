"""
Dashboard pinning — private by default, shareable on request.

Every pin is created private to the user who made it. Row-Level
Security enforces this at the database level, not just in this file's
own logic (see database/private_dashboards.sql): a SELECT returns your
own pins PLUS anyone's pins that have been explicitly shared, while
INSERT/UPDATE/DELETE only ever work on pins you own — a user who can
see someone else's shared pin still can't unshare, edit, or delete it.

item_type shapes:
  'insight' -> payload = {"text": "..."}
  'table'   -> payload = {"columns": [...], "rows": [[...], ...]}
  'chart'   -> payload = {"columns": [...], "rows": [[...], ...]} — same
               shape as 'table'; item_type alone tells the dashboard to
               render it as a chart (via ChatDataChart) instead of a table.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import text
import json

from app.database import get_db
from app.auth.dependencies import get_current_user
from app.services.rbac import require_permission
from app.services.tenant_resolver import TenantContext

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


class NewPin(BaseModel):
    source: str        # "ask_ai" | "genie" | "use_case"
    item_type: str     # "insight" | "table" | "chart"
    title: str
    payload: dict


@router.get("/items")
def list_items(
    ctx: TenantContext = Depends(require_permission("dashboard:manage")),
    db: Session = Depends(get_db),
):
    """
    RLS already does the actual filtering here (own pins + anyone's
    shared pins) — this query is intentionally unqualified beyond that.
    is_owned_by_me is computed in Python from the already-known ctx.user_id
    rather than trusting is_shared alone, so the frontend can distinguish
    "my private pin", "my shared pin", and "someone else's shared pin"
    without a second round trip.
    """
    rows = db.execute(
        text(
            "SELECT p.id, p.source, p.item_type, p.title, p.payload, p.created_at, "
            "p.user_id, u.display_name AS owner_name "
            "FROM pinned_items p LEFT JOIN users u ON u.id = p.user_id "
            "ORDER BY p.created_at DESC"
        )
    ).mappings().all()
    return [
        {
            "id": str(r["id"]), "source": r["source"], "item_type": r["item_type"],
            "title": r["title"], "payload": r["payload"], "created_at": r["created_at"].isoformat(),
            "is_mine": str(r["user_id"]) == str(ctx.user_id),
            "owner_name": r["owner_name"],
        }
        for r in rows
    ]


@router.post("/items")
def create_item(
    body: NewPin,
    ctx: TenantContext = Depends(require_permission("dashboard:manage")),
    db: Session = Depends(get_db),
):
    """Always created private (is_shared defaults to false) — sharing is
    a deliberate, separate action via /items/{id}/share, never implicit
    at creation time."""
    row = db.execute(
        text(
            "INSERT INTO pinned_items (user_id, source, item_type, title, payload) "
            "VALUES (:user_id, :source, :item_type, :title, CAST(:payload AS JSONB)) "
            "RETURNING id"
        ),
        {
            "user_id": ctx.user_id, "source": body.source,
            "item_type": body.item_type, "title": body.title, "payload": json.dumps(body.payload),
        },
    ).mappings().first()
    db.commit()
    return {"id": str(row["id"])}


class UpdateChartPin(BaseModel):
    title: str
    chart_config: dict


@router.put("/items/{item_id}/chart")
def update_chart_item(
    item_id: str,
    body: UpdateChartPin,
    ctx: TenantContext = Depends(require_permission("dashboard:manage")),
    db: Session = Depends(get_db),
):
    """Owner-only update; preserve original data and unrelated payload fields."""
    title = body.title.strip()
    if not title or len(title) > 250:
        raise HTTPException(status_code=422, detail="Chart title must be between 1 and 250 characters")
    config = body.chart_config
    if len(json.dumps(config)) > 24000:
        raise HTTPException(status_code=422, detail="Chart configuration too large")
    row = db.execute(text(
        "UPDATE pinned_items SET title = :title, "
        "payload = jsonb_set(payload, '{chartConfig}', CAST(:config AS JSONB), true) "
        "WHERE id = :id AND user_id = :owner AND item_type = 'chart' RETURNING id"
    ), {"title": title, "config": json.dumps(config), "id": item_id, "owner": ctx.user_id}).first()
    if row is None:
        db.rollback()
        raise HTTPException(status_code=404, detail="Owned chart not found")
    db.commit()
    return {"id": str(row[0]), "saved": True}


@router.put("/items/{item_id}/share")
def share_item(item_id: str, ctx: TenantContext = Depends(require_permission("dashboard:manage")), db: Session = Depends(get_db)):
    raise HTTPException(status_code=410, detail="Share the whole dashboard instead of an individual item")


@router.put("/items/{item_id}/unshare")
def unshare_item(item_id: str, ctx: TenantContext = Depends(require_permission("dashboard:manage")), db: Session = Depends(get_db)):
    raise HTTPException(status_code=410, detail="Share the whole dashboard instead of an individual item")


@router.delete("/items/{item_id}")
def delete_item(
    item_id: str,
    ctx: TenantContext = Depends(require_permission("dashboard:manage")),
    db: Session = Depends(get_db),
):
    result = db.execute(text("DELETE FROM pinned_items WHERE id = :id"), {"id": item_id})
    db.commit()
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Item not found")
    return {"deleted": True}
