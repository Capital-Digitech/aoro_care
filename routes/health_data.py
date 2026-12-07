import math
from datetime import datetime, date, timedelta

from flask import (
    Blueprint,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session,
    abort,
)

from sqlalchemy import String, cast, func, or_
from sqlalchemy.orm import selectinload

from database import db
from models import Patient, HealthRing, HealthData, Doctor, User
from utils import get_hospital_scope


health_data_bp = Blueprint(
    "health_data",
    __name__,
    url_prefix="/health-data",
)


# ==========================================================
# Helpers
# ==========================================================

def _parse_datetime(value):
    if not value:
        return None

    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M")
    except (ValueError, TypeError):
        return None


def _to_float_or_none(value):
    return value if value not in (None, "") else None


def _require_admin_scope():
    """Allow only logged-in Admin and Super Admin users."""

    if "user" not in session:
        return None

    role = session["user"].get("role")

    if role not in ("admin", "super_admin"):
        abort(403)

    return get_hospital_scope()


def _validate_health_data_access(scope, patient_id, ring_id=None):
    """Validate patient and optional ring against the user's hospital scope."""

    patient = db.session.get(Patient, patient_id)

    if not patient or not scope.can_access_patient(patient):
        abort(403)

    if ring_id:
        ring = db.session.get(HealthRing, ring_id)

        if (
            not ring
            or ring.patient_id != patient.id
            or not scope.can_access_ring(ring)
        ):
            abort(403)

    return patient


def _get_scoped_patients(scope):
    """Return active patients visible to the current Admin/Super Admin."""

    query = Patient.query.filter_by(status="active")
    return scope.filter_patients(query).all()


def _get_scoped_rings(scope):
    """Return active rings visible to the current Admin/Super Admin."""

    query = HealthRing.query.filter_by(status="active")
    return scope.filter_rings(query).all()


# ==========================================================
# Health Data List
# ==========================================================

PER_PAGE = 25

