from __future__ import annotations

import json
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.database import get_db
from app.services.tenant_resolver import TenantContext

router = APIRouter(prefix="/dashboards", tags=["dashboards"])


class PageIn(BaseModel):
    name: str


class LayoutIn(BaseModel):
    dashboard_page_id: str | None = None
    visualization_config: dict | None = None
    layout_config: dict | None = None


@router.get("")
def pages(ctx: TenantContext = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.execute(text("""
        SELECT id,name,sort_order,created_at,updated_at
        FROM dashboard_pages WHERE user_id=:uid
        ORDER BY sort_order,created_at
    """), {"uid": ctx.user_id}).mappings().all()
    return [dict(r) for r in rows]


@router.post("")
def create_page(body: PageIn, ctx: TenantContext = Depends(get_current_user), db: Session = Depends(get_db)):
    name = body.name.strip()[:80] or "Dashboard"
    row = db.execute(text("""
        INSERT INTO dashboard_pages(user_id,name,sort_order)
        VALUES (:uid,:name,(SELECT COALESCE(MAX(sort_order),-1)+1 FROM dashboard_pages WHERE user_id=:uid))
        RETURNING id,name,sort_order
    """), {"uid": ctx.user_id, "name": name}).mappings().first()
    db.commit()
    return dict(row)


@router.put("/{page_id}")
def rename_page(page_id: str, body: PageIn, ctx: TenantContext = Depends(get_current_user), db: Session = Depends(get_db)):
    row = db.execute(text("""
        UPDATE dashboard_pages SET name=:name, updated_at=now()
        WHERE id=:id AND user_id=:uid
        RETURNING id,name,sort_order
    """), {"id": page_id, "uid": ctx.user_id, "name": body.name.strip()[:80] or "Dashboard"}).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="Dashboard not found.")
    db.commit()
    return dict(row)


@router.delete("/{page_id}")
def delete_page(page_id: str, ctx: TenantContext = Depends(get_current_user), db: Session = Depends(get_db)):
    result = db.execute(text("DELETE FROM dashboard_pages WHERE id=:id AND user_id=:uid"), {"id": page_id, "uid": ctx.user_id})
    db.commit()
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Dashboard not found.")
    return {"deleted": True}


@router.put("/items/{item_id}/layout")
def update_item_layout(item_id: str, body: LayoutIn, ctx: TenantContext = Depends(get_current_user), db: Session = Depends(get_db)):
    row = db.execute(text("""
        UPDATE pinned_items
        SET dashboard_page_id=:page_id,
            visualization_config=CAST(:viz AS jsonb),
            layout_config=CAST(:layout AS jsonb)
        WHERE id=:id AND user_id=:uid
        RETURNING id
    """), {
        "id": item_id,
        "uid": ctx.user_id,
        "page_id": body.dashboard_page_id,
        "viz": json.dumps(body.visualization_config) if body.visualization_config is not None else None,
        "layout": json.dumps(body.layout_config) if body.layout_config is not None else None,
    }).scalar()
    if not row:
        raise HTTPException(status_code=404, detail="Dashboard item not found.")
    db.commit()
    return {"status": "ok"}
