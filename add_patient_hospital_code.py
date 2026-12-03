"""
One-time helper: makes patient codes unique PER HOSPITAL (every hospital can
start at PAT001).

What it does to the `patients` table:
  1. adds a nullable `hospital_id` column (+ foreign key to hospitals.id)
  2. fills it from the patient's user record (users.hospital_id)
  3. removes the old "patient_code must be unique everywhere" rule
  4. adds the new rule: (hospital_id, patient_code) must be unique

Run ONCE, before starting the server with the new models.py:

    py add_patient_hospital_code.py

Safe to run again: steps that are already done are skipped. No patient rows
or codes are deleted or changed; only the empty hospital_id column is filled.
Take a database backup first, as with any schema change.

To undo (MySQL example):
    ALTER TABLE patients DROP INDEX uq_patients_hospital_code;
    ALTER TABLE patients ADD UNIQUE (patient_code);
    -- fails if two hospitals already share a code; rename one first.
"""

import io
import contextlib

from sqlalchemy import inspect, text

with contextlib.redirect_stdout(io.StringIO()):
    from app import app

from database import db

NEW_UNIQUE = "uq_patients_hospital_code"
NEW_FK = "fk_patients_hospital"

with app.app_context():
    dialect = db.engine.dialect.name
    insp = inspect(db.engine)

    # ---- 1. hospital_id column -------------------------------------
    columns = {c["name"] for c in insp.get_columns("patients")}

    if "hospital_id" in columns:
        print("hospital_id: already there")
    else:
        db.session.execute(text("ALTER TABLE patients ADD COLUMN hospital_id VARCHAR(36)"))
        db.session.execute(text(
            f"ALTER TABLE patients ADD CONSTRAINT {NEW_FK} "
            "FOREIGN KEY (hospital_id) REFERENCES hospitals(id)"
        ))
        db.session.commit()
        print("hospital_id: added")

    # ---- 2. fill it from users.hospital_id -------------------------
    result = db.session.execute(text(
        "UPDATE patients SET hospital_id = "
        "(SELECT u.hospital_id FROM users u WHERE u.id = patients.user_id) "
        "WHERE hospital_id IS NULL"
    ))
    db.session.commit()
    print(f"hospital_id: filled for {result.rowcount} patient(s)")

    # ---- 3. drop the old global unique rule on patient_code --------
    insp = inspect(db.engine)

    for uc in insp.get_unique_constraints("patients"):
        if uc["column_names"] == ["patient_code"] and uc.get("name"):
            if dialect in ("mysql", "mariadb"):
                db.session.execute(text(f"ALTER TABLE patients DROP INDEX `{uc['name']}`"))
            else:
                db.session.execute(text(f'ALTER TABLE patients DROP CONSTRAINT "{uc["name"]}"'))
            db.session.commit()
            print(f"old unique rule dropped: {uc['name']}")

    insp = inspect(db.engine)

    for ix in insp.get_indexes("patients"):
        # a unique index (not listed as a constraint) on patient_code alone
        if ix.get("unique") and ix["column_names"] == ["patient_code"]:
            if dialect in ("mysql", "mariadb"):
                db.session.execute(text(f"ALTER TABLE patients DROP INDEX `{ix['name']}`"))
            else:
                db.session.execute(text(f'DROP INDEX "{ix["name"]}"'))
            db.session.commit()
            print(f"old unique index dropped: {ix['name']}")

    # ---- 4. new unique rule (hospital_id, patient_code) ------------
    insp = inspect(db.engine)
    existing = {u["name"] for u in insp.get_unique_constraints("patients")}
    existing |= {i["name"] for i in insp.get_indexes("patients")}

    if NEW_UNIQUE in existing:
        print(f"{NEW_UNIQUE}: already there")
    else:
        db.session.execute(text(
            f"ALTER TABLE patients ADD CONSTRAINT {NEW_UNIQUE} "
            "UNIQUE (hospital_id, patient_code)"
        ))
        db.session.commit()
        print(f"{NEW_UNIQUE}: added")

print("Done.")