_SEARCH_DATE_FORMATS = ("%d %b %Y", "%d %B %Y", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y")


def _day_range(day):
    start = datetime.combine(day, datetime.min.time())
    return start, start + timedelta(days=1)


def _scoped_query(scope, *entities):
    """HealthData rows (joined to their patient) the current user may see.

    Super Admin sees every record. Admin sees only patients of their
    hospital.
    """
    query = (
        db.session.query(*entities)
        .select_from(HealthData)
        .join(Patient, HealthData.patient_id == Patient.id)
    )

    if not scope.is_super_admin:
        if scope.unassigned:
            query = query.filter(db.false())
        else:
            query = query.filter(Patient.id.in_(scope.patient_ids))

    return query


def _page_links(page, pages, args):
    """Previous / numbers (with ... gaps) / next, each with its own URL."""

    def url(p):
        params = dict(args)
        if p > 1:
            params["page"] = p
        return url_for("health_data.health_data_list", **params)

    numbers = sorted(
        {1, pages}
        | {p for p in range(page - 2, page + 3) if 1 <= p <= pages}
    )

    links = [{
        "kind": "prev",
        "url": url(page - 1) if page > 1 else None,
    }]

    last = 0
    for p in numbers:
        if p - last > 1:
            links.append({"kind": "gap"})
        links.append({
            "kind": "page", "label": p, "url": url(p), "active": p == page,
        })
        last = p

    links.append({
        "kind": "next",
        "url": url(page + 1) if page < pages else None,
    })
    return links


@health_data_bp.route("/")
def health_data_list():

    scope = _require_admin_scope()

    if scope is None:
        return redirect(url_for("pages.login"))

    # ---- filters (all server-side so they work across every page) ----
    q = (request.args.get("q") or "").strip()
    patient_filter = (request.args.get("patient") or "").strip()
    ring_filter = (request.args.get("ring") or "").strip()
    stress_filter = (request.args.get("stress") or "").strip()
    date_filter = (request.args.get("date") or "").strip()

    query = (
        _scoped_query(scope, HealthData)
        .join(User, Patient.user_id == User.id)
        .outerjoin(HealthRing, HealthData.ring_id == HealthRing.id)
    )

    if q:
        like = f"%{q.lower()}%"
        conditions = [
            func.lower(User.first_name).like(like),
            func.lower(User.last_name).like(like),
            func.lower(User.first_name + " " + User.last_name).like(like),
            func.lower(Patient.patient_code).like(like),
            func.lower(HealthRing.ring_serial_number).like(like),
            cast(HealthData.heart_rate, String).like(f"%{q}%"),
            cast(HealthData.spo2, String).like(f"%{q}%"),
        ]
        for fmt in _SEARCH_DATE_FORMATS:
            try:
                day = datetime.strptime(q, fmt).date()
            except ValueError:
                continue
            start, end = _day_range(day)
            conditions.append(
                (HealthData.recorded_at >= start) & (HealthData.recorded_at < end)
            )
            break
        query = query.filter(or_(*conditions))

    if patient_filter:
        query = query.filter(HealthData.patient_id == patient_filter)

    if ring_filter:
        query = query.filter(HealthData.ring_id == ring_filter)

    if stress_filter:
        try:
            query = query.filter(HealthData.stress_level == int(stress_filter))
        except ValueError:
            query = query.filter(db.false())

    if date_filter:
        try:
            start, end = _day_range(
                datetime.strptime(date_filter, "%Y-%m-%d").date()
            )
            query = query.filter(
                HealthData.recorded_at >= start,
                HealthData.recorded_at < end,
            )
        except ValueError:
            date_filter = ""

    # ---- one page of rows ----
    total_found = query.order_by(None).count()
    pages = max(1, math.ceil(total_found / PER_PAGE))

    try:
        page = int(request.args.get("page", 1))
    except (TypeError, ValueError):
        page = 1
    page = min(max(page, 1), pages)

    health_data_records = (
        query
        .options(
            selectinload(HealthData.patient).selectinload(Patient.user),
            selectinload(HealthData.ring),
        )
        .order_by(HealthData.recorded_at.desc(), HealthData.id.desc())
        .offset((page - 1) * PER_PAGE)
        .limit(PER_PAGE)
        .all()
    )

    first_shown = (page - 1) * PER_PAGE + 1 if total_found else 0
    last_shown = first_shown + len(health_data_records) - 1 if total_found else 0

    keep = {
        k: v for k, v in (
            ("q", q), ("patient", patient_filter), ("ring", ring_filter),
            ("stress", stress_filter), ("date", date_filter),
        ) if v
    }

    # ---- stat cards: whole scope, not just the page / filter ----
    today_start, today_end = _day_range(date.today())
    total_records, avg_hr, avg_spo2, today_count = (
        _scoped_query(
            scope,
            func.count(HealthData.id),
            func.avg(HealthData.heart_rate),
            func.avg(HealthData.spo2),
            func.sum(db.case(
                (
                    (HealthData.recorded_at >= today_start)
                    & (HealthData.recorded_at < today_end),
                    1,
                ),
                else_=0,
            )),
        ).one()
    )

    stress_options = [
        row[0]
        for row in (
            _scoped_query(scope, HealthData.stress_level)
            .filter(HealthData.stress_level.isnot(None))
            .distinct()
            .order_by(HealthData.stress_level)
            .all()
        )
    ]

    patients = _get_scoped_patients(scope)
    rings = _get_scoped_rings(scope)

    return render_template(
        "health_data/health_data_list.html",
        health_data_records=health_data_records,
        patients=patients,
        rings=rings,
        stress_options=stress_options,
        total_records=total_records or 0,
        avg_hr=round(float(avg_hr), 1) if avg_hr is not None else 0,
        avg_spo2=round(float(avg_spo2), 1) if avg_spo2 is not None else 0,
        today_count=int(today_count or 0),
        total_found=total_found,
        first_shown=first_shown,
        last_shown=last_shown,
        pages=pages,
        page_links=_page_links(page, pages, keep),
        f_q=q,
        f_patient=patient_filter,
        f_ring=ring_filter,
        f_stress=stress_filter,
        f_date=date_filter,
    )


# ==========================================================
# Add Health Data
# ==========================================================

@health_data_bp.route("/add", methods=["GET", "POST"])
def health_data_add():

    scope = _require_admin_scope()

    if scope is None:
        return redirect(url_for("pages.login"))

    patients = _get_scoped_patients(scope)
    rings = _get_scoped_rings(scope)

    if request.method == "POST":

        patient_id = request.form.get("patient_id")
        ring_id = request.form.get("ring_id") or None

        # Never trust patient/ring IDs submitted by the browser.
        _validate_health_data_access(
            scope,
            patient_id,
            ring_id,
        )

        record = HealthData(
            patient_id=patient_id,
            ring_id=ring_id,
            heart_rate=_to_float_or_none(
                request.form.get("heart_rate")
            ),
            spo2=_to_float_or_none(
                request.form.get("spo2")
            ),
            body_temperature=_to_float_or_none(
                request.form.get("body_temperature")
            ),
            stress_level=_to_float_or_none(
                request.form.get("stress_level")
            ),
            sleep_hours=_to_float_or_none(
                request.form.get("sleep_hours")
            ),
            steps=_to_float_or_none(
                request.form.get("steps")
            ),
            calories=_to_float_or_none(
                request.form.get("calories")
            ),
            distance=_to_float_or_none(
                request.form.get("distance")
            ),
            heart_rate_variability=_to_float_or_none(
                request.form.get("heart_rate_variability")
            ),
            respiratory_rate=_to_float_or_none(
                request.form.get("respiratory_rate")
            ),
            blood_pressure_systolic=_to_float_or_none(
                request.form.get("blood_pressure_systolic")
            ),
            blood_pressure_diastolic=_to_float_or_none(
                request.form.get("blood_pressure_diastolic")
            ),
            recorded_at=(
                _parse_datetime(request.form.get("recorded_at"))
                or datetime.utcnow()
            ),
        )

        db.session.add(record)
        db.session.commit()

        flash("Health data added successfully.", "success")

        return redirect(url_for("health_data.health_data_list"))

    return render_template(
        "health_data/health_data_add.html",
        patients=patients,
        rings=rings,
    )


# ==========================================================
# Edit Health Data
# ==========================================================

@health_data_bp.route("/edit/<string:id>", methods=["GET", "POST"])
def health_data_edit(id):

    scope = _require_admin_scope()

    if scope is None:
        return redirect(url_for("pages.login"))

    record = HealthData.query.get_or_404(id)

    # Check access to the existing record before displaying or editing it.
    _validate_health_data_access(
        scope,
        record.patient_id,
        record.ring_id,
    )

    patients = _get_scoped_patients(scope)
    rings = _get_scoped_rings(scope)

    if request.method == "POST":

        patient_id = request.form.get("patient_id")
        ring_id = request.form.get("ring_id") or None

        # Validate the new patient and ring before updating the record.
        _validate_health_data_access(
            scope,
            patient_id,
            ring_id,
        )

        record.patient_id = patient_id
        record.ring_id = ring_id

        record.heart_rate = _to_float_or_none(
            request.form.get("heart_rate")
        )
        record.spo2 = _to_float_or_none(
            request.form.get("spo2")
        )
        record.body_temperature = _to_float_or_none(
            request.form.get("body_temperature")
        )
        record.stress_level = _to_float_or_none(
            request.form.get("stress_level")
        )
        record.sleep_hours = _to_float_or_none(
            request.form.get("sleep_hours")
        )
        record.steps = _to_float_or_none(
            request.form.get("steps")
        )
        record.calories = _to_float_or_none(
            request.form.get("calories")
        )
        record.distance = _to_float_or_none(
            request.form.get("distance")
        )
        record.heart_rate_variability = _to_float_or_none(
            request.form.get("heart_rate_variability")
        )
        record.respiratory_rate = _to_float_or_none(
            request.form.get("respiratory_rate")
        )
        record.blood_pressure_systolic = _to_float_or_none(
            request.form.get("blood_pressure_systolic")
        )
        record.blood_pressure_diastolic = _to_float_or_none(
            request.form.get("blood_pressure_diastolic")
        )

        record.recorded_at = (
            _parse_datetime(request.form.get("recorded_at"))
            or record.recorded_at
        )

        db.session.commit()

        flash("Health data updated successfully.", "success")

        return redirect(url_for("health_data.health_data_list"))

    return render_template(
        "health_data/health_data_edit.html",
        record=record,
        patients=patients,
        rings=rings,
    )


# ==========================================================
# Delete Health Data
# ==========================================================

@health_data_bp.route("/delete/<string:id>", methods=["POST"])
def health_data_delete(id):

    scope = _require_admin_scope()

    if scope is None:
        return redirect(url_for("pages.login"))

    record = HealthData.query.get_or_404(id)

    # Do not allow deletion of another hospital's health data.
    _validate_health_data_access(
        scope,
        record.patient_id,
        record.ring_id,
    )

    db.session.delete(record)
    db.session.commit()

    flash("Health data deleted successfully.", "success")

    return redirect(url_for("health_data.health_data_list"))


# ==========================================================
# Doctor Live Health Monitoring
# ==========================================================

@health_data_bp.route("/doctor")
def doctor_live_monitoring():

    # Login check
    if "user" not in session:
        return redirect(url_for("pages.login"))

    # Role check
    if session["user"]["role"] != "doctor":
        abort(403)

    # Current doctor
    doctor = Doctor.query.filter_by(
        user_id=session["user"]["id"]
    ).first_or_404()

    # Health data for this doctor's assigned patients only
    health_data_records = (
        HealthData.query
        .join(Patient)
        .filter(
            Patient.assigned_doctor_id == doctor.id
        )
        .order_by(
            HealthData.recorded_at.desc()
        )
        .all()
    )

    # Statistics
    total_patients = len({
        record.patient_id
        for record in health_data_records
    })

    healthy_count = sum(
        1
        for record in health_data_records
        if (
            record.heart_rate
            and 60 <= record.heart_rate <= 100
            and record.spo2
            and record.spo2 >= 95
        )
    )

    warning_count = sum(
        1
        for record in health_data_records
        if (
            (
                record.heart_rate
                and (
                    record.heart_rate < 60
                    or record.heart_rate > 100
                )
            )
            or (
                record.spo2
                and record.spo2 < 95
            )
        )
    )

    return render_template(
        "doctor/doctor_live_monitoring.html",
        doctor=doctor,
        health_data_records=health_data_records,
        total_patients=total_patients,
        healthy_count=healthy_count,
        warning_count=warning_count,
    )