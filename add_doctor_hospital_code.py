"""
One-time helper: makes doctor codes unique PER HOSPITAL (every hospital can
start at DOC001).

What it does to the `doctors` table:
  1. copies it to `doctors_backup_20261201` (only if that copy does not exist)
  2. removes the old "doctor_code must be unique everywhere" rule
  3. adds the new rule: (hospital_id, doctor_code) must be unique

No new column is needed (doctors already have hospital_id). No rows or codes
are changed or deleted.

Run ONCE, before starting the server with the new models.py:

    py add_doctor_hospital_code.py

Safe to run again: steps that are already done are skipped.

To undo (PostgreSQL):
    ALTER TABLE doctors DROP CONSTRAINT uq_doctors_hospital_code;
    ALTER TABLE doctors ADD UNIQUE (doctor_code);
    -- fails if two hospitals already share a code; rename one first.
"""

import io
import contextlib

from sqlalchemy import inspect, text

with contextlib.redirect_stdout(io.StringIO()):
    from app import app

from database import db

BACKUP = "doctors_backup_20261201"
NEW_UNIQUE = "uq_doctors_hospital_code"

with app.app_context():
    dialect = db.engine.dialect.name
    insp = inspect(db.engine)

    # ---- 1. backup copy ---------------------------------------------
    if BACKUP in insp.get_table_names():
        print(f"{BACKUP}: already exists, not touched")
    else:
        db.session.execute(text(f"CREATE TABLE {BACKUP} AS SELECT * FROM doctors"))
        db.session.commit()
        print(f"{BACKUP}: created")

    n_live = db.session.execute(text("SELECT COUNT(*) FROM doctors")).scalar()
    n_copy = db.session.execute(text(f"SELECT COUNT(*) FROM {BACKUP}")).scalar()
    print(f"doctors: {n_live} rows, {BACKUP}: {n_copy} rows")

    # ---- 2. drop the old global unique rule on doctor_code ----------
    insp = inspect(db.engine)

    for uc in insp.get_unique_constraints("doctors"):
        if uc["column_names"] == ["doctor_code"] and uc.get("name"):
            if dialect in ("mysql", "mariadb"):
                db.session.execute(text(f"ALTER TABLE doctors DROP INDEX `{uc['name']}`"))
            else:
                db.session.execute(text(f'ALTER TABLE doctors DROP CONSTRAINT "{uc["name"]}"'))
            db.session.commit()
            print(f"old unique rule dropped: {uc['name']}")

    insp = inspect(db.engine)

    for ix in insp.get_indexes("doctors"):
        if ix.get("unique") and ix["column_names"] == ["doctor_code"]:
            if dialect in ("mysql", "mariadb"):
                db.session.execute(text(f"ALTER TABLE doctors DROP INDEX `{ix['name']}`"))
            else:
                db.session.execute(text(f'DROP INDEX "{ix["name"]}"'))
            db.session.commit()
            print(f"old unique index dropped: {ix['name']}")

    # ---- 3. new unique rule (hospital_id, doctor_code) --------------
    insp = inspect(db.engine)
    existing = {u["name"] for u in insp.get_unique_constraints("doctors")}
    existing |= {i["name"] for i in insp.get_indexes("doctors")}

    if NEW_UNIQUE in existing:
        print(f"{NEW_UNIQUE}: already there")
    else:
        db.session.execute(text(
            f"ALTER TABLE doctors ADD CONSTRAINT {NEW_UNIQUE} "
            "UNIQUE (hospital_id, doctor_code)"
        ))
        db.session.commit()
        print(f"{NEW_UNIQUE}: added")

print("Done.")