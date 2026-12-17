"""Load sample Quarterly Plan data so the Summary Sheet can be reviewed before Create PQS exists.

Creates a few projects named "[Sample] ..." and gives them plans for the last four FY
quarters. Only those sample projects are touched; real projects are never changed.

Run from backend/:
    python -m tools.seed_quarterly_plan          # add (or refresh) the sample data
    python -m tools.seed_quarterly_plan --clear  # remove the sample projects and their plans
"""
from __future__ import annotations

import random
import sys
from datetime import date

from app.db.database import SessionLocal, init_db
from app.db.models import Project, QpPlan, QpPlanMonth, QpPlanValue
from app.services.quarterly_plan_service import DERIVED, ITEM_KEYS, current_period, quarter_months

PREFIX = "[Sample] "
STRUCTURE = ["shuttering", "steel", "pcc", "rcc", "brick_4_5", "brick_9", "plaster_internal",
             "plaster_external", "waterproofing", "brick_bat_coba", "rr_stone"]
FINISHING = ["plaster_internal", "plaster_external", "tile_flooring", "tile_wall", "aac_block",
             "granite", "kitchen_granite", "kitchen_marble", "paint_internal", "paint_external",
             "kota_stone", "pop", "waterproofing"]
BASE = {  # typical monthly quantity per item
    "shuttering": 12000, "steel": 35, "pcc": 60, "rcc": 220, "plaster_internal": 11000,
    "plaster_external": 7000, "brick_4_5": 2500, "brick_9": 5000, "tile_flooring": 6000,
    "tile_wall": 4000, "aac_block": 3500, "granite": 1200, "kitchen_granite": 400,
    "kitchen_marble": 300, "waterproofing": 3000, "brick_bat_coba": 2500, "rr_stone": 900,
    "paint_internal": 15000, "paint_external": 9000, "kota_stone": 2500, "pop": 8000,
}
PROJECTS = [
    ("AGG - Ritz Carlton", STRUCTURE),
    ("Green Valley Residency", STRUCTURE + ["aac_block"]),
    ("Metro Business Park", FINISHING),
    ("Sunrise Heights", STRUCTURE[:6] + FINISHING[:5]),
]
# Plan figures of AGG - Ritz Carlton, Q3 FY 2026-27, from the PQS sheet.
RITZ_Q3 = [
    {"shuttering": 6133, "steel": 14, "rcc": 85, "plaster_internal": 12000, "plaster_external": 7000,
     "brick_4_5": 750, "brick_9": 1529},
    {"shuttering": 11298, "steel": 34, "rcc": 164, "plaster_internal": 13000, "plaster_external": 7000,
     "brick_4_5": 2500, "brick_9": 4500},
    {"shuttering": 20152, "steel": 52, "rcc": 442, "plaster_internal": 10000, "plaster_external": 7000,
     "brick_4_5": 5000, "brick_9": 15000},
]
REMARKS = ["Labour shortage in 2nd week", "Shuttering material delayed", "Rain affected external work",
           "Drawings for tower B awaited", "Client approval pending for tiles", None, None, None]


def _last_quarters(n: int) -> list[tuple[int, int]]:
    fy, q = current_period()
    out = []
    for _ in range(n):
        out.append((fy, q))
        fy, q = (fy, q - 1) if q > 1 else (fy - 1, 4)
    return list(reversed(out))


def clear(db) -> int:
    projects = db.query(Project).filter(Project.name.startswith(PREFIX)).all()
    for p in projects:
        for plan in db.query(QpPlan).filter_by(project_id=p.id).all():
            months = db.query(QpPlanMonth).filter_by(plan_id=plan.id).all()
            for m in months:
                db.query(QpPlanValue).filter_by(plan_month_id=m.id).delete()
                db.delete(m)
            db.delete(plan)
        db.delete(p)
    db.commit()
    return len(projects)


def seed(db) -> None:
    this_month = date.today().strftime("%Y-%m")
    quarters = _last_quarters(4)
    for idx, (name, active) in enumerate(PROJECTS):
        rnd = random.Random(idx * 7919 + 17)
        project = Project(name=PREFIX + name, code=f"SMP-{idx + 1:02d}", status="active",
                          created_by="seed_quarterly_plan")
        db.add(project)
        db.flush()
        scale = rnd.uniform(0.6, 1.4)
        for qi, (fy, q) in enumerate(quarters):
            plan = QpPlan(project_id=project.id, fy_year=fy, quarter=q, created_by="seed_quarterly_plan")
            db.add(plan)
            db.flush()
            for mi, month in enumerate(quarter_months(fy, q)):
                done = month < this_month  # achieved only for finished months
                row = QpPlanMonth(plan_id=plan.id, month=month,
                                  plan_remarks=None,
                                  achieve_remarks=rnd.choice(REMARKS) if done else None)
                db.add(row)
                db.flush()
                if idx == 0 and qi == len(quarters) - 1:
                    planned = RITZ_Q3[mi]
                else:
                    planned = {k: round(BASE[k] * scale * rnd.uniform(0.5, 1.5), 0 if BASE[k] > 100 else 1)
                               for k in active if rnd.random() > 0.15}
                for key in ITEM_KEYS:
                    if key in DERIVED or key not in planned:
                        continue
                    achieved = None
                    if done:
                        factor = rnd.choice([rnd.uniform(0.4, 0.75), rnd.uniform(0.75, 1.0), rnd.uniform(0.9, 1.15)])
                        achieved = round(planned[key] * factor, 0 if planned[key] > 100 else 1)
                    db.add(QpPlanValue(plan_month_id=row.id, item_key=key,
                                       planned_qty=planned[key], achieved_qty=achieved))
    db.commit()


def main() -> None:
    init_db()
    db = SessionLocal()
    try:
        removed = clear(db)
        if "--clear" in sys.argv:
            print(f"Removed {removed} sample project(s) and their quarterly plans.")
            return
        seed(db)
        print(f"Loaded quarterly plans for {len(PROJECTS)} sample projects "
              f"({', '.join(f'Q{q} FY{fy}' for fy, q in _last_quarters(4))}).")
    finally:
        db.close()


if __name__ == "__main__":
    main()
