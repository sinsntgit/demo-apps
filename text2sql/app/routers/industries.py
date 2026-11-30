"""Report industries (app/industries.py): administrators see the library, change a built-in industry for their company (a copy
that wins; going back to the built-in one removes the copy) or add their own. Company-checked and audited."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import industries
from ..db import get_db, now
from ..deps import admin_only, audit
from ..models import Connection, ReportIndustry, User

router = APIRouter(prefix="/api/industries", tags=["industries"])


class IndustryIn(BaseModel):
    name: str
    kpi_title: str = "Key figures"
    kpi_words: list[str] = []
    sections: list[dict] = []


def _out(db: Session, user: User) -> dict:
    lib = industries.for_company(db, user.company_id)
    used = {}
    for key, name in db.execute(select(Connection.industry, Connection.name).where(Connection.company_id == user.company_id)):
        used.setdefault(key or industries.DEFAULT, []).append(name)
    return {"industries": [{**v, "used_by": sorted(used.get(k, []))} for k, v in
                           sorted(lib.items(), key=lambda kv: (kv[0] != industries.DEFAULT, kv[1]["name"].lower()))],
            "groups": list(industries.GROUPS), "audiences": industries.AUDIENCE_GROUPS, "default": industries.DEFAULT}


@router.get("")
def library(user: User = Depends(admin_only), db: Session = Depends(get_db)):
    return _out(db, user)


@router.put("/{key}")
def save(key: str, body: IndustryIn, request: Request, user: User = Depends(admin_only), db: Session = Depends(get_db)):
    """Change an industry (a built-in one: the company's copy) or add a new one under this key."""
    if not industries.KEY.match(key):
        raise HTTPException(400, "The key must start with a letter and use only lower-case letters, digits and _ (for example pharma).")
    try:
        definition = industries.clean(body.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    row = db.scalar(select(ReportIndustry).where(ReportIndustry.company_id == user.company_id, ReportIndustry.key == key))
    if row is None:
        if key not in industries.BUILT_IN and len(industries.for_company(db, user.company_id)) >= 40:
            raise HTTPException(400, "A company can have at most 40 report industries.")
        row = ReportIndustry(company_id=user.company_id, key=key, definition=definition)
        db.add(row)
    row.definition, row.updated_by, row.updated_at = definition, user.id, now()
    audit(db, request, user, "industry.saved", definition["name"],
          f"{'changed built-in' if key in industries.BUILT_IN else 'own'} industry {key}: {len(definition['sections'])} sections")
    db.commit()
    return _out(db, user)


@router.delete("/{key}")
def reset(key: str, request: Request, user: User = Depends(admin_only), db: Session = Depends(get_db)):
    """A changed built-in industry goes back to the built-in one; an own industry is deleted (data models using it fall back to
    General business)."""
    row = db.scalar(select(ReportIndustry).where(ReportIndustry.company_id == user.company_id, ReportIndustry.key == key))
    if row is None:
        raise HTTPException(404, "Not found")
    name = (row.definition or {}).get("name", key)
    db.delete(row)
    if key not in industries.BUILT_IN:
        for c in db.scalars(select(Connection).where(Connection.company_id == user.company_id, Connection.industry == key)):
            c.industry = None
    audit(db, request, user, "industry.reset" if key in industries.BUILT_IN else "industry.deleted", name, key)
    db.commit()
    return _out(db, user)
