from flask import (
    Blueprint,
    render_template,
    session,
    redirect,
    url_for,
    request,
    flash,
    jsonify
)
import re
import uuid
from datetime import datetime, date, timedelta
from sqlalchemy import func, text
from sqlalchemy import select as sa_select, union as sa_union, false as sa_false
from sqlalchemy import literal_column as sa_literal_column
from sqlalchemy import case as sa_case
from sqlalchemy.exc import IntegrityError
from werkzeug.security import generate_password_hash, check_password_hash
from database import db

from models import (
    User,
    Doctor,
    DoctorPatient,
    Patient,
    HealthData,
    Hospital,
    HealthRing,
    Appointment,
    Report,
    EmergencyAlert,
    Notification,
    Prescription,
    PrescriptionMedicine,
    AIInsight,
    RingSyncLog,
    FamilyMember,
    PatientFamily,
    Setting,
    LoginHistory,
    AuditLog,
    Subscription
)

pages_bp = Blueprint("pages", __name__)
from auth_guard import enforce_access_control

pages_bp.before_app_request(enforce_access_control)
from flask import current_app
from utils import (
    get_hospital_scope,
    generate_activation_token,
    load_activation_user,
    send_activation_email,
)
# ==========================================================
# COMMON PATIENT HELPER
# ==========================================================

def get_current_patient():

    # User must be logged in
    if "user" not in session:
        return None, None

    # Only patient can access patient pages
    if session["user"]["role"] != "patient":
        return None, None

    user = User.query.get(session["user"]["id"])

    if not user:
        return None, None

    patient = Patient.query.filter_by(
        user_id=user.id
    ).first()

    if not patient:
        return None, None

    return user, patient


# ==========================================================
# PATIENT PORTAL HELPERS
# IST (Asia/Kolkata) display, ring selection, identical-row hiding
# ==========================================================

# Timestamps are stored as naive UTC. India has no daylight saving,
# so a fixed +05:30 offset is exact and needs no extra package.
IST_OFFSET = timedelta(hours=5, minutes=30)


def _to_ist(value):
    """Naive-UTC datetime -> naive IST datetime (None stays None)."""
    if not value:
        return None

    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = (value - value.utcoffset()).replace(tzinfo=None)
        return value + IST_OFFSET

    return value


def _ist_today():
    return (datetime.utcnow() + IST_OFFSET).date()


def _ist_to_utc(value):
    """Naive IST datetime -> naive UTC datetime (for query boundaries)."""
    return value - IST_OFFSET


@pages_bp.app_template_filter("ist")
def ist_filter(value, fmt="%d %b %Y %I:%M %p", default="--"):
    """Jinja: {{ some_utc_datetime|ist('%d %b %Y') }}"""
    local = _to_ist(value)
    return local.strftime(fmt) if local else default


def _ist_day_expr(column):
    """SQL expression: the IST calendar date of a UTC timestamp column."""
    dialect = db.engine.dialect.name

    if dialect == "postgresql":
        return func.date(
            column + sa_literal_column("INTERVAL '330 minutes'")
        )

    if dialect in ("mysql", "mariadb"):
        return func.date(
            func.date_add(column, sa_literal_column("INTERVAL 330 MINUTE"))
        )

    # SQLite (tests only)
    return func.date(column, "+330 minutes")


def _temp_c(value):
    """Body temperature in degrees Celsius.

    The mobile API stores Celsius (30-45). A stored value above 45 was
    typed in as Fahrenheit (same rule as _trend_status_temp), so it is
    converted for display only. The stored value is never changed.
    """
    if value is None:
        return None

    value = float(value)

    if value > 45:
        value = (value - 32) * 5 / 9

    return round(value, 1)


def _patient_ring(patient):
    """The ring to show for a patient.

    patient.rings has no defined order. Prefer the ring that produced the
    newest reading, then the most recently synced ring.
    """
    rings = list(patient.rings or [])

    if not rings:
        return None

    if len(rings) == 1:
        return rings[0]

    latest = (
        HealthData.query
        .filter(
            HealthData.patient_id == patient.id,
            HealthData.ring_id.isnot(None),
            HealthData.recorded_at.isnot(None)
        )
        .order_by(HealthData.recorded_at.desc())
        .first()
    )

    if latest:
        for ring in rings:
            if ring.id == latest.ring_id:
                return ring

    return max(rings, key=lambda r: r.last_sync or datetime.min)


# Every measurement column of HealthData (used to tell identical rows).
_READING_FIELDS = (
    "heart_rate", "spo2", "body_temperature", "stress_level",
    "sleep_hours", "steps", "calories", "distance",
    "heart_rate_variability", "sleep_deep_hours", "sleep_light_hours",
    "sleep_rem_hours", "sleep_awake_hours", "respiratory_rate",
    "blood_pressure_systolic", "blood_pressure_diastolic",
)


def _visible_readings(rows, limit):
    """Newest-first rows with clearly identical duplicates hidden.

    Display only - nothing is deleted or merged. A row is hidden only when
    an earlier row in the list has the same patient, ring and exact
    recorded_at AND every measurement equal. Readings at different times,
    or with any different value, are always kept.

    Returns (kept_rows, hidden_count) for the first `limit` kept rows.
    """
    seen = set()
    kept = []
    hidden = 0

    for row in rows:
        signature = (row.patient_id, row.ring_id, row.recorded_at) + tuple(
            getattr(row, field) for field in _READING_FIELDS
        )

        if signature in seen:
            hidden += 1
            continue

        seen.add(signature)
        kept.append(row)

        if len(kept) >= limit:
            break

    return kept, hidden


@pages_bp.route("/")
def index():
    return redirect(url_for("pages.login"))


@pages_bp.route("/login")
def login():
    return render_template("auth/login.html")


@pages_bp.route("/create-account")
def create_account():
    return render_template("auth/create_account.html")


@pages_bp.route("/forgot-password")
def forgot_password():
    return render_template("auth/forgot_password.html")


@pages_bp.route("/dashboard")
def dashboard():
    user = session.get("user")
    if not user:
        return redirect(url_for("pages.login"))
    role = session.get("role") or (user.get("role") if isinstance(user, dict) else getattr(user, 'role', None))
    if role == "super_admin":
        return redirect(url_for("pages.super_admin_dashboard"))
    elif role == "admin":
        return redirect(url_for("pages.admin_dashboard"))
    elif role == "doctor":
        return redirect(url_for("pages.doctor_dashboard"))
    elif role == "patient":
        return redirect(url_for("pages.patient_dashboard"))
    elif role == "family":
        return redirect(url_for("pages.family_dashboard"))
    return render_template("dashboard_placeholder.html", user=user)


# ==========================================================
# PATIENT DASHBOARD (DAILY OVERVIEW)
# ==========================================================
# Daily goals shown on the patient dashboard (progress bars + doughnut).
DAILY_GOALS = {"steps": 8000, "calories": 1800, "sleep": 7}


def _live_trend(current, previous, decimals=0, higher_is="good"):
    """Arrow + difference between the latest and previous value.

    The arrow shows the direction; the colour shows what the change means
    for the patient. higher_is="good" for SpO2 / sleep / steps / calories,
    "bad" for heart rate / stress (a rise is the unwelcome direction).
    """
    if current is None or previous is None:
        return {"cls": "hr-stat-trend hr-trend-neutral", "icon": "", "text": "--"}

    diff = current - previous

    if round(diff, decimals) == 0:
        return {
            "cls": "hr-stat-trend hr-trend-neutral",
            "icon": "fa-minus",
            "text": f"{0:.{decimals}f}"
        }

    up = diff > 0
    better = (not up) if higher_is == "bad" else up

    return {
        "cls": "hr-stat-trend " + ("hr-trend-good" if better else "hr-trend-bad"),
        "icon": "fa-arrow-up" if up else "fa-arrow-down",
        "text": f"{diff:+.{decimals}f}"
    }


def _ago_info(value):
    """How old a naive-UTC timestamp is: text, ISO stamp (for the live
    clock in the browser) and whether it is a day or more old."""
    if not value:
        return {"text": "--", "ts": "", "stale": False}

    seconds = max(0, int((datetime.utcnow() - value).total_seconds()))
    minutes = seconds // 60
    hours = minutes // 60
    days = hours // 24

    if seconds < 60:
        text_ = "Just now"
    elif minutes < 60:
        text_ = f"{minutes} min ago"
    elif hours < 24:
        text_ = f"{hours} hr ago"
    else:
        text_ = "1 day ago" if days == 1 else f"{days} days ago"

    return {
        "text": text_,
        "ts": value.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "stale": days >= 1
    }


def _dashboard_live_key(patient, ring):
    """Cheap fingerprint of everything the live dashboard shows.

    One aggregate query on health_data (a new, back-filled or removed row
    changes count / max id / newest time) plus the ring row.
    """
    count, max_id, newest = (
        db.session.query(
            func.count(HealthData.id),
            func.max(HealthData.id),
            func.max(HealthData.recorded_at)
        )
        .filter(HealthData.patient_id == patient.id)
        .one()
    )

    # an alert being raised / resolved changes the health score
    parts = [count, max_id, newest,
             "A" if patient.id in _active_alert_patient_ids([patient.id]) else ""]

    if ring:
        parts += [
            ring.id, ring.last_sync, ring.battery_percentage,
            ring.connection_status, ring.status, ring.firmware_version
        ]

    return "|".join("" if p is None else str(p) for p in parts)


def _dashboard_live_payload(patient, ring):
    """Everything the dashboard cards / charts show, already formatted.

    Used by the page render AND by /patient-dashboard?live=<key>, so the
    two can never disagree. Only real stored readings are used; anything
    missing is "--".
    """
    readings = (
        HealthData.query
        .filter(
            HealthData.patient_id == patient.id,
            HealthData.recorded_at.isnot(None)
        )
        .order_by(HealthData.recorded_at.desc())
        .limit(200)
        .all()
    )

    vitals = _my_health_vitals(readings)

    def shown(key):
        value = vitals[key]["value"]
        return "--" if value is None else str(value)

    # ---------- last 7 IST days: steps / calories / stress ----------
    week_days = [_ist_today() - timedelta(days=i) for i in range(6, -1, -1)]
    week_rows = (
        db.session.query(
            HealthData.recorded_at,
            HealthData.steps,
            HealthData.calories,
            HealthData.stress_level
        )
        .filter(
            HealthData.patient_id == patient.id,
            HealthData.recorded_at >= _ist_to_utc(
                datetime.combine(week_days[0], datetime.min.time())
            )
        )
        .all()
    )
    by_day = {d: [] for d in week_days}
    for row in week_rows:
        local_day = _to_ist(row.recorded_at).date()
        if local_day in by_day:
            by_day[local_day].append(row)

    def day_max(rows, attr):
        vals = [getattr(r, attr) for r in rows if getattr(r, attr) is not None]
        return max(vals) if vals else None

    def day_avg(rows, attr):
        vals = [getattr(r, attr) for r in rows if getattr(r, attr) is not None]
        return round(sum(vals) / len(vals), 1) if vals else None

    week_steps = [day_max(by_day[d], "steps") for d in week_days]
    week_calories = [day_max(by_day[d], "calories") for d in week_days]
    week_stress = [day_avg(by_day[d], "stress_level") for d in week_days]

    # ---------- heart-rate / SpO2 charts: latest readings that HAVE the vital
    def chart_rows(attr):
        """Readings of the last 7 days (up to 12). When the ring has sent
        nothing for 7 days, fall back to the last 7 recorded readings and
        say so, so old data is never passed off as 'latest'."""
        have = [r for r in readings if getattr(r, attr)]
        cutoff = datetime.utcnow() - timedelta(days=7)
        recent = [r for r in have if r.recorded_at >= cutoff][:12]

        if recent:
            rows = recent
            n = len(rows)
            note = f"Last 7 days \u00b7 {n} reading{'s' if n != 1 else ''}"
        elif have:
            rows = have[:7]
            note = ("No readings in the last 7 days \u00b7 last recorded "
                    + _to_ist(rows[0].recorded_at).strftime("%d %b"))
        else:
            return [], [], "No readings yet"

        rows = list(reversed(rows))
        return (
            [_to_ist(r.recorded_at).strftime("%d %b %I:%M %p") for r in rows],
            [getattr(r, attr) for r in rows],
            note
        )

    hr_labels, hr_values, hr_range = chart_rows("heart_rate")
    spo2_labels, spo2_values, spo2_range = chart_rows("spo2")

    # ---------- chips ----------
    heart_rate = vitals["heart_rate"]["value"]
    if heart_rate is None:
        hr_chip = {"text": "", "cls": ""}
    elif 60 <= heart_rate <= 100:
        hr_chip = {"text": "Normal range", "cls": "hr-chip-green"}
    elif heart_rate > 110 or heart_rate < 50:
        # same limits the health score uses for an out-of-range heart rate
        hr_chip = {"text": "Outside normal range", "cls": "hr-chip-red"}
    else:
        hr_chip = {"text": "Outside normal range", "cls": "hr-chip-amber"}

    temp_raw = vitals["temperature"]["value"]
    temp_c = _temp_c(temp_raw)
    if temp_c is None:
        temp_chip = "--"
    else:
        status = _trend_status_temp(temp_c)[0]
        temp_chip = {"Normal range": "Normal", "Low": "Low"}.get(status, "High")

    # Today's total. When the ring has sent nothing today, show the most recent
    # day that has a real value and say which day it is (never a made-up number).
    def latest_day_total(attr, today_value):
        if today_value:
            return today_value, ""
        col = getattr(HealthData, attr)
        newest = (
            db.session.query(func.max(HealthData.recorded_at))
            .filter(
                HealthData.patient_id == patient.id,
                col.isnot(None),
                col > 0
            )
            .scalar()
        )
        if not newest:
            return 0, ""
        day = _to_ist(newest).date()
        start = _ist_to_utc(datetime.combine(day, datetime.min.time()))
        total = (
            db.session.query(func.max(col))
            .filter(
                HealthData.patient_id == patient.id,
                HealthData.recorded_at >= start,
                HealthData.recorded_at < start + timedelta(days=1)
            )
            .scalar()
        )
        return (total or 0), (day.strftime("%d %b") if total else "")

    steps_today, steps_day = latest_day_total("steps", week_steps[-1])
    calories_today, calories_day = latest_day_total("calories", week_calories[-1])

    fields = {
        "heart_rate": shown("heart_rate"),
        "spo2": shown("spo2"),
        "temperature": "--" if temp_c is None else f"{temp_c:.1f}",
        "sleep": shown("sleep"),
        "stress": shown("stress"),
        "blood_pressure": shown("blood_pressure"),
        "respiratory": shown("respiratory"),
        "steps": f"{steps_today:,}" if steps_today else "--",
        "calories": f"{calories_today:g}" if calories_today else "--",
        "steps_day": steps_day,
        "calories_day": calories_day,
        "temp_chip": temp_chip,
        "updated": ist_filter(readings[0].recorded_at) if readings else "--",
        "hr_range": hr_range,
        "spo2_range": spo2_range,
    }

    # ---------- health score: SAME function the doctor / family / admin use
    latest_row = readings[0] if readings else None
    alert_active = patient.id in _active_alert_patient_ids([patient.id])
    score = _my_health_score(latest_row, alert_active)
    fields.update({
        "score_value": "--" if score is None else str(score["value"]),
        "score_label": "No Data" if score is None else score["label"],
    })

    # ---------- daily goal progress (0-100)
    def goal_pct(value, goal):
        try:
            return max(0, min(100, round(float(value or 0) / goal * 100)))
        except (TypeError, ValueError):
            return 0

    bars = {
        "steps": goal_pct(steps_today, DAILY_GOALS["steps"]),
        "calories": goal_pct(calories_today, DAILY_GOALS["calories"]),
        "sleep": goal_pct(vitals["sleep"]["value"], DAILY_GOALS["sleep"]),
    }
    for goal_key, pct_value in bars.items():
        fields[goal_key + "_pct"] = f"{pct_value}%"

    battery = ring.battery_percentage if ring else None
    fields.update({
        "battery": "--" if battery is None else str(battery),
        "battery_text": "--" if battery is None else f"{battery}%",
        "battery_chip": (
            "--" if battery is None else ("Low" if battery < 20 else "Good")
        ),
        "ring_serial": ring.ring_serial_number if ring and ring.ring_serial_number else "--",
        "ring_status": (ring.status or "--").title() if ring else "--",
        "connection": (ring.connection_status or "--").title() if ring else "--",
        "firmware": (ring.firmware_version or "--") if ring else "--",
        "last_sync": ist_filter(ring.last_sync) if ring else "--",
    })

    prev = lambda key: vitals[key]["previous"]
    cur = lambda key: vitals[key]["value"]

    trends = {
        "heart_rate": _live_trend(cur("heart_rate"), prev("heart_rate"), 0, "bad"),
        "spo2": _live_trend(cur("spo2"), prev("spo2"), 1),
        "sleep": _live_trend(cur("sleep"), prev("sleep"), 1),
        "steps": _live_trend(cur("steps"), prev("steps"), 0),
        "calories": _live_trend(cur("calories"), prev("calories"), 0),
        "stress": _live_trend(cur("stress"), prev("stress"), 0, "bad"),
    }

    ago = {
        key: _ago_info(vitals[key]["recorded_at"])
        for key in ("heart_rate", "spo2", "temperature", "sleep",
                    "steps", "calories", "stress")
    }
    ago["score"] = _ago_info(latest_row.recorded_at if latest_row else None)
    ago["battery"] = _ago_info(ring.last_sync if ring else None)

    return {
        "key": _dashboard_live_key(patient, ring),
        "has_data": bool(readings),
        "fields": fields,
        "trends": trends,
        "hr_chip": hr_chip,
        "score": {
            "value": None if score is None else score["value"],
            "tone": "none" if score is None else score["tone"],
            "pct": 0 if score is None else score["value"],
        },
        "bars": bars,
        "ago": ago,
        "charts": {
            "hrLabels": hr_labels,
            "hr": hr_values,
            "spo2Labels": spo2_labels,
            "spo2": spo2_values,
            "weekLabels": [d.strftime("%a") for d in week_days],
            "steps": week_steps,
            "calories": week_calories,
            "stress": week_stress,
            "sleepHours": cur("sleep") or 0,
            "sleepGoal": DAILY_GOALS["sleep"],
        }
    }


@pages_bp.route("/patient-dashboard")
def patient_dashboard():

    # Live refresh: /patient-dashboard?live=<key the page last showed>
    # Answers with JSON only (no page render), so it stays cheap.
    live_key = request.args.get("live")

    # Get logged-in patient
    user, patient = get_current_patient()

    if not patient:
        if live_key is not None:
            return jsonify({
                "success": False,
                "message": "Please log in to continue."
            }), 401
        return redirect(url_for("pages.login"))

    # Health Ring
    health_ring = _patient_ring(patient)

    if live_key is not None:
        try:
            if live_key == _dashboard_live_key(patient, health_ring):
                return jsonify({"success": True, "changed": False})

            payload = _dashboard_live_payload(patient, health_ring)
            payload.update({"success": True, "changed": True})
            return jsonify(payload)

        except Exception:
            import logging
            logging.getLogger(__name__).exception("Patient dashboard live refresh failed")
            db.session.rollback()
            return jsonify({
                "success": False,
                "message": "Unable to refresh right now."
            }), 500

    # Assigned Doctor
    doctor = patient.doctor

    # Upcoming Appointment
    next_appointment = (
        Appointment.query
        .filter(
            Appointment.patient_id == patient.id,
            Appointment.status == "scheduled",
            Appointment.appointment_date >= _ist_today()
        )
        .order_by(
            Appointment.appointment_date.asc(),
            Appointment.appointment_time.asc()
        )
        .first()
    )

    # Appointments widget: requests awaiting confirmation, confirmed
    # (scheduled) visits and rejected requests, soonest first
    appointments = (
        Appointment.query
        .filter(
            Appointment.patient_id == patient.id,
            Appointment.appointment_date >= _ist_today(),
            Appointment.status.in_(["pending", "scheduled", "rejected"])
        )
        .order_by(
            Appointment.appointment_date.asc(),
            Appointment.appointment_time.asc()
        )
        .limit(5)
        .all()
    )

    # Latest Notifications
    notifications = (
        Notification.query
        .filter_by(user_id=user.id)
        .order_by(Notification.created_at.desc())
        .limit(3)
        .all()
    )

    # Latest Active Emergency Alert
    latest_alert = (
        EmergencyAlert.query
        .filter_by(patient_id=patient.id, status="active")
        .order_by(EmergencyAlert.created_at.desc())
        .first()
    )

    # Latest AI Health Insight
    latest_insight = (
        AIInsight.query
        .filter_by(patient_id=patient.id)
        .order_by(AIInsight.created_at.desc())
        .first()
    )

    # Emergency card: the patient's own hospital first, else the assigned
    # doctor's hospital. Ambulance number comes from config (India: 108).
    sos_hospital = (
        db.session.get(Hospital, patient.hospital_id)
        if patient.hospital_id else None
    )
    if sos_hospital is None and doctor and doctor.hospital:
        sos_hospital = doctor.hospital

    ambulance_number = (current_app.config.get("AMBULANCE_NUMBER") or "").strip()

    # ------------------------------------------------------------------
    # Real data for the dashboard cards / charts (no placeholder values)
    # ------------------------------------------------------------------
    live = _dashboard_live_payload(patient, health_ring)

    dash_reports = (
        Report.query
        .filter_by(patient_id=patient.id)
        .order_by(Report.generated_at.desc())
        .limit(5)
        .all()
    )

    dash_prescriptions = (
        Prescription.query
        .filter_by(patient_id=patient.id)
        .order_by(Prescription.prescribed_date.desc())
        .limit(5)
        .all()
    )

    unread_notifications = (
        Notification.query
        .filter_by(user_id=user.id, is_read=False)
        .count()
    )

    return render_template(
        "dashboard/patient_dashboard.html",
        user=user,
        patient=patient,
        live=live,
        health_ring=health_ring,
        doctor=doctor,
        next_appointment=next_appointment,
        appointments=appointments,
        notifications=notifications,
        latest_alert=latest_alert,
        latest_insight=latest_insight,
        sos_hospital=sos_hospital,
        ambulance_number=ambulance_number,
        goals=DAILY_GOALS,
        ring=health_ring,
        reports=dash_reports,
        prescriptions=dash_prescriptions,
        ai_insights=latest_insight,
        unread_notifications=unread_notifications,
        dashboard_chart_data=live["charts"],
        active_page="dashboard"
    )

# ==========================================================
# 1. MY HEALTH (Detailed Health Data & History)
# ==========================================================
@pages_bp.route("/my-health")
def my_health():
    """Personal health profile and medical summary.

    Detailed charts live in Health Trends, AI analysis in AI Health
    Insights, device controls in Health Ring - this page only summarises
    the patient's own latest data and links to those modules.
    """

    user, patient = get_current_patient()
    if not patient:
        return redirect(url_for("pages.login"))

    # Most recent readings, newest first. Each vital is looked up
    # independently below, so a newer reading that lacks a vital
    # does not blank out the last recorded value.
    readings = (
        HealthData.query
        .filter_by(patient_id=patient.id)
        .order_by(HealthData.recorded_at.desc())
        .limit(200)
        .all()
    )

    latest_health = readings[0] if readings else None

    recent_reports = (
        Report.query
        .filter_by(patient_id=patient.id)
        .order_by(Report.generated_at.desc())
        .limit(3)
        .all()
    )

    total_reports = Report.query.filter_by(patient_id=patient.id).count()

    recent_prescriptions = (
        Prescription.query
        .filter_by(patient_id=patient.id)
        .order_by(Prescription.prescribed_date.desc())
        .limit(3)
        .all()
    )

    total_prescriptions = (
        Prescription.query.filter_by(patient_id=patient.id).count()
    )

    return render_template(
        "patient_portal/my_health.html",
        user=user,
        patient=patient,
        latest_health=latest_health,
        doctor=patient.doctor,
        bmi=_my_health_bmi(patient),
        patient_age=_my_health_age(user),
        vitals=_my_health_vitals(readings),
        recent_reports=recent_reports,
        total_reports=total_reports,
        recent_prescriptions=recent_prescriptions,
        total_prescriptions=total_prescriptions,
        active_page="my_health"
    )


# ----------------------------------------------------------
# My Health helpers
# ----------------------------------------------------------
def _my_health_age(user):
    # _calc_age is defined with the My Profile helpers further down
    return _calc_age(getattr(user, "date_of_birth", None))


def _my_health_bmi(patient):
    """BMI (via the shared _calc_bmi) plus category and scale marker.

    Returns None when height or weight is missing.
    """
    try:
        if float(patient.height or 0) <= 0 or float(patient.weight or 0) <= 0:
            return None
    except (TypeError, ValueError):
        return None

    value = _calc_bmi(patient.height, patient.weight)

    if value is None:
        return None

    if value < 18.5:
        category, tone = "Underweight", "warn"
    elif value < 25:
        category, tone = "Normal", "good"
    elif value < 30:
        category, tone = "Overweight", "warn"
    else:
        category, tone = "Obese", "bad"

    # Marker position on a 15 - 40 scale, clamped to the bar
    marker = max(0.0, min(100.0, (value - 15) / (40 - 15) * 100))

    return {
        "value": round(value, 1),
        "category": category,
        "tone": tone,
        "marker": round(marker, 1)
    }


_ALERT_CLOSED_STATUSES = ("resolved", "closed", "cancelled")


def _active_alert_patient_ids(patient_ids):
    """Set of those patient ids that currently have an open emergency alert
    (status not resolved / closed / cancelled). One query for any number of
    patients."""
    ids = [i for i in patient_ids if i]

    if not ids:
        return set()

    rows = (
        db.session.query(EmergencyAlert.patient_id)
        .filter(
            EmergencyAlert.patient_id.in_(ids),
            db.or_(
                EmergencyAlert.status.is_(None),
                func.lower(EmergencyAlert.status).notin_(_ALERT_CLOSED_STATUSES)
            )
        )
        .distinct()
        .all()
    )

    return {row[0] for row in rows}


def _my_health_score(latest, has_active_alert=False):
    """Health score from the latest vitals. One rule for every portal
    (Patient, Doctor, Family, Admin) so the numbers always match.

    Start at 100 and subtract:
      heart rate  > 120 or < 40  -> 40   (critical)
      heart rate  > 110 or < 50  -> 20   (out of range)
      SpO2        < 90           -> 50   (critical)
      SpO2        < 95           -> 20   (low)
    While the patient has an open emergency alert the score is capped at
    49 ("Poor"), so a patient with an active alert can never read "Good".
    Returns None when the latest reading has neither a heart rate nor SpO2.
    The result also says whether a vital is in the critical range.
    """
    if not latest:
        return None

    heart_rate = latest.heart_rate or None
    spo2 = latest.spo2 or None

    if heart_rate is None and spo2 is None:
        return None

    score = 100
    critical = False

    if heart_rate is not None:
        if heart_rate > 120 or heart_rate < 40:
            score -= 40
            critical = True
        elif heart_rate > 110 or heart_rate < 50:
            score -= 20

    if spo2 is not None:
        if spo2 < 90:
            score -= 50
            critical = True
        elif spo2 < 95:
            score -= 20

    score = max(score, 0)

    if has_active_alert:
        score = min(score, 49)

    if score >= 85:
        label = "Excellent"
    elif score >= 70:
        label = "Good"
    elif score >= 50:
        label = "Fair"
    else:
        label = "Poor"

    if score >= 80:
        tone = "good"
    elif score >= 50:
        tone = "warn"
    else:
        tone = "bad"

    return {
        "value": score,
        "label": label,
        "tone": tone,
        "critical": critical,
        "alert": bool(has_active_alert),
    }


def _my_health_num(value):
    """Whole numbers without '.0', otherwise one decimal place."""
    value = float(value)

    if value.is_integer():
        return int(value)

    return round(value, 1)


def _my_health_vitals(readings):
    """Dict of vital key -> its most recent recorded value, unit, status
    and the time THAT value was recorded (a newer reading may not include
    every vital, so each vital is looked up independently).

    `readings` is newest-first. A vital that was never recorded has
    value None. 0 means "not measured" (as in Health Trends), except for
    stress where 0 is a valid level.
    """

    def first(getter):
        for row in readings:
            found = getter(row)
            if found is not None:
                return row, found
        return None, None

    def positive(attr):
        return lambda r: getattr(r, attr) or None

    def bp(r):
        if r.blood_pressure_systolic and r.blood_pressure_diastolic:
            return (r.blood_pressure_systolic, r.blood_pressure_diastolic)
        return None

    def resp_status(v):
        if 12 <= v <= 20:
            return ("Normal range", "good")
        return ("Outside range", "warn")

    def bp_status(v):
        systolic, diastolic = v
        if systolic >= 140 or diastolic >= 90:
            return ("High", "bad")
        if systolic >= 130 or diastolic >= 80:
            return ("Elevated", "warn")
        if systolic < 90 or diastolic < 60:
            return ("Low", "warn")
        return ("Normal range", "good")

    # key, label, icon, colour, getter, unit (None = decided per value), status
    definitions = (
        ("heart_rate", "Heart Rate", "fa-heart-pulse", "hr-bg-red",
         positive("heart_rate"), "bpm", _trend_status_hr),
        ("spo2", "Blood Oxygen (SpO₂)", "fa-lungs", "hr-bg-blue",
         positive("spo2"), "%", _trend_status_spo2),
        ("temperature", "Body Temperature", "fa-temperature-half", "hr-bg-orange",
         positive("body_temperature"), None, _trend_status_temp),
        ("blood_pressure", "Blood Pressure", "fa-droplet", "hr-bg-purple",
         bp, "mmHg", bp_status),
        ("respiratory", "Respiration Rate", "fa-wind", "hr-bg-teal",
         positive("respiratory_rate"), "brpm", resp_status),
        ("hrv", "Heart Rate Variability", "fa-wave-square", "hr-bg-red",
         positive("heart_rate_variability"), "ms", None),
        ("stress", "Stress Level", "fa-brain", "hr-bg-purple",
         lambda r: r.stress_level, "", None),
        ("sleep", "Sleep", "fa-moon", "hr-bg-purple",
         positive("sleep_hours"), "hrs", _trend_status_sleep),
        ("steps", "Steps", "fa-shoe-prints", "hr-bg-teal",
         positive("steps"), "", None),
        ("calories", "Calories Burned", "fa-fire", "hr-bg-orange",
         positive("calories"), "kcal", None),
    )

    vitals = {}

    for key, label, icon, color, getter, unit, status_fn in definitions:

        row, raw = first(getter)

        entry = {
            "key": key,
            "label": label,
            "icon": icon,
            "color": color,
            "value": None,
            "unit": unit or "",
            "status": None,
            "recorded_at": None,
            "previous": None
        }

        if row is not None:

            # The next older recorded value of the same vital (for the
            # up / down arrow on the patient dashboard)
            passed = False
            for older in readings:
                if older is row:
                    passed = True
                    continue
                if passed:
                    older_value = getter(older)
                    if older_value is not None:
                        entry["previous"] = older_value
                        break

            if key == "blood_pressure":
                entry["value"] = f"{raw[0]}/{raw[1]}"
            else:
                entry["value"] = _my_health_num(raw)

            if key == "temperature":
                # Readings above 45 are Fahrenheit, otherwise Celsius
                entry["unit"] = "°F" if raw > 45 else "°C"

            if status_fn:
                entry["status"] = status_fn(raw)

            entry["recorded_at"] = row.recorded_at

        vitals[key] = entry

    return vitals


@pages_bp.route("/my-health/download")
def download_health_record():
    """Printable health record. The browser's Print dialog ("Save as PDF")
    turns it into a PDF, so no PDF library is needed."""
    from flask import make_response

    user, patient = get_current_patient()
    if not patient:
        return redirect(url_for("pages.login"))

    latest = (
        HealthData.query
        .filter(
            HealthData.patient_id == patient.id,
            HealthData.recorded_at.isnot(None)
        )
        .order_by(HealthData.recorded_at.desc())
        .first()
    )

    history_rows = (
        HealthData.query
        .filter(
            HealthData.patient_id == patient.id,
            HealthData.recorded_at.isnot(None)
        )
        .order_by(HealthData.recorded_at.desc())
        .limit(250)
        .all()
    )
    # Identical duplicate rows are hidden for display only (nothing deleted)
    history, hidden_duplicates = _visible_readings(history_rows, 200)

    for h in history:
        h.display_temp = _temp_c(h.body_temperature)

    reports = (
        Report.query
        .filter_by(patient_id=patient.id)
        .order_by(Report.generated_at.desc())
        .all()
    )

    insight = (
        AIInsight.query
        .filter_by(patient_id=patient.id)
        .order_by(AIInsight.created_at.desc())
        .first()
    )

    code = re.sub(r"[^A-Za-z0-9_-]", "", patient.patient_code or "") or "patient"
    generated = datetime.utcnow()

    response = make_response(render_template(
        "patient_portal/health_record_print.html",
        user=user,
        patient=patient,
        doctor=patient.doctor,
        bmi=_my_health_bmi(patient),
        patient_age=_my_health_age(user),
        score=_my_health_score(
            latest, patient.id in _active_alert_patient_ids([patient.id])
        ),
        insight=insight,
        history=history,
        hidden_duplicates=hidden_duplicates,
        reports=reports,
        generated=generated,
        document_title=f"health_record_{code}_{_to_ist(generated).date().isoformat()}"
    ))

    # Personal health data: never cache
    response.headers["Cache-Control"] = "no-store"
    return response


# ==========================================================
# 2. HEALTH RING (Device Status, Sync Logs & Sync Action)
# ==========================================================
def _time_ago(dt):
    """Short relative time for a UTC datetime, e.g. '5 min ago'."""
    if not dt:
        return None

    seconds = int((datetime.utcnow() - dt).total_seconds())

    if seconds < 60:
        return "Just now"
    if seconds < 3600:
        return f"{seconds // 60} min ago"
    if seconds < 86400:
        return f"{seconds // 3600} hr ago"

    days = seconds // 86400
    return f"{days} day{'s' if days != 1 else ''} ago"


@pages_bp.route("/health-ring")
def health_ring():

    user, patient = get_current_patient()
    if not patient:
        return redirect(url_for("pages.login"))

    health_ring = _patient_ring(patient)

    sync_logs = []
    latest_reading = None
    ring_vitals = None
    sync_stats = {"total": 0, "records": 0}
    warranty_days_left = None

    if health_ring:

        sync_logs = (
            RingSyncLog.query
            .filter_by(ring_id=health_ring.id)
            .order_by(RingSyncLog.created_at.desc())
            .limit(10)
            .all()
        )

        total = (
            db.session.query(func.count(RingSyncLog.id))
            .filter(RingSyncLog.ring_id == health_ring.id)
            .scalar()
        )

        # real stored readings for this ring (not the log's own claim)
        records = (
            db.session.query(func.count(HealthData.id))
            .filter(HealthData.ring_id == health_ring.id)
            .scalar()
        )

        sync_stats = {
            "total": int(total or 0),
            "records": int(records or 0)
        }

        ring_readings = (
            HealthData.query
            .filter(
                HealthData.ring_id == health_ring.id,
                HealthData.recorded_at.isnot(None)
            )
            .order_by(HealthData.recorded_at.desc())
            .limit(200)
            .all()
        )

        latest_reading = ring_readings[0] if ring_readings else None
        ring_vitals = _my_health_vitals(ring_readings)

        if health_ring.warranty_expiry:
            warranty_days_left = (health_ring.warranty_expiry - date.today()).days

    # Patient's own sync preferences (managed from Settings)
    setting = Setting.query.filter_by(user_id=user.id).first()

    return render_template(
        "patient_portal/health_ring.html",
        user=user,
        patient=patient,
        health_ring=health_ring,
        sync_logs=sync_logs,
        sync_stats=sync_stats,
        latest_reading=latest_reading,
        ring_vitals=ring_vitals,
        ring_temp_c=_temp_c(ring_vitals["temperature"]["value"]) if ring_vitals else None,
        warranty_days_left=warranty_days_left,
        last_sync_ago=_time_ago(health_ring.last_sync) if health_ring else None,
        setting=setting,
        active_page="health_ring"
    )


@pages_bp.route("/health-ring/sync", methods=["POST"])
def health_ring_sync():
    """Refresh button: READ-ONLY.

    The web page cannot talk to the band (Bluetooth lives in the mobile
    app), so this never writes last_sync, connection status or sync-log
    rows. Only successful uploads from the mobile app
    (/api/mobile/readings/batch) update sync information.
    """

    user, patient = get_current_patient()
    if not patient:
        return jsonify({"success": False, "message": "Unauthorized"}), 401

    health_ring = _patient_ring(patient)
    if not health_ring:
        return jsonify({"success": False, "message": "No Health Ring paired to your account."}), 400

    newest = (
        db.session.query(func.max(HealthData.recorded_at))
        .filter(HealthData.ring_id == health_ring.id)
        .scalar()
    )

    if health_ring.last_sync:
        message = (
            "Showing your latest saved data. Your band last uploaded on "
            f"{ist_filter(health_ring.last_sync)} IST. "
            "Uploads happen from the Aoro Care mobile app."
        )
    else:
        message = (
            "Showing your latest saved data. No upload from your band has "
            "been received yet. Uploads happen from the Aoro Care mobile app."
        )

    return jsonify({
        "success": True,
        "message": message,
        "last_sync": ist_filter(health_ring.last_sync, default=None),
        "battery": health_ring.battery_percentage,
        "connection": health_ring.connection_status,
        "latest_reading": ist_filter(newest, default=None)
    })


# ==========================================================
# 3. APPOINTMENTS (List, Book & Cancel)
# ==========================================================
@pages_bp.route("/appointments")
def patient_appointments():

    user, patient = get_current_patient()
    if not patient:
        return redirect(url_for("pages.login"))

    appointments = (
        Appointment.query
        .filter_by(patient_id=patient.id)
        .order_by(
            Appointment.appointment_date.desc(),
            Appointment.appointment_time.desc()
        )
        .all()
    )

    # Split by status AND date: a "scheduled" appointment whose time
    # has already passed is no longer upcoming, it moves to history.
    _now_ist = datetime.utcnow() + IST_OFFSET

    def _is_past(a):
        if not a.appointment_date:
            return False
        t = a.appointment_time or datetime.min.time()
        return datetime.combine(a.appointment_date, t) < _now_ist

    pending_appointments = [a for a in appointments if a.status == "pending"]
    upcoming_appointments = sorted(
        [a for a in appointments if a.status == "scheduled" and not _is_past(a)],
        key=lambda a: (a.appointment_date, a.appointment_time or datetime.min.time())
    )
    history_appointments = [
        a for a in appointments
        if a.status in ("completed", "cancelled", "missed", "rejected")
        or (a.status == "scheduled" and _is_past(a))
    ]

    doctors = Doctor.query.filter_by(status="active").all()
    hospitals = Hospital.query.filter_by(status="active").all()

    # Pre-select the patient's assigned doctor (and that doctor's
    # hospital) in the Request Appointment form. Only preselect when
    # the record is actually present in the selectable lists.
    selected_doctor_id = None
    selected_hospital_id = None

    assigned_doctor = next(
        (d for d in doctors if d.id == patient.assigned_doctor_id),
        None
    )

    if assigned_doctor:
        selected_doctor_id = assigned_doctor.id

        if any(h.id == assigned_doctor.hospital_id for h in hospitals):
            selected_hospital_id = assigned_doctor.hospital_id

    return render_template(
        "patient_portal/appointments.html",
        pending_appointments=pending_appointments,
        upcoming_appointments=upcoming_appointments,
        history_appointments=history_appointments,
        user=user,
        patient=patient,
        appointments=appointments,
        doctors=doctors,
        hospitals=hospitals,
        selected_doctor_id=selected_doctor_id,
        selected_hospital_id=selected_hospital_id,
        active_page="appointments"
    )


@pages_bp.route("/appointments/book", methods=["POST"])
def patient_book_appointment():

    user, patient = get_current_patient()
    if not patient:
        flash("Please log in as a patient to book appointments.", "danger")
        return redirect(url_for("pages.login"))

    doctor_id = request.form.get("doctor_id")
    hospital_id = request.form.get("hospital_id")
    appt_date_str = request.form.get("appointment_date")
    appt_time_str = request.form.get("appointment_time")
    appt_type = request.form.get("appointment_type", "online")
    reason = request.form.get("reason", "").strip()

    if not (doctor_id and hospital_id and appt_date_str and appt_time_str):
        flash("Please complete all required appointment fields.", "warning")
        return redirect(url_for("pages.patient_appointments"))

    try:
        appt_date = datetime.strptime(appt_date_str, "%Y-%m-%d").date()
        appt_time = datetime.strptime(appt_time_str, "%H:%M").time()
    except ValueError:
        flash("Invalid date or time format.", "danger")
        return redirect(url_for("pages.patient_appointments"))

    # Block past dates / past times (server-side, IST)
    _now_ist = datetime.utcnow() + IST_OFFSET
    if appt_date < _now_ist.date():
        flash("You cannot book an appointment for a past date.", "warning")
        return redirect(url_for("pages.patient_appointments"))
    if appt_date == _now_ist.date() and appt_time <= _now_ist.time().replace(second=0, microsecond=0):
        flash("Please choose a future time for today's appointment.", "warning")
        return redirect(url_for("pages.patient_appointments"))

    doctor = Doctor.query.get(doctor_id)
    hospital = Hospital.query.get(hospital_id)

    if not doctor or not hospital:
        flash("Selected doctor or hospital was not found.", "danger")
        return redirect(url_for("pages.patient_appointments"))

    appointment = Appointment(
        patient_id=patient.id,
        doctor_id=doctor_id,
        hospital_id=hospital_id,
        appointment_date=appt_date,
        appointment_time=appt_time,
        appointment_type=appt_type,
        reason=reason,
        status="pending",
        meeting_link=None
    )
    db.session.add(appointment)

    # Online visit: unique Jitsi room per appointment (no account/API key needed)
    if appt_type == "online":
        db.session.flush()  # generates appointment.id
        appointment.meeting_link = f"https://meet.jit.si/HealthRing-{appointment.id}"

    # Notify the patient that the request is awaiting confirmation
    notif = Notification(
        user_id=user.id,
        title="Appointment Requested",
        message=(
            f"Your appointment request for {appt_date.strftime('%b %d, %Y')} "
            f"at {appt_time.strftime('%I:%M %p')} is pending confirmation."
        ),
        notification_type="appointment",
        is_read=False
    )
    db.session.add(notif)

    # Notify the requested doctor that there is a request to review
    if doctor.user_id:
        db.session.add(Notification(
            user_id=doctor.user_id,
            title="New Appointment Request",
            message=(
                f"{user.first_name} {user.last_name} requested an appointment on "
                f"{appt_date.strftime('%b %d, %Y')} at {appt_time.strftime('%I:%M %p')}. "
                "Please confirm or reject it."
            ),
            notification_type="appointment",
            is_read=False
        ))

    db.session.commit()

    flash("Your appointment request has been sent and is pending confirmation.", "success")
    return redirect(url_for("pages.patient_appointments"))


@pages_bp.route("/appointments/cancel/<string:id>", methods=["POST"])
def patient_cancel_appointment(id):

    user, patient = get_current_patient()
    if not patient:
        return jsonify({"success": False, "message": "Unauthorized"}), 401

    appointment = Appointment.query.filter_by(
        id=id,
        patient_id=patient.id
    ).first_or_404()

    appointment.status = "cancelled"
    db.session.commit()

    flash("Appointment has been cancelled.", "info")
    return redirect(url_for("pages.patient_appointments"))


# ==========================================================
# 4. MEDICAL REPORTS
# ==========================================================
@pages_bp.route("/medical-reports")
def medical_reports():

    user, patient = get_current_patient()
    if not patient:
        return redirect(url_for("pages.login"))

    reports = (
        Report.query
        .filter_by(patient_id=patient.id)
        .order_by(Report.generated_at.desc())
        .all()
    )

    return render_template(
        "patient_portal/medical_reports.html",
        user=user,
        patient=patient,
        reports=reports,
        active_page="medical_reports"
    )


# ==========================================================
# 5. PRESCRIPTIONS
# ==========================================================
@pages_bp.route("/prescriptions")
def prescriptions():

    user, patient = get_current_patient()
    if not patient:
        return redirect(url_for("pages.login"))

    prescriptions = (
        Prescription.query
        .filter_by(patient_id=patient.id)
        .order_by(Prescription.prescribed_date.desc())
        .all()
    )

    return render_template(
        "patient_portal/prescriptions.html",
        user=user,
        patient=patient,
        prescriptions=prescriptions,
        active_page="prescriptions"
    )


# ==========================================================
# 6. HEALTH TRENDS (Detailed Charts & History)
# ==========================================================
HEALTH_TREND_RANGES = (7, 30, 90)


def _trend_date(value):
    """Daily-group key as a date (Postgres/MySQL return date, others str)."""

    if isinstance(value, datetime):
        return value.date()

    if isinstance(value, date):
        return value

    return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()


def _trend_status_hr(avg):
    if avg < 60:
        return ("Below normal", "warn")
    if avg <= 100:
        return ("Normal range", "good")
    return ("Above normal", "bad")


def _trend_status_spo2(avg):
    if avg >= 95:
        return ("Normal range", "good")
    if avg >= 90:
        return ("Low", "warn")
    return ("Very low", "bad")


def _trend_status_temp(avg):
    celsius = (avg - 32) * 5 / 9 if avg > 45 else avg

    if celsius < 36.1:
        return ("Low", "warn")
    if celsius <= 37.2:
        return ("Normal range", "good")
    if celsius <= 38.0:
        return ("Elevated", "warn")
    return ("Fever", "bad")


def _trend_status_sleep(avg):
    if avg >= 7:
        return ("Healthy", "good")
    if avg >= 6:
        return ("Slightly low", "warn")
    return ("Low", "bad")


# key, SQL label, decimals, unit, stat label, icon, icon colour,
# direction that counts as "good" (None = neutral), status function
HEALTH_TREND_METRICS = (
    ("heart_rate", "hr", 0, "bpm", "Avg Heart Rate",
     "fa-heart-pulse", "hr-bg-red", None, _trend_status_hr),
    ("spo2", "spo2", 1, "%", "Avg SpO₂",
     "fa-droplet", "hr-bg-blue", "up", _trend_status_spo2),
    ("sleep", "sleep", 1, "h", "Avg Sleep",
     "fa-moon", "hr-bg-purple", "up", _trend_status_sleep),
    ("steps", "steps", 0, "", "Avg Daily Steps",
     "fa-shoe-prints", "hr-bg-teal", "up", None),
    ("stress", "stress", 0, "", "Avg Stress Level",
     "fa-brain", "hr-bg-orange", "down", None),
    ("temperature", "temp", 1, "°C", "Avg Body Temp",
     "fa-temperature-half", "hr-bg-red", None, _trend_status_temp),
    ("hrv", "hrv", 0, "ms", "Avg HRV",
     "fa-wave-square", "hr-bg-green", "up", None),
    ("respiratory", "resp", 1, "/min", "Avg Respiratory Rate",
     "fa-lungs", "hr-bg-blue", None, None),
)


@pages_bp.route("/health-trends")
def health_trends():

    user, patient = get_current_patient()
    if not patient:
        return redirect(url_for("pages.login"))

    try:
        range_days = int(request.args.get("range", 30))
    except (TypeError, ValueError):
        range_days = 30

    if range_days not in HEALTH_TREND_RANGES:
        range_days = 30

    # Days are IST calendar days (timestamps are stored in UTC)
    today = _ist_today()
    cur_start = today - timedelta(days=range_days - 1)
    prev_start = cur_start - timedelta(days=range_days)

    cur_days = [cur_start + timedelta(days=i) for i in range(range_days)]
    prev_days = [prev_start + timedelta(days=i) for i in range(range_days)]

    HD = HealthData
    day = _ist_day_expr(HD.recorded_at)

    # One row per day. Zero is treated as "not measured" for vitals so a
    # missing reading never drags an average down to 0.
    rows = (
        db.session.query(
            day.label("day"),
            func.count(HD.id).label("readings"),
            func.avg(func.nullif(HD.heart_rate, 0)).label("hr"),
            func.min(func.nullif(HD.heart_rate, 0)).label("hr_min"),
            func.max(HD.heart_rate).label("hr_max"),
            func.avg(func.nullif(HD.spo2, 0)).label("spo2"),
            func.min(func.nullif(HD.spo2, 0)).label("spo2_min"),
            # convert each row to Celsius BEFORE averaging so a day that mixes
            # a Celsius and a Fahrenheit entry is not averaged across units
            func.avg(sa_case(
                (HD.body_temperature > 45, (HD.body_temperature - 32) * 5.0 / 9.0),
                (HD.body_temperature > 0, HD.body_temperature),
                else_=None,
            )).label("temp"),
            func.avg(HD.stress_level).label("stress"),
            func.max(func.nullif(HD.sleep_hours, 0)).label("sleep"),
            func.max(func.nullif(HD.steps, 0)).label("steps"),
            func.avg(func.nullif(HD.heart_rate_variability, 0)).label("hrv"),
            func.avg(func.nullif(HD.respiratory_rate, 0)).label("resp"),
            func.avg(func.nullif(HD.blood_pressure_systolic, 0)).label("bp_sys"),
            func.avg(func.nullif(HD.blood_pressure_diastolic, 0)).label("bp_dia"),
        )
        .filter(
            HD.patient_id == patient.id,
            HD.recorded_at >= _ist_to_utc(
                datetime.combine(prev_start, datetime.min.time())
            )
        )
        .group_by(day)
        .order_by(day)
        .all()
    )

    by_day = {_trend_date(r.day): r for r in rows}

    def daily(attr, days, decimals=1):
        values = []

        for d in days:
            row = by_day.get(d)
            value = getattr(row, attr) if row is not None else None

            values.append(None if value is None else round(float(value), decimals))

        return values

    def present(values):
        return [v for v in values if v is not None]

    # ---------------- chart series (current period) ----------------
    series = {
        "heart_rate": daily("hr", cur_days, 0),
        "spo2": daily("spo2", cur_days, 1),
        "temperature": daily("temp", cur_days, 1),
        "stress": daily("stress", cur_days, 0),
        "sleep": daily("sleep", cur_days, 1),
        "steps": daily("steps", cur_days, 0),
        "hrv": daily("hrv", cur_days, 0),
        "respiratory": daily("resp", cur_days, 1),
        "bp_systolic": daily("bp_sys", cur_days, 0),
        "bp_diastolic": daily("bp_dia", cur_days, 0),
    }

    charts = {
        "labels": [d.strftime("%d %b") for d in cur_days],
        "series": series
    }

    charts_has = {key: bool(present(values)) for key, values in series.items()}

    # ---------------- stat cards ----------------
    hr_mins = present([
        by_day[d].hr_min for d in cur_days
        if d in by_day and by_day[d].hr_min is not None
    ])
    hr_maxs = present([
        by_day[d].hr_max for d in cur_days
        if d in by_day and by_day[d].hr_max is not None
    ])
    spo2_mins = present([
        by_day[d].spo2_min for d in cur_days
        if d in by_day and by_day[d].spo2_min is not None
    ])

    stats = []

    for key, attr, decimals, unit, label, icon, color, good, status_fn in HEALTH_TREND_METRICS:

        cur_vals = present(daily(attr, cur_days, 4))
        prev_vals = present(daily(attr, prev_days, 4))

        avg = sum(cur_vals) / len(cur_vals) if cur_vals else None
        prev_avg = sum(prev_vals) / len(prev_vals) if prev_vals else None

        change = None
        if avg is not None and prev_avg:
            change = round((avg - prev_avg) / prev_avg * 100, 1)

        unit_shown = unit
        if key == "temperature" and avg is not None and avg > 45:
            unit_shown = "°F"

        desc = ""
        if avg is not None:
            if key == "heart_rate" and hr_mins and hr_maxs:
                desc = f"Range {int(min(hr_mins))}–{int(max(hr_maxs))} bpm"
            elif key == "spo2" and spo2_mins:
                desc = f"Lowest {min(spo2_mins):.1f}%"
            elif key == "sleep":
                desc = "Average per night"
            elif key == "steps":
                desc = "Average per day"
            else:
                desc = f"{len(cur_vals)} day{'s' if len(cur_vals) != 1 else ''} with data"

        tone = "neutral"
        if change is not None and abs(change) >= 0.1 and good:
            improving = (change > 0) == (good == "up")
            tone = "up" if improving else "down"

        stats.append({
            "key": key,
            "label": label,
            "icon": icon,
            "color": color,
            "has_data": avg is not None,
            "value": f"{avg:,.{decimals}f}" if avg is not None else "—",
            "unit": unit_shown,
            "change": change,
            "tone": tone,
            "desc": desc,
            "status": status_fn(avg) if (status_fn and avg is not None) else None
        })

    # ---------------- readings table ----------------
    recent_rows = (
        HD.query
        .filter(
            HD.patient_id == patient.id,
            HD.recorded_at >= _ist_to_utc(
                datetime.combine(cur_start, datetime.min.time())
            )
        )
        .order_by(HD.recorded_at.desc())
        .limit(60)
        .all()
    )
    # Clearly identical duplicate rows are hidden (display only)
    readings, hidden_duplicates = _visible_readings(recent_rows, 15)

    for r in readings:
        r.display_temp = _temp_c(r.body_temperature)

    total_readings = sum(
        by_day[d].readings for d in cur_days if d in by_day
    )

    latest = (
        HD.query
        .filter(HD.patient_id == patient.id, HD.recorded_at.isnot(None))
        .order_by(HD.recorded_at.desc())
        .first()
    )

    return render_template(
        "patient_portal/health_trends.html",
        user=user,
        patient=patient,
        range_days=range_days,
        ranges=HEALTH_TREND_RANGES,
        stats=stats,
        charts=charts,
        charts_has=charts_has,
        readings=readings,
        total_readings=total_readings,
        latest_at=latest.recorded_at if latest else None,
        hidden_duplicates=hidden_duplicates,
        has_any_data=latest is not None,
        active_page="health_trends"
    )

# ==========================================================
# 7. EMERGENCY SOS (Alerts, Contacts & Trigger Action)
# ==========================================================

SOS_ALERT_TYPES = (
    "SOS Panic Button Triggered",
    "Medical Emergency",
    "Chest Pain",
    "Breathing Difficulty",
    "Fall or Injury",
    "Other Emergency"
)

SOS_SEVERITIES = ("low", "medium", "high", "critical")


def _sos_parse_coordinate(value, limit):

    try:
        number = float(value)
    except (TypeError, ValueError):
        return None

    return number if -limit <= number <= limit else None


def _sos_notify_circle(patient, title, message):
    """Notify, inside the app, the assigned doctor and every linked family
    member who has alerts enabled.

    Returns (doctor_notified, family_notified_count).
    """

    doctor_notified = False
    family_notified = 0
    already = set()

    doctor = patient.doctor

    if doctor and doctor.user_id:
        db.session.add(Notification(
            user_id=doctor.user_id,
            title=title[:150],
            message=message,
            notification_type="alert",
            is_read=False
        ))
        already.add(doctor.user_id)
        doctor_notified = True

    for link in patient.family_members:

        member = link.family_member

        # Respect the family member's own "Emergency alerts" switch
        # in Family Portal > Settings (on by default).
        wants_alerts = not (
            member
            and member.user
            and member.user.setting
            and member.user.setting.emergency_notifications is False
        )

        if (
            member
            and member.can_receive_alerts
            and wants_alerts
            and member.user_id
            and member.user_id not in already
        ):
            db.session.add(Notification(
                user_id=member.user_id,
                title=title[:150],
                message=message,
                notification_type="alert",
                is_read=False
            ))
            already.add(member.user_id)
            family_notified += 1

    return doctor_notified, family_notified


@pages_bp.route("/emergency-sos")
def emergency_sos():

    user, patient = get_current_patient()
    if not patient:
        return redirect(url_for("pages.login"))

    alerts = (
        EmergencyAlert.query
        .filter_by(patient_id=patient.id)
        .order_by(EmergencyAlert.created_at.desc())
        .limit(100)
        .all()
    )

    # Family members linked to THIS patient (patient_family table)
    family_members = [
        link.family_member
        for link in patient.family_members
        if link.family_member and link.family_member.user
    ]

    doctor = patient.doctor
    hospital = doctor.hospital if doctor else None

    return render_template(
        "patient_portal/emergency_sos.html",
        user=user,
        patient=patient,
        alerts=alerts,
        family_members=family_members,
        doctor=doctor,
        hospital=hospital,
        alert_types=SOS_ALERT_TYPES,
        severities=SOS_SEVERITIES,
        active_page="emergency_sos"
    )


@pages_bp.route("/emergency-sos/trigger", methods=["POST"])
def emergency_sos_trigger():

    user, patient = get_current_patient()
    if not patient:
        flash("Unauthorized access.", "danger")
        return redirect(url_for("pages.login"))

    alert_type = (request.form.get("alert_type") or "").strip()
    if alert_type not in SOS_ALERT_TYPES:
        alert_type = SOS_ALERT_TYPES[0]

    severity = (request.form.get("severity") or "critical").strip().lower()
    if severity not in SOS_SEVERITIES:
        severity = "critical"

    message = (request.form.get("message") or "").strip()[:1000]
    if not message:
        message = "Emergency assistance requested by patient."

    latitude = _sos_parse_coordinate(request.form.get("latitude"), 90)
    longitude = _sos_parse_coordinate(request.form.get("longitude"), 180)

    if latitude is None or longitude is None:
        latitude = longitude = None

    # A double click / repeated tap must not raise several alerts.
    recent = (
        EmergencyAlert.query
        .filter_by(patient_id=patient.id, status="active")
        .filter(EmergencyAlert.created_at >= datetime.utcnow() - timedelta(seconds=60))
        .first()
    )

    if recent:
        flash("Your SOS alert was already sent a moment ago. Help is being notified.", "warning")
        return redirect(url_for("pages.emergency_sos"))

    latest = HealthData.query.filter_by(patient_id=patient.id).order_by(HealthData.recorded_at.desc()).first()
    ring = patient.rings[0] if patient.rings else None

    alert = EmergencyAlert(
        patient_id=patient.id,
        ring_id=ring.id if ring else None,
        alert_type=alert_type,
        severity=severity,
        heart_rate=latest.heart_rate if latest else None,
        spo2=latest.spo2 if latest else None,
        message=message,
        latitude=latitude,
        longitude=longitude,
        status="active"
    )
    db.session.add(alert)

    patient_name = f"{user.first_name or ''} {user.last_name or ''}".strip() or "A patient"

    doctor_notified, family_notified = _sos_notify_circle(
        patient,
        f"Emergency SOS from {patient_name}",
        f"{alert_type} ({severity}). {message}"
    )

    db.session.add(Notification(
        user_id=user.id,
        title="Emergency SOS Dispatched",
        message="Your SOS alert has been recorded and shared with your care circle.",
        notification_type="alert",
        is_read=False
    ))

    db.session.commit()

    notified = []
    if doctor_notified:
        notified.append("your doctor")
    if family_notified:
        notified.append(
            "1 family member" if family_notified == 1
            else f"{family_notified} family members"
        )

    if notified:
        flash(
            "Your SOS alert has been sent. We notified " + " and ".join(notified) + ".",
            "danger"
        )
    else:
        flash(
            "Your SOS alert has been recorded. No doctor or family member is linked "
            "to your account yet, so please also call your local emergency number.",
            "danger"
        )

    return redirect(url_for("pages.emergency_sos"))


@pages_bp.route("/emergency-sos/<string:alert_id>/resolve", methods=["POST"])
def emergency_sos_resolve(alert_id):

    user, patient = get_current_patient()
    if not patient:
        flash("Unauthorized access.", "danger")
        return redirect(url_for("pages.login"))

    alert = EmergencyAlert.query.filter_by(
        id=alert_id,
        patient_id=patient.id
    ).first()

    if not alert:
        flash("Alert not found.", "warning")
        return redirect(url_for("pages.emergency_sos"))

    if alert.status != "active":
        flash("This alert is already closed.", "info")
        return redirect(url_for("pages.emergency_sos"))

    alert.status = "resolved"

    patient_name = f"{user.first_name or ''} {user.last_name or ''}".strip() or "The patient"

    _sos_notify_circle(
        patient,
        f"{patient_name} marked their SOS alert as safe",
        f"The {alert.alert_type or 'SOS'} alert was closed by the patient."
    )

    db.session.commit()

    flash("Glad you're safe. The alert has been marked as resolved.", "success")
    return redirect(url_for("pages.emergency_sos"))

# ==========================================================
# 8. AI HEALTH INSIGHTS
# ==========================================================
@pages_bp.route("/ai-health-insights")
def ai_health_insights():

    user, patient = get_current_patient()
    if not patient:
        return redirect(url_for("pages.login"))

    # All data is loaded by the page from ai_health_insights_data()
    return render_template(
        "patient_portal/ai_health_insights.html",
        user=user,
        patient=patient,
        active_page="ai_health_insights"
    )


# ==========================================================
# PATIENT PORTAL — AI HEALTH INSIGHTS  (JSON DATA)
#
# Same rule-based analysis the Doctor Portal uses
# (_ai_analyze_health_data), run ONLY on the logged-in patient's
# own HealthData rows. The patient id is never read from the
# request, so one patient can never load another patient's data.
# No new tables / columns: HealthData + AIInsight (read only).
# ==========================================================
@pages_bp.route("/ai-health-insights/data")
def ai_health_insights_data():

    user, patient = get_current_patient()

    if not patient:
        return jsonify({
            "success": False,
            "message": "Please log in to continue."
        }), 401

    key, label, start, end_exclusive, display_end, error = _ai_resolve_period(request.args)

    if error:
        return jsonify({"success": False, "message": error}), 400

    try:
        columns = [HealthData.recorded_at] + [
            getattr(HealthData, c) for c in AI_INSIGHT_COLUMNS
        ]

        period_query = (
            db.session.query(*columns)
            .filter(
                HealthData.patient_id == patient.id,
                HealthData.recorded_at >= start
            )
        )
        if end_exclusive is not None:
            period_query = period_query.filter(HealthData.recorded_at < end_exclusive)

        rows = period_query.order_by(HealthData.recorded_at.asc()).all()

        latest_rows = (
            db.session.query(*columns)
            .filter(
                HealthData.patient_id == patient.id,
                HealthData.recorded_at.isnot(None)
            )
            .order_by(HealthData.recorded_at.desc())
            .limit(AI_INSIGHT_LATEST_LOOKBACK)
            .all()
        )

        insight_rows = (
            AIInsight.query
            .filter_by(patient_id=patient.id)
            .order_by(AIInsight.created_at.desc())
            .limit(AI_INSIGHT_HISTORY_LIMIT + 1)
            .all()
        )

        # ---------------- latest readings ----------------
        latest = {}
        for attr in AI_INSIGHT_COLUMNS:
            if attr in ("blood_pressure_systolic", "blood_pressure_diastolic"):
                continue
            latest[attr] = None
            for r in latest_rows:
                value = getattr(r, attr)
                if value is not None:
                    latest[attr] = {
                        "value": value,
                        "recorded_at": _ai_fmt_dt(r.recorded_at)
                    }
                    break

        latest["blood_pressure"] = None
        for r in latest_rows:
            if (
                r.blood_pressure_systolic is not None
                and r.blood_pressure_diastolic is not None
            ):
                latest["blood_pressure"] = {
                    "systolic": r.blood_pressure_systolic,
                    "diastolic": r.blood_pressure_diastolic,
                    "recorded_at": _ai_fmt_dt(r.recorded_at)
                }
                break

        # ---------------- trend series ----------------
        span_days = (
            (rows[-1].recorded_at - rows[0].recorded_at).days if rows else 0
        )

        trends = {
            "heart_rate": _ai_build_series(rows, ["heart_rate"], ["Heart Rate"], span_days),
            "spo2": _ai_build_series(rows, ["spo2"], ["SpO₂"], span_days),
            "blood_pressure": _ai_build_series(
                rows,
                ["blood_pressure_systolic", "blood_pressure_diastolic"],
                ["Systolic", "Diastolic"],
                span_days
            ),
            "sleep_hours": _ai_build_series(rows, ["sleep_hours"], ["Sleep"], span_days),
            "stress_level": _ai_build_series(rows, ["stress_level"], ["Stress"], span_days),
        }

        # ---------------- period text + analysis ----------------
        period_text = f"{_ai_fmt_dt(start)} – {_ai_fmt_dt(display_end)}"
        if key == "custom":
            period_text = (
                f"{start.strftime('%d %b %Y')} – {display_end.strftime('%d %b %Y')}"
            )

        analysis = _ai_analyze_health_data(rows, period_text) if rows else None

        # The shared analysis is worded for clinicians; make it patient-friendly.
        if analysis:
            for item in analysis.get("attention", []):
                item["reason"] = "Worth discussing with your doctor"
            analysis["follow_up"] = [
                (
                    "Consider discussing these readings with your doctor."
                    if f == "Consider follow-up assessment at your clinical discretion."
                    else f
                )
                for f in analysis.get("follow_up", [])
            ]

        # ---------------- stored insight records ----------------
        insights = [
            {
                "created_at": _ai_fmt_dt(i.created_at),
                "insight_type": i.insight_type,
                "risk_level": i.risk_level,
                "title": i.title,
                "description": i.description,
                "recommendation": i.recommendation,
                "confidence_score": (
                    float(i.confidence_score) if i.confidence_score is not None else None
                ),
            }
            for i in insight_rows[:AI_INSIGHT_HISTORY_LIMIT]
        ]

        # ---------------- my summary ----------------
        name = f"{user.first_name or ''} {user.last_name or ''}".strip() or None

        return jsonify({
            "success": True,
            "patient": {
                "id": patient.id,
                "name": name,
                "code": patient.patient_code,
                "age": _ai_age(user.date_of_birth),
                "gender": user.gender or None,
                "blood_group": patient.blood_group or None,
            },
            "period": {
                "key": key,
                "label": label,
                "text": period_text,
            },
            "has_any_data": len(latest_rows) > 0,
            "record_count": len(rows),
            "latest_recorded_at": (
                _ai_fmt_dt(latest_rows[0].recorded_at) if latest_rows else None
            ),
            "latest": latest,
            "trends": trends,
            "analysis": analysis,
            "insights": insights,
            "insights_has_more": len(insight_rows) > AI_INSIGHT_HISTORY_LIMIT,
        })

    except Exception:
        import logging
        logging.getLogger(__name__).exception("Patient AI Health Insights failed")
        db.session.rollback()
        return jsonify({
            "success": False,
            "message": "Unable to load health insights. Please try again."
        }), 500


# ==========================================================
# 9. NOTIFICATIONS (List & Mark As Read)
# ==========================================================
@pages_bp.route("/notifications")
def notifications():

    user, patient = get_current_patient()
    if not patient:
        return redirect(url_for("pages.login"))

    notifications = (
        Notification.query
        .filter_by(user_id=user.id)
        .order_by(Notification.created_at.desc())
        .all()
    )

    today = date.today()

    unread_count = sum(1 for n in notifications if not n.is_read)
    alert_count = sum(1 for n in notifications if n.notification_type == "alert")
    today_count = sum(
        1 for n in notifications
        if n.created_at and n.created_at.date() == today
    )

    return render_template(
        "patient_portal/notifications.html",
        user=user,
        patient=patient,
        notifications=notifications,
        total_count=len(notifications),
        unread_count=unread_count,
        alert_count=alert_count,
        today_count=today_count,
        active_page="notifications"
    )


@pages_bp.route("/notifications/<string:notification_id>/read", methods=["POST"])
def patient_notification_mark_read(notification_id):

    user, patient = get_current_patient()
    if not patient:
        return jsonify({"success": False, "message": "Please log in to continue."}), 401

    # Only the logged-in patient's own notification can be changed.
    notification = Notification.query.filter_by(
        id=notification_id,
        user_id=user.id
    ).first()

    if not notification:
        return jsonify({"success": False, "message": "Notification not found."}), 404

    notification.is_read = True
    db.session.commit()

    unread = Notification.query.filter_by(user_id=user.id, is_read=False).count()

    return jsonify({
        "success": True,
        "message": "Notification marked as read.",
        "unread_count": unread
    })


@pages_bp.route("/notifications/mark-all-read", methods=["POST"])
def patient_notifications_mark_all_read():

    user, patient = get_current_patient()
    if not patient:
        return jsonify({"success": False, "message": "Unauthorized"}), 401

    Notification.query.filter_by(user_id=user.id, is_read=False).update({Notification.is_read: True})
    db.session.commit()

    return jsonify({"success": True, "message": "All notifications marked as read."})


# ==========================================================
# 10. SETTINGS & PROFILE
# ==========================================================
# ==========================================================
# PATIENT MY PROFILE (topbar -> My Profile)
# ==========================================================
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PATIENT_GENDERS = ["Male", "Female", "Other"]


def _calc_age(dob):
    if not dob:
        return None

    today = date.today()
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def _calc_bmi(height_cm, weight_kg):
    if not height_cm or not weight_kg:
        return None

    meters = height_cm / 100.0
    return round(weight_kg / (meters * meters), 1)


@pages_bp.route("/my-profile")
def patient_my_profile():

    user, patient = get_current_patient()
    if not patient:
        return redirect(url_for("pages.login"))

    return render_template(
        "patient_portal/my_profile.html",
        user=user,
        patient=patient,
        doctor=patient.doctor,
        age=_calc_age(user.date_of_birth),
        bmi=_calc_bmi(patient.height, patient.weight),
        active_page="my_profile"
    )


@pages_bp.route("/my-profile/edit", methods=["GET", "POST"])
def patient_edit_my_profile():

    user, patient = get_current_patient()
    if not patient:
        return redirect(url_for("pages.login"))

    def render_form(form=None):
        return render_template(
            "patient_portal/edit_my_profile.html",
            user=user,
            patient=patient,
            form=form or {},
            genders=PATIENT_GENDERS,
            blood_groups=PATIENT_BLOOD_GROUPS,
            today=date.today().isoformat(),
            active_page="my_profile"
        )

    if request.method == "GET":
        return render_form()

    # ---------------- read form ----------------
    f = request.form
    first_name = (f.get("first_name") or "").strip()
    last_name = (f.get("last_name") or "").strip()
    email = (f.get("email") or "").strip().lower()
    mobile = (f.get("mobile") or "").strip()
    gender = (f.get("gender") or "").strip().title()
    dob_raw = (f.get("date_of_birth") or "").strip()
    address = (f.get("address") or "").strip()

    blood_group = (f.get("blood_group") or "").strip()
    height_raw = (f.get("height") or "").strip()
    weight_raw = (f.get("weight") or "").strip()
    allergies = (f.get("allergies") or "").strip()
    medical_history = (f.get("medical_history") or "").strip()

    ec_name = (f.get("emergency_contact_name") or "").strip()
    ec_phone = (f.get("emergency_contact_phone") or "").strip()

    def fail(message):
        flash(message, "danger")
        return render_form(f)

    # ---------------- validate ----------------
    if not first_name or not last_name:
        return fail("First name and last name are required.")

    if len(first_name) > 100 or len(last_name) > 100:
        return fail("Names must be 100 characters or fewer.")

    if not email or len(email) > 255 or not _EMAIL_RE.match(email):
        return fail("Please enter a valid email address.")

    taken = (
        User.query
        .filter(func.lower(User.email) == email, User.id != user.id)
        .first()
    )
    if taken:
        return fail("An account with this email already exists.")

    if mobile and not _PHONE_RE.match(mobile):
        return fail("Please enter a valid mobile number.")

    if gender and gender not in PATIENT_GENDERS:
        return fail("Please choose a valid gender.")

    dob = None
    if dob_raw:
        try:
            dob = datetime.strptime(dob_raw, "%Y-%m-%d").date()
        except ValueError:
            return fail("Please enter a valid date of birth.")

        if dob > date.today() or _calc_age(dob) > 120:
            return fail("Please enter a realistic date of birth.")

    if len(address) > 255:
        return fail("Address must be 255 characters or fewer.")

    if blood_group and blood_group not in PATIENT_BLOOD_GROUPS:
        return fail("Please choose a valid blood group.")

    height = None
    weight = None
    try:
        if height_raw:
            height = float(height_raw)
            if not 30 <= height <= 300:
                raise ValueError
        if weight_raw:
            weight = float(weight_raw)
            if not 1 <= weight <= 500:
                raise ValueError
    except ValueError:
        return fail("Please enter a realistic height (cm) and weight (kg).")

    if len(allergies) > 5000 or len(medical_history) > 5000:
        return fail("Allergies and medical history must be 5000 characters or fewer.")

    if ec_phone and not _PHONE_RE.match(ec_phone):
        return fail("Please enter a valid emergency contact phone number.")

    if len(ec_name) > 100:
        return fail("Emergency contact name must be 100 characters or fewer.")

    # ---------------- save ----------------
    user.first_name = first_name
    user.last_name = last_name
    user.email = email
    user.mobile = mobile or None
    user.gender = gender or None
    user.date_of_birth = dob
    user.address = address or None

    patient.blood_group = blood_group or None
    patient.height = height
    patient.weight = weight
    patient.allergies = allergies or None
    patient.medical_history = medical_history or None
    patient.emergency_contact_name = ec_name or None
    patient.emergency_contact_phone = ec_phone or None

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return fail("Could not save your profile. That email may already be in use.")

    # Keep the portal header in sync
    session["user"]["first_name"] = user.first_name
    session["user"]["last_name"] = user.last_name
    session["user"]["email"] = user.email
    session.modified = True

    flash("Profile updated successfully!", "success")
    return redirect(url_for("pages.patient_my_profile"))


# ----------------------------------------------------------
# Patient settings helpers / option lists
# ----------------------------------------------------------
PATIENT_LANGUAGES = ["English", "Tamil", "Hindi", "Malayalam", "Telugu", "Kannada"]

PATIENT_TIMEZONES = [
    ("Asia/Kolkata", "India Standard Time (Asia/Kolkata)"),
    ("Asia/Dubai", "Gulf Standard Time (Asia/Dubai)"),
    ("Asia/Singapore", "Singapore Time (Asia/Singapore)"),
    ("Europe/London", "UK Time (Europe/London)"),
    ("America/New_York", "US Eastern (America/New_York)"),
    ("America/Los_Angeles", "US Pacific (America/Los_Angeles)"),
    ("Australia/Sydney", "Australia Eastern (Australia/Sydney)"),
    ("UTC", "Coordinated Universal Time (UTC)"),
]

PATIENT_BLOOD_GROUPS = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]
PATIENT_SYNC_INTERVALS = [5, 15, 30, 60]

PATIENT_NOTIFICATION_FIELDS = (
    "email_notifications",
    "sms_notifications",
    "emergency_notifications",
    "appointment_notifications",
    "report_notifications",
    "ai_notifications",
    "battery_notifications",
)

_PHONE_RE = re.compile(r"^[0-9+\-\s()]{7,20}$")


def _get_or_create_patient_setting(user_id):
    """Return this user's Setting row, creating it with defaults if missing.

    Setting.id has no column default, so an id must be supplied.
    """
    setting = Setting.query.filter_by(user_id=user_id).first()

    if not setting:
        setting = Setting(id=str(uuid.uuid4()), user_id=user_id)
        db.session.add(setting)
        db.session.commit()

    return setting


def _patient_validate_new_password(password):
    """Same strength rules as account registration."""
    if len(password) < 8:
        return "New password must be at least 8 characters long."
    if not re.search(r"[A-Z]", password):
        return "New password must include an uppercase letter."
    if not re.search(r"[a-z]", password):
        return "New password must include a lowercase letter."
    if not re.search(r"\d", password):
        return "New password must include a number."
    return None


def _settings_back(anchor):
    return redirect(url_for("pages.settings", _anchor=anchor))


@pages_bp.route("/settings")
def settings():

    user, patient = get_current_patient()
    if not patient:
        return redirect(url_for("pages.login"))

    setting = _get_or_create_patient_setting(user.id)

    recent_logins = (
        LoginHistory.query
        .filter_by(user_id=user.id)
        .order_by(LoginHistory.login_time.desc())
        .limit(5)
        .all()
    )

    return render_template(
        "patient_portal/settings.html",
        user=user,
        patient=patient,
        setting=setting,
        languages=PATIENT_LANGUAGES,
        timezones=PATIENT_TIMEZONES,
        blood_groups=PATIENT_BLOOD_GROUPS,
        sync_intervals=PATIENT_SYNC_INTERVALS,
        recent_logins=recent_logins,
        active_page="settings"
    )


# ----------------------------------------------------------
# Profile (users + patients tables)
# ----------------------------------------------------------
@pages_bp.route("/settings/profile", methods=["POST"])
def patient_update_profile():

    user, patient = get_current_patient()
    if not patient:
        flash("Unauthorized", "danger")
        return redirect(url_for("pages.login"))

    first_name = request.form.get("first_name", "").strip()
    last_name = request.form.get("last_name", "").strip()
    mobile = request.form.get("mobile", "").strip()
    address = request.form.get("address", "").strip()
    blood_group = request.form.get("blood_group", "").strip()
    height_val = request.form.get("height", "").strip()
    weight_val = request.form.get("weight", "").strip()
    ec_name = request.form.get("emergency_contact_name", "").strip()
    ec_phone = request.form.get("emergency_contact_phone", "").strip()
    allergies = request.form.get("allergies", "").strip()
    medical_history = request.form.get("medical_history", "").strip()

    if not first_name or not last_name:
        flash("First name and last name are required.", "danger")
        return _settings_back("profile")

    if len(first_name) > 100 or len(last_name) > 100:
        flash("Names must be 100 characters or fewer.", "danger")
        return _settings_back("profile")

    if mobile and not _PHONE_RE.match(mobile):
        flash("Please enter a valid mobile number.", "danger")
        return _settings_back("profile")

    if ec_phone and not _PHONE_RE.match(ec_phone):
        flash("Please enter a valid emergency contact phone number.", "danger")
        return _settings_back("profile")

    if len(address) > 255 or len(ec_name) > 100:
        flash("Address or emergency contact name is too long.", "danger")
        return _settings_back("profile")

    if blood_group and blood_group not in PATIENT_BLOOD_GROUPS:
        flash("Please choose a valid blood group.", "danger")
        return _settings_back("profile")

    height = None
    weight = None

    try:
        if height_val:
            height = float(height_val)
            if not 30 <= height <= 300:
                raise ValueError
        if weight_val:
            weight = float(weight_val)
            if not 1 <= weight <= 500:
                raise ValueError
    except ValueError:
        flash("Please enter a realistic height (cm) and weight (kg).", "danger")
        return _settings_back("profile")

    user.first_name = first_name
    user.last_name = last_name
    user.mobile = mobile or None
    user.address = address or None

    patient.blood_group = blood_group or None
    patient.height = height
    patient.weight = weight
    patient.emergency_contact_name = ec_name or None
    patient.emergency_contact_phone = ec_phone or None
    patient.allergies = allergies or None
    patient.medical_history = medical_history or None

    db.session.commit()

    # Keep the name shown across the portal in sync
    session["user"]["first_name"] = user.first_name
    session["user"]["last_name"] = user.last_name
    session.modified = True

    flash("Profile updated successfully.", "success")
    return _settings_back("profile")


# ----------------------------------------------------------
# Password
# ----------------------------------------------------------
@pages_bp.route("/settings/password", methods=["POST"])
def patient_change_password():

    user, patient = get_current_patient()
    if not patient:
        flash("Unauthorized", "danger")
        return redirect(url_for("pages.login"))

    current_pwd = request.form.get("current_password", "")
    new_pwd = request.form.get("new_password", "")
    confirm_pwd = request.form.get("confirm_password", "")

    if not check_password_hash(user.password_hash, current_pwd):
        flash("Current password is incorrect.", "danger")
        return _settings_back("password")

    problem = _patient_validate_new_password(new_pwd)
    if problem:
        flash(problem, "warning")
        return _settings_back("password")

    if new_pwd != confirm_pwd:
        flash("New passwords do not match.", "warning")
        return _settings_back("password")

    if check_password_hash(user.password_hash, new_pwd):
        flash("New password must be different from the current password.", "warning")
        return _settings_back("password")

    user.password_hash = generate_password_hash(new_pwd)
    db.session.commit()

    flash("Password changed successfully.", "success")
    return _settings_back("password")


# ----------------------------------------------------------
# Preferences (settings table) - one endpoint, one "section" per card
# ----------------------------------------------------------
@pages_bp.route("/settings/preferences", methods=["POST"])
def patient_update_preferences():

    user, patient = get_current_patient()
    if not patient:
        flash("Unauthorized", "danger")
        return redirect(url_for("pages.login"))

    setting = _get_or_create_patient_setting(user.id)
    section = request.form.get("section", "")

    # ---------------- Appearance ----------------
    if section == "appearance":

        theme = request.form.get("theme", "light")
        language = request.form.get("language", "English")
        timezone = request.form.get("timezone", "Asia/Kolkata")

        valid_languages = set(PATIENT_LANGUAGES)
        valid_timezones = {tz for tz, _ in PATIENT_TIMEZONES}
        # Never reject a value that is already stored on the account
        if setting.language:
            valid_languages.add(setting.language)
        if setting.timezone:
            valid_timezones.add(setting.timezone)

        if (
            theme not in ("light", "dark")
            or language not in valid_languages
            or timezone not in valid_timezones
        ):
            flash("Please choose valid appearance options.", "danger")
            return _settings_back("appearance")

        setting.theme = theme
        setting.language = language
        setting.timezone = timezone
        db.session.commit()

        flash("Appearance preferences saved.", "success")
        return _settings_back("appearance")

    if section == "reset_appearance":

        setting.theme = "light"
        setting.language = "English"
        setting.timezone = "Asia/Kolkata"
        db.session.commit()

        flash("Appearance preferences reset to defaults.", "success")
        return _settings_back("appearance")

    # ---------------- Notifications ----------------
    if section == "notifications":

        for field in PATIENT_NOTIFICATION_FIELDS:
            setattr(setting, field, field in request.form)
        db.session.commit()

        flash("Notification preferences saved.", "success")
        return _settings_back("notifications")

    if section == "reset_notifications":

        setting.email_notifications = True
        setting.sms_notifications = False
        setting.emergency_notifications = True
        setting.appointment_notifications = True
        setting.report_notifications = True
        setting.ai_notifications = True
        setting.battery_notifications = True
        db.session.commit()

        flash("Notification preferences reset to defaults.", "success")
        return _settings_back("notifications")

    # ---------------- Health ring ----------------
    if section == "ring":

        try:
            interval = int(request.form.get("sync_interval", setting.sync_interval or 15))
            battery = int(request.form.get("battery_alert_percentage", setting.battery_alert_percentage or 20))
        except (TypeError, ValueError):
            flash("Please choose valid health ring options.", "danger")
            return _settings_back("ring")

        valid_intervals = set(PATIENT_SYNC_INTERVALS)
        if setting.sync_interval:
            valid_intervals.add(setting.sync_interval)

        if interval not in valid_intervals or not 5 <= battery <= 50:
            flash("Please choose valid health ring options.", "danger")
            return _settings_back("ring")

        setting.auto_sync = "auto_sync" in request.form
        setting.sync_interval = interval
        setting.battery_alert_percentage = battery
        db.session.commit()

        flash("Health ring preferences saved.", "success")
        return _settings_back("ring")

    # ---------------- Privacy & sign-in security ----------------
    if section == "privacy":

        setting.share_with_doctor = "share_with_doctor" in request.form
        setting.share_with_family = "share_with_family" in request.form
        setting.login_alerts = "login_alerts" in request.form
        db.session.commit()

        flash("Privacy & security preferences saved.", "success")
        return _settings_back("privacy")

    flash("Invalid request.", "danger")
    return redirect(url_for("pages.settings"))


# ==========================================================
# DOCTOR DASHBOARD
# ==========================================================
@pages_bp.route("/doctor/notifications/mark-all-read", methods=["POST"])
def doctor_notifications_mark_all_read():
    """Mark the signed-in doctor's own notifications as read (DB)."""
    session_user = session.get("user")
    if not isinstance(session_user, dict) or session_user.get("role") != "doctor":
        return jsonify({"success": False, "message": "Unauthorized"}), 401
    try:
        Notification.query.filter_by(
            user_id=session_user.get("id"), is_read=False
        ).update({Notification.is_read: True})
        db.session.commit()
    except Exception:
        db.session.rollback()
        return jsonify({"success": False, "message": "Could not update notifications."}), 500
    return jsonify({"success": True, "unread_count": 0})


def _is_critical_reading(r):
    """Shared rule for the Critical Patients card (dashboard + AI page)."""
    hr, spo2 = r.heart_rate, r.spo2
    temp, systolic = _temp_c(r.body_temperature), r.blood_pressure_systolic
    return bool(
        (hr is not None and (hr < 50 or hr > 130))
        or (spo2 is not None and spo2 < 90)
        or (temp is not None and (temp >= 39.4 or temp <= 35))
        or (systolic is not None and (systolic >= 180 or systolic <= 90))
    )


def _is_warning_reading(r):
    """Shared rule for the Warning Patients card. Critical readings are excluded."""
    hr, spo2 = r.heart_rate, r.spo2
    return not _is_critical_reading(r) and bool(
        (hr is not None and (hr < 60 or hr > 100))
        or (spo2 is not None and spo2 < 95)
    )


def _dr_clamp(value, low=0, high=100):
    return max(low, min(high, value))


def _dr_radar_scores(avg):
    """0-100 scores (higher = better) for the doctor's radar chart.

    avg holds the average of each patient's LATEST reading. Rules are simple
    and fixed so the chart is explainable:
      Heart Rate  100 when 60-100 bpm, -4 per bpm outside that range
      SpO2        the SpO2 % itself
      Sleep       hours / 8 h
      Activity    steps / 8000
      Stress      100 - stress level
      Respiration 100 when 12-20 /min, -8 per breath outside that range
    """
    def score(key, fn):
        v = avg.get(key)
        return 0 if v is None else int(round(_dr_clamp(fn(v))))

    return [
        score("heart_rate", lambda v: 100 - 4 * max(0, 60 - v, v - 100)),
        score("spo2", lambda v: v),
        score("sleep_hours", lambda v: v / 8 * 100),
        score("steps", lambda v: v / 8000 * 100),
        score("stress_level", lambda v: 100 - v),
        score("respiratory_rate", lambda v: 100 - 8 * max(0, 12 - v, v - 20)),
    ]


@pages_bp.route("/doctor-dashboard")
def doctor_dashboard():

    if "user" not in session:
        return redirect(url_for("pages.login"))

    if session["user"]["role"] != "doctor":
        return redirect(url_for("pages.login"))

    user = User.query.get(session["user"]["id"])

    if not user:
        return redirect(url_for("pages.login"))

    doctor = Doctor.query.filter_by(user_id=user.id).first()

    if not doctor:
        return redirect(url_for("pages.login"))

    today = _ist_today()
    months = _adm_months(6)
    month_labels = [date(y, m, 1).strftime("%b") for y, m in months]
    month_start_utc = datetime(months[0][0], months[0][1], 1) - IST_OFFSET

    # ==========================================================
    # PATIENTS + their latest reading / ring (3 queries, not N+1)
    # ==========================================================
    patients = Patient.query.filter_by(
        assigned_doctor_id=doctor.id,
        status="active"
    ).all()
    patient_ids = [p.id for p in patients]
    total_patients = len(patients)

    latest_by_patient = {}
    doctor_rings = []
    if patient_ids:
        last_sub = (
            db.session.query(
                HealthData.patient_id.label("pid"),
                func.max(HealthData.recorded_at).label("mx"),
            )
            .filter(HealthData.patient_id.in_(patient_ids))
            .group_by(HealthData.patient_id)
            .subquery()
        )
        for h in (
            HealthData.query
            .join(last_sub, db.and_(
                HealthData.patient_id == last_sub.c.pid,
                HealthData.recorded_at == last_sub.c.mx,
            ))
            .all()
        ):
            latest_by_patient[h.patient_id] = h
        doctor_rings = HealthRing.query.filter(
            HealthRing.patient_id.in_(patient_ids)
        ).all()

    ring_by_patient = {}
    for r in doctor_rings:
        cur = ring_by_patient.get(r.patient_id)
        if cur is None or (r.last_sync and (not cur.last_sync or r.last_sync > cur.last_sync)):
            ring_by_patient[r.patient_id] = r

    tone_color = {
        "good": "var(--hr-green)",
        "warn": "var(--hr-orange)",
        "bad": "var(--hr-red)",
    }
    alert_patient_ids = _active_alert_patient_ids([p.id for p in patients])

    for patient in patients:
        lh = latest_by_patient.get(patient.id)
        patient.latest_health = lh
        sc = _my_health_score(lh, patient.id in alert_patient_ids)
        patient.score_value = sc["value"] if sc else None
        patient.score_color = tone_color.get(sc["tone"], "var(--hr-text-400)") if sc else "var(--hr-text-400)"
        dob = patient.user.date_of_birth if patient.user else None
        patient.age_years = (
            today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
            if dob else None
        )
        ring = ring_by_patient.get(patient.id)
        patient.ring_label = (
            _adm_ring_bucket(ring.battery_percentage, ring.connection_status)
            if ring else None
        )
        patient.ring_css = _ADM_RING_CSS.get(patient.ring_label, "disconnected")
        seen = (ring.last_sync if ring and ring.last_sync else None) or (
            lh.recorded_at if lh else None
        )
        patient.last_seen = _adm_time_ago(seen) if seen else ""

    latest_rows = list(latest_by_patient.values())

    # ==========================================================
    # STAT CARDS
    # ==========================================================
    today_appointments = Appointment.query.filter(
        Appointment.doctor_id == doctor.id,
        Appointment.appointment_date == today
    ).count()

    # Critical = the patient's CURRENT (latest) reading is out of safe range
    critical_rows = [h for h in latest_rows if _is_critical_reading(h)]
    critical_patients = len(critical_rows)
    warning_patients = sum(1 for h in latest_rows if _is_warning_reading(h))

    online_rings = sum(
        1 for r in doctor_rings
        if _adm_ring_bucket(r.battery_percentage, r.connection_status)
        not in ("Offline", "Disconnected")
    )

    total_reports = Report.query.filter(
        Report.doctor_id == doctor.id
    ).count()

    active_emergency = (
        EmergencyAlert.query
        .join(Patient)
        .filter(
            Patient.assigned_doctor_id == doctor.id,
            func.lower(EmergencyAlert.status) == "active"
        )
        .count()
    )

    hr_values = [h.heart_rate for h in latest_rows if h.heart_rate is not None]
    average_heart_rate = int(round(sum(hr_values) / len(hr_values))) if hr_values else 0

    ai_alerts = (
        AIInsight.query
        .join(Patient)
        .filter(Patient.assigned_doctor_id == doctor.id)
        .count()
    )

    # ==========================================================
    # CHART 1 : AVG HRV PER MONTH (IST, last 6 months, gaps = 0)
    # ==========================================================
    shifted_rec = HealthData.recorded_at + IST_OFFSET
    hrv_rows = (
        db.session.query(
            db.extract("year", shifted_rec),
            db.extract("month", shifted_rec),
            func.avg(HealthData.heart_rate_variability),
        )
        .join(Patient, Patient.id == HealthData.patient_id)
        .filter(
            Patient.assigned_doctor_id == doctor.id,
            HealthData.recorded_at >= month_start_utc,
        )
        .group_by(sa_literal_column("1"), sa_literal_column("2"))
        .all()
    )
    hrv_lookup = {(int(y), int(m)): v for y, m, v in hrv_rows}
    recovery_scores = [int(round(hrv_lookup.get(ym) or 0)) for ym in months]
    recovery_labels = month_labels

    # ==========================================================
    # CHART 2 : HEART RATE DISTRIBUTION (readings, last 30 days)
    # ==========================================================
    since_30 = datetime.utcnow() - timedelta(days=30)
    hr_row = (
        db.session.query(
            func.sum(sa_case((HealthData.heart_rate < 60, 1), else_=0)),
            func.sum(sa_case((db.and_(HealthData.heart_rate >= 60, HealthData.heart_rate <= 100), 1), else_=0)),
            func.sum(sa_case((db.and_(HealthData.heart_rate > 100, HealthData.heart_rate <= 120), 1), else_=0)),
            func.sum(sa_case((HealthData.heart_rate > 120, 1), else_=0)),
        )
        .join(Patient, Patient.id == HealthData.patient_id)
        .filter(
            Patient.assigned_doctor_id == doctor.id,
            HealthData.heart_rate.isnot(None),
            HealthData.recorded_at >= since_30,
        )
        .first()
    )
    low, normal, elevated, high = [int(x or 0) for x in (hr_row or (0, 0, 0, 0))]
    heart_rate_distribution = [normal, elevated, high, low]

    # ==========================================================
    # CHART 3 : APPOINTMENTS THIS WEEK (Mon-Sun, IST)
    # ==========================================================
    monday = today - timedelta(days=today.weekday())
    week_rows = (
        db.session.query(Appointment.appointment_date, func.count())
        .filter(
            Appointment.doctor_id == doctor.id,
            Appointment.appointment_date >= monday,
            Appointment.appointment_date <= monday + timedelta(days=6),
        )
        .group_by(Appointment.appointment_date)
        .all()
    )
    week_lookup = {d: c for d, c in week_rows}
    daily_appointments = [
        week_lookup.get(monday + timedelta(days=i), 0) for i in range(7)
    ]

    # ==========================================================
    # CHART 4 : RADAR (0-100 scores from each patient's latest reading)
    # ==========================================================
    def _latest_avg(attr):
        vals = [getattr(h, attr) for h in latest_rows if getattr(h, attr) is not None]
        return sum(vals) / len(vals) if vals else None

    health_scores = _dr_radar_scores({
        k: _latest_avg(k)
        for k in ("heart_rate", "spo2", "sleep_hours", "steps",
                  "stress_level", "respiratory_rate")
    })

    # ==========================================================
    # CHART 5 : EMERGENCY ALERTS PER MONTH (IST, last 6 months)
    # ==========================================================
    shifted_alert = EmergencyAlert.created_at + IST_OFFSET
    alert_rows = (
        db.session.query(
            db.extract("year", shifted_alert),
            db.extract("month", shifted_alert),
            func.count(EmergencyAlert.id),
        )
        .join(Patient, Patient.id == EmergencyAlert.patient_id)
        .filter(
            Patient.assigned_doctor_id == doctor.id,
            EmergencyAlert.created_at >= month_start_utc,
        )
        .group_by(sa_literal_column("1"), sa_literal_column("2"))
        .all()
    )
    alert_lookup = {(int(y), int(m)): c for y, m, c in alert_rows}
    emergency_cases = [alert_lookup.get(ym, 0) for ym in months]
    emergency_labels = month_labels

    # ==========================================================
    # CHART 6 : CONSULTATION TYPE, last 6 weeks (1 query)
    # ==========================================================
    week0 = monday
    first_ws = week0 - timedelta(days=7 * 5)
    weekly_labels = [
        (first_ws + timedelta(days=7 * i)).strftime("%d %b").lstrip("0")
        for i in range(6)
    ]
    in_person = [0] * 6
    video_call = [0] * 6
    for a_date, a_type, cnt in (
        db.session.query(
            Appointment.appointment_date,
            Appointment.appointment_type,
            func.count(),
        )
        .filter(
            Appointment.doctor_id == doctor.id,
            Appointment.appointment_date >= first_ws,
            Appointment.appointment_date <= week0 + timedelta(days=6),
        )
        .group_by(Appointment.appointment_date, Appointment.appointment_type)
        .all()
    ):
        idx = (a_date - first_ws).days // 7
        if 0 <= idx < 6:
            kind = (a_type or "").lower()
            if kind == "online":
                video_call[idx] += cnt
            elif kind == "offline":
                in_person[idx] += cnt

    # ==========================================================
    # DASHBOARD CARDS
    # ==========================================================
    def _ago(dt):
        return _adm_time_ago(dt)

    def _pname(p):
        u = p.user if p else None
        if not u:
            return "Patient"
        return (f"{u.first_name or ''} {u.last_name or ''}").strip() or "Patient"

    def _initials(name):
        parts = [x for x in name.split() if x]
        return "".join(x[0] for x in parts[:2]).upper() or "P"

    critical_list = []
    if critical_rows:
        crit_by_id = {h.patient_id: h for h in critical_rows}
        for cp in [p for p in patients if p.id in crit_by_id][:3]:
            lh = crit_by_id[cp.id]
            nm = _pname(cp)
            critical_list.append({
                "name": nm,
                "initials": _initials(nm),
                "heart_rate": lh.heart_rate if lh.heart_rate is not None else None,
                "spo2": lh.spo2 if lh.spo2 is not None else None,
                "stress": lh.stress_level if lh.stress_level is not None else None,
            })

    def _avg(attr, digits=0):
        vals = [
            getattr(h, attr) for h in latest_rows
            if getattr(h, attr) is not None
        ]
        if not vals:
            return None
        v = sum(vals) / len(vals)
        return round(v, digits) if digits else int(round(v))

    batteries = [
        r.battery_percentage for r in doctor_rings
        if r.battery_percentage is not None
    ]
    live_vitals = {
        "heart_rate": _avg("heart_rate"),
        "spo2": _avg("spo2"),
        "temperature": _avg("body_temperature", 1),
        "sleep": _avg("sleep_hours", 1),
        "stress": _avg("stress_level"),
        "steps": _avg("steps"),
        "calories": _avg("calories"),
        "battery": int(round(sum(batteries) / len(batteries))) if batteries else None,
        "rings_total": len(doctor_rings),
        "rings_connected": online_rings,
        "rings_pct": int(round(online_rings * 100 / len(doctor_rings))) if doctor_rings else 0,
    }

    todays_appt_rows = (
        Appointment.query
        .filter(
            Appointment.doctor_id == doctor.id,
            Appointment.appointment_date == today
        )
        .order_by(Appointment.appointment_time.asc())
        .all()
    )
    todays_appointments = []
    for a in todays_appt_rows:
        nm = _pname(a.patient)
        todays_appointments.append({
            "time": a.appointment_time.strftime("%I:%M %p") if a.appointment_time else "-",
            "name": nm,
            "initials": _initials(nm),
            "reason": a.reason or "-",
            "type": (a.appointment_type or "").title(),
            "status": a.status or "",
            "meeting_link": a.meeting_link if a.appointment_type == "online" else None,
        })
    today_label = today.strftime("%B %d, %Y").replace(" 0", " ")
    today_full_label = today.strftime("%A, %B %d, %Y").replace(" 0", " ")

    ai_insight_list = []
    for ins in (
        AIInsight.query
        .join(Patient)
        .filter(Patient.assigned_doctor_id == doctor.id)
        .order_by(AIInsight.created_at.desc())
        .limit(3)
        .all()
    ):
        ai_insight_list.append({
            "title": ins.title or (ins.insight_type or "AI Insight"),
            "description": ins.description or "",
            "patient": _pname(ins.patient),
            "risk": (ins.risk_level or "").lower(),
        })

    emergency_alert_list = []
    for al in (
        EmergencyAlert.query
        .join(Patient)
        .filter(Patient.assigned_doctor_id == doctor.id)
        .order_by(EmergencyAlert.created_at.desc())
        .limit(4)
        .all()
    ):
        emergency_alert_list.append({
            "patient": _pname(al.patient),
            "type": (al.alert_type or "Alert"),
            "message": al.message or "",
            "severity": (al.severity or "").lower(),
            "status": (al.status or "").lower(),
            "ago": _ago(al.created_at),
        })

    notif_rows = (
        Notification.query
        .filter_by(user_id=user.id)
        .order_by(Notification.created_at.desc())
        .limit(6)
        .all()
    )
    dashboard_notifications = [{
        "id": n.id,
        "title": n.title or "",
        "message": n.message or "",
        "type": (n.notification_type or "").lower(),
        "unread": not n.is_read,
        "ago": _ago(n.created_at),
    } for n in notif_rows]
    dashboard_unread_notifications = (
        Notification.query.filter_by(user_id=user.id, is_read=False).count()
    )

    full_name = f"{user.first_name or ''} {user.last_name or ''}".strip() or "Doctor"

    return render_template(
        "dashboard/doctor_dashboard.html",
        user=user,
        doctor=doctor,
        doctor_name=full_name,
        doctor_initials=_adm_initials(full_name),
        patients=patients,
        total_patients=total_patients,
        today_appointments=today_appointments,
        critical_patients=critical_patients,
        warning_patients=warning_patients,
        active_health_rings=online_rings,
        total_reports=total_reports,
        emergency_count=active_emergency,
        emergency_cases=active_emergency,
        average_heart_rate=average_heart_rate,
        ai_alerts=ai_alerts,
        recovery_scores=recovery_scores,
        heart_rate_distribution=heart_rate_distribution,
        daily_appointments=daily_appointments,
        health_scores=health_scores,
        emergency_cases_chart=emergency_cases,
        in_person=in_person,
        video_call=video_call,
        recovery_labels=recovery_labels,
        emergency_labels=emergency_labels,
        weekly_labels=weekly_labels,
        critical_list=critical_list,
        live_vitals=live_vitals,
        todays_appointments=todays_appointments,
        today_label=today_label,
        today_full_label=today_full_label,
        ai_insight_list=ai_insight_list,
        emergency_alert_list=emergency_alert_list,
        dashboard_notifications=dashboard_notifications,
        dashboard_unread_notifications=dashboard_unread_notifications,
        now=datetime.utcnow
    )


@pages_bp.route("/doctor-my-patients")
def doctor_my_patients():

    # ==========================================================
    # DOCTOR LOGIN CHECK
    # ==========================================================

    if "user" not in session:
        return redirect(url_for("pages.login"))

    if session["user"]["role"] != "doctor":
        return redirect(url_for("pages.login"))

    user = User.query.get(session["user"]["id"])

    if not user:
        return redirect(url_for("pages.login"))

    doctor = Doctor.query.filter_by(
        user_id=user.id
    ).first()

    if not doctor:
        return redirect(url_for("pages.login"))

    # ==========================================================
    # GET ASSIGNED ACTIVE PATIENTS
    # ==========================================================

    patients = Patient.query.filter_by(
        assigned_doctor_id=doctor.id,
        status="active"
    ).all()

    connected_rings = 0
    critical_patients = 0

    # ==========================================================
    # PREPARE PATIENT DATA
    # ==========================================================

    for patient in patients:

        # ------------------------------------------------------
        # Latest Health Data
        # ------------------------------------------------------

        latest = (
            HealthData.query
            .filter_by(
                patient_id=patient.id
            )
            .order_by(
                HealthData.recorded_at.desc()
            )
            .first()
        )

        patient.latest_health = latest
        patient.health_score = None

        # ------------------------------------------------------
        # Latest Appointment
        # ------------------------------------------------------

        patient.latest_appointment = (
            Appointment.query
            .filter_by(
                patient_id=patient.id,
                doctor_id=doctor.id
            )
            .order_by(
                Appointment.appointment_date.desc(),
                Appointment.appointment_time.desc()
            )
            .first()
        )

        # ------------------------------------------------------
        # Latest Medical Report
        # ------------------------------------------------------

        patient.latest_report = (
            Report.query
            .filter_by(
                patient_id=patient.id
            )
            .order_by(
                Report.generated_at.desc()
            )
            .first()
        )

        # ------------------------------------------------------
        # Emergency Contact
        # ------------------------------------------------------

        emergency_name = getattr(
            patient,
            "emergency_contact_name",
            None
        )

        emergency_phone = getattr(
            patient,
            "emergency_contact_phone",
            None
        )

        if emergency_name and emergency_phone:

            patient.view_emergency_contact = (
                f"{emergency_name} - {emergency_phone}"
            )

        elif emergency_name:

            patient.view_emergency_contact = emergency_name

        elif emergency_phone:

            patient.view_emergency_contact = emergency_phone

        else:

            patient.view_emergency_contact = "  "

        # ------------------------------------------------------
        # Assigned Doctor
        # ------------------------------------------------------

        assigned_doctor = getattr(
            patient,
            "assigned_doctor",
            None
        )

        if assigned_doctor and assigned_doctor.user:

            first_name = (
                assigned_doctor.user.first_name
                or ""
            )

            last_name = (
                assigned_doctor.user.last_name
                or ""
            )

            patient.view_doctor_name = (
                f"{first_name} {last_name}"
            ).strip()

            if not patient.view_doctor_name:
                patient.view_doctor_name = "  "

        else:

            patient.view_doctor_name = "  "

        # ------------------------------------------------------
        # Calculate Age
        # ------------------------------------------------------

        patient.view_age = "  "

        if (
            patient.user
            and patient.user.date_of_birth
        ):

            dob = patient.user.date_of_birth
            today = date.today()

            patient.view_age = (
                today.year
                - dob.year
                - (
                    (today.month, today.day)
                    < (dob.month, dob.day)
                )
            )

        # ------------------------------------------------------
        # Health Score
        # ------------------------------------------------------

        if latest:

            score = 100

            # Heart Rate
            if latest.heart_rate is not None:

                if (
                    latest.heart_rate > 110
                    or latest.heart_rate < 50
                ):
                    score -= 20

            # SpO2
            if latest.spo2 is not None:

                if latest.spo2 < 95:
                    score -= 20

            patient.health_score = max(
                score,
                0
            )

            # Patient has health/ring data
            connected_rings += 1

            # Critical patient
            if (
                (
                    latest.heart_rate is not None
                    and latest.heart_rate > 110
                )
                or
                (
                    latest.spo2 is not None
                    and latest.spo2 < 95
                )
            ):

                critical_patients += 1

    # ==========================================================
    # TOTAL PATIENTS
    # ==========================================================

    total_patients = len(patients)

    # ==========================================================
    # APPOINTMENT COUNT
    # ==========================================================

    today_visits = (
        Appointment.query
        .filter_by(
            doctor_id=doctor.id
        )
        .count()
    )

    # ==========================================================
    # RENDER PAGE
    # ==========================================================

    return render_template(
        "dashboard/doctor_my_patients.html",

        user=user,

        doctor=doctor,

        patients=patients,

        total_patients=total_patients,

        today_visits=today_visits,

        critical_patients=critical_patients,

        connected_rings=connected_rings,

        now=datetime.utcnow
    )
# ==========================================================
# DOCTOR PORTAL — AI HEALTH INSIGHTS
# ----------------------------------------------------------
# PASTE THIS WHOLE BLOCK INTO routes/pages.py, directly after the
# doctor_my_patients() route and before the
# "DOCTOR PORTAL GLOBAL SEARCH" block.
#
# No new imports are needed at the top of pages.py: everything used
# here (session, request, jsonify, redirect, url_for, render_template,
# datetime, date, timedelta, db, User, Doctor, Patient, HealthData,
# AIInsight) is already imported there.
#
# Data source : existing HealthData / Patient / User / AIInsight tables.
# AI source   : NONE. No AI integration exists in the project, so the
#               page runs a rule-based "Health Data Analysis" over the
#               real HealthData rows. It never claims an AI model wrote it.
# DB changes  : NONE (no new tables, models or columns).
# ==========================================================

# ----------------------------------------------------------
# Analysis configuration
# ----------------------------------------------------------
AI_INSIGHT_PERIODS = {
    "24h": ("Last 24 Hours", timedelta(hours=24)),
    "7d": ("Last 7 Days", timedelta(days=7)),
    "30d": ("Last 30 Days", timedelta(days=30)),
}
AI_INSIGHT_MAX_CUSTOM_DAYS = 366
AI_INSIGHT_MAX_CHART_POINTS = 300      # above this, points are averaged per hour/day
AI_INSIGHT_MIN_TREND_READINGS = 5      # readings needed before a trend is described
AI_INSIGHT_MIN_PATTERN_READINGS = 3    # flagged readings needed before a pattern is reported
AI_INSIGHT_LATEST_LOOKBACK = 200       # newest rows scanned for the "current health" cards
AI_INSIGHT_HISTORY_LIMIT = 10

# ----------------------------------------------------------
# SCREENING THRESHOLDS  (screening indicators ONLY - not diagnoses)
#
#   heart_rate        > 100 bpm or < 50 bpm   common adult reference limits.
#                     The data does not record whether the reading was taken
#                     at rest, so wording stays cautious.
#   spo2              < 95 %                  common lower screening limit.
#   blood pressure    >= 130 systolic or      lower bound of "elevated" ranges
#                     >= 80 diastolic         in widely used adult guidance.
#   respiratory_rate  < 12 or > 20 /min       common adult reference range.
#   sleep_hours       < 6 hrs                 common short-sleep screening limit.
#
# NO threshold is applied to:
#   body_temperature  the unit (C or F) is not defined in the schema.
#   stress_level      the scale is not defined; only the patient's own
#                     earlier-vs-later average is compared.
#   heart_rate_variability  individual baseline only.
#
# A pattern needs >= AI_INSIGHT_MIN_PATTERN_READINGS flagged readings.
# A trend needs >= AI_INSIGHT_MIN_TREND_READINGS readings; the period's
# readings are split in time order into an "earlier" and a "later" half
# and their averages are compared against the minimum change below.
# ----------------------------------------------------------
AI_INSIGHT_THRESHOLDS = {
    "heart_rate_high": 100,
    "heart_rate_low": 50,
    "spo2_low": 95,
    "bp_systolic": 130,
    "bp_diastolic": 80,
    "resp_low": 12,
    "resp_high": 20,
    "sleep_low": 6,
}

# attribute, label, unit (None = unit not defined by the data), (trend mode, minimum change)
AI_INSIGHT_METRICS = [
    ("heart_rate", "Heart Rate", "bpm", ("relative", 0.10)),
    ("spo2", "SpO₂", "%", ("absolute", 1.0)),
    ("blood_pressure_systolic", "Systolic Blood Pressure", "mmHg", ("absolute", 5.0)),
    ("blood_pressure_diastolic", "Diastolic Blood Pressure", "mmHg", ("absolute", 5.0)),
    ("stress_level", "Stress", None, ("relative", 0.20)),
    ("sleep_hours", "Sleep", "hrs", ("absolute", 1.0)),
    ("heart_rate_variability", "HRV", None, ("relative", 0.20)),
    ("respiratory_rate", "Respiratory Rate", "breaths/min", ("absolute", 2.0)),
]

AI_INSIGHT_GROUP_LABEL = {
    "blood_pressure_systolic": "Blood Pressure",
    "blood_pressure_diastolic": "Blood Pressure",
}

AI_INSIGHT_COLUMNS = [
    "heart_rate",
    "spo2",
    "body_temperature",
    "stress_level",
    "sleep_hours",
    "heart_rate_variability",
    "respiratory_rate",
    "blood_pressure_systolic",
    "blood_pressure_diastolic",
]


# ----------------------------------------------------------
# Small helpers
# ----------------------------------------------------------
def _ai_get_current_doctor():
    """Same doctor-session pattern as the other Doctor Portal pages.
    Returns (user, doctor) or (None, None)."""
    if "user" not in session:
        return None, None

    if session["user"].get("role") != "doctor":
        return None, None

    user = User.query.get(session["user"]["id"])

    if not user:
        return None, None

    doctor = Doctor.query.filter_by(user_id=user.id).first()

    if not doctor:
        return None, None

    return user, doctor


def _ai_txt(value):
    """72.0 -> '72', 98.46 -> '98.5' (display only)."""
    return f"{round(float(value), 1):g}"


def _ai_val(value, unit=None):
    text = _ai_txt(value)
    if not unit:
        return text
    return f"{text}{unit}" if unit == "%" else f"{text} {unit}"


def _ai_fmt_dt(dt):
    return dt.strftime("%d %b %Y, %I:%M %p") if dt else None


def _ai_age(dob):
    if not dob:
        return None
    today = date.today()
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def _ai_mean(values):
    return sum(values) / len(values)


def _ai_plural(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _ai_resolve_period(args):
    """Returns (key, label, start, end_exclusive_or_None, display_end, error)."""
    key = (args.get("period") or "7d").strip()

    if key in AI_INSIGHT_PERIODS:
        label, delta = AI_INSIGHT_PERIODS[key]
        now = datetime.utcnow()
        return key, label, now - delta, None, now, None

    if key == "custom":
        try:
            start_day = datetime.strptime(args.get("start_date", ""), "%Y-%m-%d")
            end_day = datetime.strptime(args.get("end_date", ""), "%Y-%m-%d")
        except ValueError:
            return key, None, None, None, None, "Invalid date range."

        if end_day < start_day:
            return key, None, None, None, None, "The end date must not be before the start date."

        if (end_day - start_day).days > AI_INSIGHT_MAX_CUSTOM_DAYS:
            return key, None, None, None, None, "Please choose a range of one year or less."

        return (
            key,
            "Custom Range",
            start_day,
            end_day + timedelta(days=1),
            end_day,
            None,
        )

    return key, None, None, None, None, "Invalid time period."


def _ai_series_for(rows, attr):
    """[(recorded_at, value)] for non-null readings, oldest first."""
    return [
        (r.recorded_at, getattr(r, attr))
        for r in rows
        if r.recorded_at is not None and getattr(r, attr) is not None
    ]


def _ai_halves(vals):
    nums = [v for _, v in vals]
    mid = len(nums) // 2
    return nums[:mid], nums[mid:]


def _ai_build_series(rows, attrs, names, span_days):
    """Chart series built only from real rows. Rows missing any of the
    requested attributes are skipped. When there are more than
    AI_INSIGHT_MAX_CHART_POINTS points they are averaged per hour
    (span <= 7 days) or per day, and the response says so."""
    points = []
    for r in rows:
        if r.recorded_at is None:
            continue
        vals = [getattr(r, a) for a in attrs]
        if any(v is None for v in vals):
            continue
        points.append((r.recorded_at, vals))

    raw_count = len(points)
    bucket = None

    if raw_count > AI_INSIGHT_MAX_CHART_POINTS:
        bucket = "hour" if span_days <= 7 else "day"
        grouped = {}
        for ts, vals in points:
            if bucket == "hour":
                key = ts.replace(minute=0, second=0, microsecond=0)
            else:
                key = ts.replace(hour=0, minute=0, second=0, microsecond=0)
            grouped.setdefault(key, []).append(vals)

        points = [
            (key, [_ai_mean([v[i] for v in group]) for i in range(len(attrs))])
            for key, group in sorted(grouped.items())
        ]

    label_fmt = "%d %b" if bucket == "day" else "%d %b, %H:%M"

    return {
        "labels": [ts.strftime(label_fmt) for ts, _ in points],
        "series": [
            {
                "name": names[i],
                "values": [
                    round(vals[i], 2) if bucket else vals[i]
                    for _, vals in points
                ],
            }
            for i in range(len(attrs))
        ],
        "count": len(points),
        "raw_count": raw_count,
        "bucket": bucket,
    }


# ----------------------------------------------------------
# Health data analysis (rule based, real HealthData rows only)
# ----------------------------------------------------------
def _ai_analyze_health_data(rows, period_text):
    T = AI_INSIGHT_THRESHOLDS
    series = {attr: _ai_series_for(rows, attr) for attr in AI_INSIGHT_COLUMNS}

    # ---------------- statistics (incl. temperature, unclassified) ----
    stats = []
    stat_defs = [(m[0], m[1], m[2]) for m in AI_INSIGHT_METRICS]
    stat_defs.append(("body_temperature", "Body Temperature", None))

    for attr, label, unit in stat_defs:
        nums = [v for _, v in series[attr]]
        if not nums:
            continue
        stats.append({
            "metric": label,
            "unit": unit,
            "count": len(nums),
            "min": round(min(nums), 2),
            "avg": round(_ai_mean(nums), 2),
            "max": round(max(nums), 2),
        })

    # ---------------- earlier-vs-later trend per metric ---------------
    observations = []
    trends = {}
    analyzed = []

    for attr, label, unit, (mode, min_change) in AI_INSIGHT_METRICS:
        vals = series[attr]
        n = len(vals)

        if n == 0:
            continue

        if n < AI_INSIGHT_MIN_TREND_READINGS:
            observations.append({
                "metric": label,
                "kind": "insufficient",
                "text": (
                    f"{label}: insufficient data for trend analysis "
                    f"({_ai_plural(n, 'reading')} in the selected period)."
                ),
            })
            continue

        group = AI_INSIGHT_GROUP_LABEL.get(attr, label)
        if group not in analyzed:
            analyzed.append(group)

        earlier, later = _ai_halves(vals)
        e_avg, l_avg = _ai_mean(earlier), _ai_mean(later)
        diff = l_avg - e_avg

        if mode == "relative":
            change = abs(diff) / e_avg if e_avg else (float("inf") if diff else 0)
        else:
            change = abs(diff)

        if change < min_change:
            kind = "stable"
            text = (
                f"{label} remained relatively stable: average "
                f"{_ai_val(e_avg, unit)} earlier vs {_ai_val(l_avg, unit)} later "
                f"in the period ({_ai_plural(n, 'reading')})."
            )
        else:
            kind = "increase" if diff > 0 else "decrease"
            direction = "higher" if diff > 0 else "lower"
            text = (
                f"{label} average was {direction} later in the period: "
                f"{_ai_val(l_avg, unit)} vs {_ai_val(e_avg, unit)} earlier "
                f"({_ai_plural(n, 'reading')})."
            )

        trends[attr] = {
            "kind": kind,
            "earlier_avg": e_avg,
            "later_avg": l_avg,
            "earlier_n": len(earlier),
            "later_n": len(later),
        }
        observations.append({"metric": label, "kind": kind, "text": text})

    sufficient = len(analyzed) > 0

    # ---------------- detected patterns -------------------------------
    patterns = []
    follow_up = []

    def flagged_span(flagged):
        first, last = flagged[0][0], flagged[-1][0]
        if first == last:
            return f"Recorded {_ai_fmt_dt(first)}"
        return f"Recorded between {_ai_fmt_dt(first)} and {_ai_fmt_dt(last)}"

    def add(key, title, metric, description, span, follow, attention=True):
        patterns.append({
            "key": key,
            "title": title,
            "metric": metric,
            "description": description,
            "period": span,
            "attention": attention,
        })
        if follow and follow not in follow_up:
            follow_up.append(follow)

    MINP = AI_INSIGHT_MIN_PATTERN_READINGS

    # Heart rate
    hr = series["heart_rate"]
    high = [x for x in hr if x[1] > T["heart_rate_high"]]
    low = [x for x in hr if x[1] < T["heart_rate_low"]]

    if len(high) >= MINP:
        add(
            "hr_high", "Elevated Heart Rate Pattern", "Heart Rate",
            f"{len(high)} of {len(hr)} heart-rate readings were above "
            f"{T['heart_rate_high']} bpm (highest: {_ai_txt(max(v for _, v in high))} bpm). "
            "Whether readings were taken at rest is not recorded.",
            flagged_span(high),
            "Review recent heart-rate readings and trend.",
        )

    if len(low) >= MINP:
        add(
            "hr_low", "Low Heart Rate Pattern", "Heart Rate",
            f"{len(low)} of {len(hr)} heart-rate readings were below "
            f"{T['heart_rate_low']} bpm (lowest: {_ai_txt(min(v for _, v in low))} bpm). "
            "Whether readings were taken at rest is not recorded.",
            flagged_span(low),
            "Review recent heart-rate readings and trend.",
        )

    # SpO2
    spo2 = series["spo2"]
    spo2_low = [x for x in spo2 if x[1] < T["spo2_low"]]

    if len(spo2_low) >= MINP:
        add(
            "spo2_low", "Lower SpO₂ Pattern", "SpO₂",
            f"{len(spo2_low)} of {len(spo2)} SpO₂ readings were below "
            f"{T['spo2_low']}% (lowest: {_ai_txt(min(v for _, v in spo2_low))}%).",
            flagged_span(spo2_low),
            "Review recent SpO₂ readings.",
        )

    # Blood pressure (a reading counts if either value is at/above its limit)
    bp = [
        (r.recorded_at, r.blood_pressure_systolic, r.blood_pressure_diastolic)
        for r in rows
        if r.recorded_at is not None
        and (r.blood_pressure_systolic is not None or r.blood_pressure_diastolic is not None)
    ]
    bp_flagged = [
        x for x in bp
        if (x[1] is not None and x[1] >= T["bp_systolic"])
        or (x[2] is not None and x[2] >= T["bp_diastolic"])
    ]

    if len(bp_flagged) >= MINP:
        max_s = max((s for _, s, _ in bp_flagged if s is not None), default=None)
        max_d = max((d for _, _, d in bp_flagged if d is not None), default=None)
        highest = []
        if max_s is not None:
            highest.append(f"systolic {max_s}")
        if max_d is not None:
            highest.append(f"diastolic {max_d}")
        add(
            "bp_high", "Elevated Blood Pressure Pattern", "Blood Pressure",
            f"{len(bp_flagged)} of {len(bp)} blood-pressure readings were at or above "
            f"{T['bp_systolic']}/{T['bp_diastolic']} mmHg"
            + (f" (highest: {', '.join(highest)} mmHg)." if highest else "."),
            flagged_span([(ts, None) for ts, _, _ in bp_flagged]),
            "Review repeated elevated blood-pressure readings.",
        )

    # Sleep
    sleep = series["sleep_hours"]
    sleep_short = [x for x in sleep if x[1] < T["sleep_low"]]

    if len(sleep_short) >= MINP:
        add(
            "sleep_short", "Short Sleep Pattern", "Sleep",
            f"{len(sleep_short)} of {len(sleep)} sleep readings were below "
            f"{T['sleep_low']} hrs (lowest: {_ai_txt(min(v for _, v in sleep_short))} hrs).",
            flagged_span(sleep_short),
            "Review sleep pattern.",
        )

    sleep_trend = trends.get("sleep_hours")
    if sleep_trend and sleep_trend["kind"] == "decrease":
        add(
            "sleep_decline", "Reduced Sleep Pattern", "Sleep",
            f"Average sleep duration decreased compared with earlier readings "
            f"({_ai_txt(sleep_trend['later_avg'])} hrs later vs "
            f"{_ai_txt(sleep_trend['earlier_avg'])} hrs earlier).",
            period_text,
            "Review sleep pattern.",
        )

    # Respiratory rate
    resp = series["respiratory_rate"]
    resp_out = [x for x in resp if x[1] < T["resp_low"] or x[1] > T["resp_high"]]

    if len(resp_out) >= MINP:
        add(
            "resp_out", "Respiratory Rate Outside Screening Range", "Respiratory Rate",
            f"{len(resp_out)} of {len(resp)} respiratory-rate readings were outside "
            f"{T['resp_low']}–{T['resp_high']} breaths/min.",
            flagged_span(resp_out),
            "Review respiratory-rate readings.",
        )

    # Stress: patient-specific baseline only (scale is not defined in the data)
    stress_trend = trends.get("stress_level")
    # (both halves need >= AI_INSIGHT_MIN_PATTERN_READINGS readings)
    if (
        stress_trend
        and stress_trend["kind"] == "increase"
        and min(stress_trend["earlier_n"], stress_trend["later_n"]) >= MINP
    ):
        add(
            "stress_up", "Elevated Stress Pattern", "Stress",
            f"Average stress level was higher later in the period "
            f"({_ai_txt(stress_trend['later_avg'])} vs "
            f"{_ai_txt(stress_trend['earlier_avg'])} earlier), compared with this "
            "patient's own earlier readings. The stress scale is not defined in the "
            "data, so no fixed threshold is applied.",
            period_text,
            "Review stress trend.",
        )

    # HRV: informational change only, individual baseline
    hrv_trend = trends.get("heart_rate_variability")
    if hrv_trend and hrv_trend["kind"] in ("increase", "decrease"):
        direction = "higher" if hrv_trend["kind"] == "increase" else "lower"
        add(
            "hrv_change", "HRV Change", "HRV",
            f"Average HRV was {direction} later in the period "
            f"({_ai_txt(hrv_trend['later_avg'])} vs "
            f"{_ai_txt(hrv_trend['earlier_avg'])} earlier). "
            "Compared with this patient's own earlier readings only.",
            period_text,
            "Review HRV trend.",
            attention=False,
        )

    # ---------------- attention required ------------------------------
    attention = [
        {
            "metric": p["metric"],
            "observed": p["description"],
            "period": p["period"],
            "reason": "Requires clinical review",
        }
        for p in patterns
        if p["attention"]
    ]

    if attention:
        follow_up.append("Consider follow-up assessment at your clinical discretion.")

    if not sufficient:
        message = "Insufficient health data for a reliable insight."
    elif not attention:
        message = (
            "No significant patterns requiring attention were detected "
            "in the selected data."
        )
    else:
        message = None

    return {
        "sufficient": sufficient,
        "message": message,
        "analyzed_metrics": analyzed,
        "observations": observations,
        "stats": stats,
        "patterns": patterns,
        "attention": attention,
        "follow_up": follow_up,
    }


# ==========================================================
# DOCTOR PORTAL — AI HEALTH INSIGHTS  (PAGE)
# ==========================================================
@pages_bp.route("/doctor-ai-health-insights")
def doctor_ai_health_insights():

    from sqlalchemy.orm import joinedload

    user, doctor = _ai_get_current_doctor()

    if not doctor:
        return redirect(url_for("pages.login"))

    # Only this doctor's active patients (single query, user joined)
    patients = (
        Patient.query
        .options(joinedload(Patient.user))
        .filter_by(assigned_doctor_id=doctor.id, status="active")
        .all()
    )

    patient_options = []
    for p in patients:
        name = None
        if p.user:
            name = f"{p.user.first_name or ''} {p.user.last_name or ''}".strip() or None
        patient_options.append({
            "id": p.id,
            "name": name,
            "code": p.patient_code,
        })

    patient_options.sort(key=lambda x: (x["name"] or "").lower())

    # Optional ?patient_id= preselect - honoured only if assigned to this doctor
    selected_patient_id = request.args.get("patient_id")
    if selected_patient_id not in {p["id"] for p in patient_options}:
        selected_patient_id = None

    # Summary cards: each patient is counted once, using their latest reading
    readings = (
        db.session.query(
            HealthData.patient_id,
            HealthData.heart_rate,
            HealthData.spo2,
            HealthData.body_temperature,
            HealthData.blood_pressure_systolic,
        )
        .join(Patient, HealthData.patient_id == Patient.id)
        .filter(
            Patient.assigned_doctor_id == doctor.id,
            Patient.status == "active"
        )
        .order_by(HealthData.recorded_at.desc())
        .all()
    )

    latest_readings = {}
    for r in readings:
        latest_readings.setdefault(r.patient_id, r)

    healthy_count = warning_count = critical_count = 0

    for r in latest_readings.values():
        hr, spo2 = r.heart_rate, r.spo2
        if _is_critical_reading(r):
            critical_count += 1
        elif _is_warning_reading(r):
            warning_count += 1
        elif hr is not None and spo2 is not None:
            healthy_count += 1

    return render_template(
        "doctor/doctor_ai_insights.html",
        total_patients=len(latest_readings),
        healthy_count=healthy_count,
        warning_count=warning_count,
        critical_count=critical_count,
        user=user,
        doctor=doctor,
        patient_options=patient_options,
        selected_patient_id=selected_patient_id
    )


# ==========================================================
# DOCTOR PORTAL — AI HEALTH INSIGHTS  (JSON DATA)
# ==========================================================
@pages_bp.route("/doctor-ai-health-insights/data")
def doctor_ai_health_insights_data():

    from sqlalchemy.orm import joinedload

    user, doctor = _ai_get_current_doctor()

    if not doctor:
        return jsonify({
            "success": False,
            "message": "Please log in as a doctor to continue."
        }), 401

    patient_id = (request.args.get("patient_id") or "").strip()

    if not patient_id:
        return jsonify({
            "success": False,
            "message": "Select a patient to view health insights."
        }), 400

    # Never trust the raw patient_id: it must belong to the logged-in doctor.
    # Unknown and not-assigned ids get the same response.
    patient = (
        Patient.query
        .options(joinedload(Patient.user))
        .filter_by(
            id=patient_id,
            assigned_doctor_id=doctor.id,
            status="active"
        )
        .first()
    )

    if not patient:
        return jsonify({
            "success": False,
            "message": "Patient not found."
        }), 404

    key, label, start, end_exclusive, display_end, error = _ai_resolve_period(request.args)

    if error:
        return jsonify({"success": False, "message": error}), 400

    try:
        columns = [HealthData.recorded_at] + [
            getattr(HealthData, c) for c in AI_INSIGHT_COLUMNS
        ]

        # Rows inside the selected period, oldest first
        period_query = (
            db.session.query(*columns)
            .filter(
                HealthData.patient_id == patient.id,
                HealthData.recorded_at >= start
            )
        )
        if end_exclusive is not None:
            period_query = period_query.filter(HealthData.recorded_at < end_exclusive)

        rows = period_query.order_by(HealthData.recorded_at.asc()).all()

        # Newest rows overall, for the "current health" cards
        latest_rows = (
            db.session.query(*columns)
            .filter(
                HealthData.patient_id == patient.id,
                HealthData.recorded_at.isnot(None)
            )
            .order_by(HealthData.recorded_at.desc())
            .limit(AI_INSIGHT_LATEST_LOOKBACK)
            .all()
        )

        # Stored AIInsight records for this patient (read only)
        insight_rows = (
            AIInsight.query
            .filter_by(patient_id=patient.id)
            .order_by(AIInsight.created_at.desc())
            .limit(AI_INSIGHT_HISTORY_LIMIT + 1)
            .all()
        )

        # ---------------- latest readings ----------------
        latest = {}
        for attr in AI_INSIGHT_COLUMNS:
            if attr in ("blood_pressure_systolic", "blood_pressure_diastolic"):
                continue
            latest[attr] = None
            for r in latest_rows:
                value = getattr(r, attr)
                if value is not None:
                    latest[attr] = {
                        "value": value,
                        "recorded_at": _ai_fmt_dt(r.recorded_at)
                    }
                    break

        latest["blood_pressure"] = None
        for r in latest_rows:
            if (
                r.blood_pressure_systolic is not None
                and r.blood_pressure_diastolic is not None
            ):
                latest["blood_pressure"] = {
                    "systolic": r.blood_pressure_systolic,
                    "diastolic": r.blood_pressure_diastolic,
                    "recorded_at": _ai_fmt_dt(r.recorded_at)
                }
                break

        # ---------------- trend series ----------------
        span_days = (
            (rows[-1].recorded_at - rows[0].recorded_at).days if rows else 0
        )

        trends = {
            "heart_rate": _ai_build_series(rows, ["heart_rate"], ["Heart Rate"], span_days),
            "spo2": _ai_build_series(rows, ["spo2"], ["SpO₂"], span_days),
            "blood_pressure": _ai_build_series(
                rows,
                ["blood_pressure_systolic", "blood_pressure_diastolic"],
                ["Systolic", "Diastolic"],
                span_days
            ),
            "sleep_hours": _ai_build_series(rows, ["sleep_hours"], ["Sleep"], span_days),
            "stress_level": _ai_build_series(rows, ["stress_level"], ["Stress"], span_days),
        }

        # ---------------- period text + analysis ----------------
        period_text = f"{_ai_fmt_dt(start)} – {_ai_fmt_dt(display_end)}"
        if key == "custom":
            period_text = (
                f"{start.strftime('%d %b %Y')} – {display_end.strftime('%d %b %Y')}"
            )

        analysis = _ai_analyze_health_data(rows, period_text) if rows else None

        # ---------------- insight history ----------------
        insights = [
            {
                "created_at": _ai_fmt_dt(i.created_at),
                "insight_type": i.insight_type,
                "risk_level": i.risk_level,
                "title": i.title,
                "description": i.description,
                "recommendation": i.recommendation,
                "confidence_score": (
                    float(i.confidence_score) if i.confidence_score is not None else None
                ),
            }
            for i in insight_rows[:AI_INSIGHT_HISTORY_LIMIT]
        ]

        # ---------------- patient summary ----------------
        p_user = patient.user
        name = None
        gender = None
        age = None
        if p_user:
            name = f"{p_user.first_name or ''} {p_user.last_name or ''}".strip() or None
            gender = p_user.gender or None
            age = _ai_age(p_user.date_of_birth)

        return jsonify({
            "success": True,
            "patient": {
                "id": patient.id,
                "name": name,
                "code": patient.patient_code,
                "age": age,
                "gender": gender,
                "blood_group": patient.blood_group or None,
            },
            "period": {
                "key": key,
                "label": label,
                "text": period_text,
            },
            "has_any_data": len(latest_rows) > 0,
            "record_count": len(rows),
            "latest_recorded_at": (
                _ai_fmt_dt(latest_rows[0].recorded_at) if latest_rows else None
            ),
            "latest": latest,
            "trends": trends,
            "analysis": analysis,
            "insights": insights,
            "insights_has_more": len(insight_rows) > AI_INSIGHT_HISTORY_LIMIT,
        })

    except Exception:
        import logging
        logging.getLogger(__name__).exception("Doctor AI Health Insights failed")
        db.session.rollback()
        return jsonify({
            "success": False,
            "message": "Unable to load health insights right now. Please try again."
        }), 500
# ==========================================================
# DOCTOR PORTAL    GLOBAL SEARCH
#
# Searches only the data this doctor is already authorized to see.
# Each category mirrors the exact authorization filter used by that
# category's own existing list route, so this never grants broader
# access than the pages it links to already allow:
#   - Patients          -> Patient.assigned_doctor_id == doctor.id (active)
#   - Appointments       -> Appointment.doctor_id == doctor.id
#   - Prescriptions      -> Prescription.doctor_id == doctor.id
#                           AND Patient.assigned_doctor_id == doctor.id
#   - Health Ring        -> Patient.assigned_doctor_id == doctor.id
#   - Emergency Alerts   -> Patient.assigned_doctor_id == doctor.id
#   - Reports            -> Patient.assigned_doctor_id == doctor.id
#   - Notifications      -> Notification.user_id == session["user"]["id"]
#   - AI Insights        -> Patient.assigned_doctor_id == doctor.id
#
# Response shape: {"results": [{category, title, subtitle, url, icon}, ...]}
# Navigation results are NOT included here    they're matched entirely
# client-side against the sidebar links already rendered on the page.
# ==========================================================
@pages_bp.route("/doctor-global-search")
def doctor_global_search():

    if "user" not in session:
        return jsonify({"results": []}), 401

    if session["user"]["role"] != "doctor":
        return jsonify({"results": []}), 403

    user = User.query.get(session["user"]["id"])

    if not user:
        return jsonify({"results": []}), 401

    doctor = Doctor.query.filter_by(user_id=user.id).first()

    if not doctor:
        return jsonify({"results": []}), 403

    q = (request.args.get("q") or "").strip()

    if len(q) < 2:
        return jsonify({"results": []})

    like = f"%{q}%"
    full_name = func.concat(User.first_name, " ", User.last_name)
    PER_CATEGORY_LIMIT = 5

    results = []

    def patient_label(patient_user, patient_code):
        return f"{patient_user.first_name} {patient_user.last_name}".title(), (patient_code or "-")

    # ------------------------------------------------------
    # PATIENTS
    # ------------------------------------------------------
    patients = (
        Patient.query
        .join(User, Patient.user_id == User.id)
        .filter(
            Patient.assigned_doctor_id == doctor.id,
            Patient.status == "active",
            db.or_(
                User.first_name.ilike(like),
                User.last_name.ilike(like),
                full_name.ilike(like),
                Patient.patient_code.ilike(like)
            )
        )
        .order_by(User.first_name.asc())
        .limit(PER_CATEGORY_LIMIT)
        .all()
    )

    for p in patients:
        name, code = patient_label(p.user, p.patient_code)
        results.append({
            "category": "Patients",
            "title": name,
            "subtitle": code,
            "url": url_for("pages.doctor_my_patients") + f"#patient-row-{p.id}",
            "icon": "fa-solid fa-hospital-user"
        })

    # ------------------------------------------------------
    # APPOINTMENTS
    # ------------------------------------------------------
    appointments = (
        Appointment.query
        .join(Patient, Appointment.patient_id == Patient.id)
        .join(User, Patient.user_id == User.id)
        .filter(
            Appointment.doctor_id == doctor.id,
            db.or_(
                Appointment.id.ilike(like),
                User.first_name.ilike(like),
                User.last_name.ilike(like),
                full_name.ilike(like),
                Patient.patient_code.ilike(like),
                Appointment.status.cast(db.String).ilike(like),
                Appointment.appointment_type.cast(db.String).ilike(like),
                Appointment.reason.ilike(like)
            )
        )
        .order_by(Appointment.appointment_date.desc())
        .limit(PER_CATEGORY_LIMIT)
        .all()
    )

    for a in appointments:
        name, code = patient_label(a.patient.user, a.patient.patient_code)
        when = a.appointment_date.strftime("%d %b %Y") if a.appointment_date else "-"
        results.append({
            "category": "Appointments",
            "title": name,
            "subtitle": f"{code} · {when} · {(str(a.status) if a.status else '-').title()}",
            "url": url_for("appointment.doctor_appointment_list"),
            "icon": "fa-solid fa-calendar-check"
        })

    # ------------------------------------------------------
    # PRESCRIPTIONS  (medicine name matched via PrescriptionMedicine,
    # not just the legacy Prescription.medicines text field)
    # ------------------------------------------------------
    prescriptions_query = (
        Prescription.query
        .join(Patient, Prescription.patient_id == Patient.id)
        .join(User, Patient.user_id == User.id)
        .outerjoin(
            PrescriptionMedicine,
            PrescriptionMedicine.prescription_id == Prescription.id
        )
        .filter(
            Prescription.doctor_id == doctor.id,
            Patient.assigned_doctor_id == doctor.id,
            db.or_(
                Prescription.id.ilike(like),
                User.first_name.ilike(like),
                User.last_name.ilike(like),
                full_name.ilike(like),
                Patient.patient_code.ilike(like),
                Prescription.diagnosis.ilike(like),
                Prescription.status.cast(db.String).ilike(like),
                Prescription.medicines.ilike(like),
                PrescriptionMedicine.medicine_name.ilike(like)
            )
        )
        .order_by(Prescription.prescribed_date.desc())
        .limit(20)
        .all()
    )

    seen_rx_ids = set()
    rx_count = 0
    for rx in prescriptions_query:
        if rx.id in seen_rx_ids or rx_count >= PER_CATEGORY_LIMIT:
            continue
        seen_rx_ids.add(rx.id)
        rx_count += 1

        medicine_names = [m.medicine_name for m in rx.medicine_items if m.medicine_name]
        medicine_summary = ", ".join(medicine_names) if medicine_names else (rx.medicines or "-")

        name, code = patient_label(rx.patient.user, rx.patient.patient_code)
        results.append({
            "category": "Prescriptions",
            "title": name,
            "subtitle": f"{medicine_summary} · {(str(rx.status) if rx.status else '-').title()}",
            "url": url_for("prescription.doctor_prescription_list"),
            "icon": "fa-solid fa-prescription"
        })

    # ------------------------------------------------------
    # HEALTH RING
    # ------------------------------------------------------
    rings = (
        HealthRing.query
        .join(Patient, HealthRing.patient_id == Patient.id)
        .join(User, Patient.user_id == User.id)
        .filter(
            Patient.assigned_doctor_id == doctor.id,
            db.or_(
                HealthRing.ring_serial_number.ilike(like),
                HealthRing.model.ilike(like),
                HealthRing.firmware_version.ilike(like),
                HealthRing.mac_address.ilike(like),
                User.first_name.ilike(like),
                User.last_name.ilike(like),
                full_name.ilike(like),
                Patient.patient_code.ilike(like)
            )
        )
        .limit(PER_CATEGORY_LIMIT)
        .all()
    )

    for ring in rings:
        name, code = patient_label(ring.patient.user, ring.patient.patient_code)
        results.append({
            "category": "Health Ring",
            "title": ring.ring_serial_number or name,
            "subtitle": f"{name} · {code}",
            "url": url_for("health_ring.doctor_health_ring_list"),
            "icon": "fa-solid fa-circle-dot"
        })

    # ------------------------------------------------------
    # EMERGENCY ALERTS
    # ------------------------------------------------------
    alerts = (
        EmergencyAlert.query
        .join(Patient, EmergencyAlert.patient_id == Patient.id)
        .join(User, Patient.user_id == User.id)
        .filter(
            Patient.assigned_doctor_id == doctor.id,
            db.or_(
                EmergencyAlert.id.ilike(like),
                EmergencyAlert.alert_type.ilike(like),
                EmergencyAlert.severity.cast(db.String).ilike(like),
                EmergencyAlert.message.ilike(like),
                EmergencyAlert.status.cast(db.String).ilike(like),
                User.first_name.ilike(like),
                User.last_name.ilike(like),
                full_name.ilike(like),
                Patient.patient_code.ilike(like)
            )
        )
        .order_by(EmergencyAlert.created_at.desc())
        .limit(PER_CATEGORY_LIMIT)
        .all()
    )

    for alert in alerts:
        name, code = patient_label(alert.patient.user, alert.patient.patient_code)
        results.append({
            "category": "Emergency Alerts",
            "title": f"{name} — {(alert.alert_type or 'Alert').title()}",
            "subtitle": f"{(str(alert.severity) if alert.severity else '-').title()} · {(str(alert.status) if alert.status else '-').title()}",
            "url": url_for("emergency_alert.doctor_emergency_alert_list"),
            "icon": "fa-solid fa-triangle-exclamation"
        })

    # ------------------------------------------------------
    # REPORTS
    # ------------------------------------------------------
    reports = (
        Report.query
        .join(Patient, Report.patient_id == Patient.id)
        .join(User, Patient.user_id == User.id)
        .filter(
            Patient.assigned_doctor_id == doctor.id,
            db.or_(
                Report.id.ilike(like),
                Report.report_title.ilike(like),
                Report.report_type.cast(db.String).ilike(like),
                Report.notes.ilike(like),
                User.first_name.ilike(like),
                User.last_name.ilike(like),
                full_name.ilike(like),
                Patient.patient_code.ilike(like)
            )
        )
        .order_by(Report.generated_at.desc())
        .limit(PER_CATEGORY_LIMIT)
        .all()
    )

    for r in reports:
        name, code = patient_label(r.patient.user, r.patient.patient_code)
        results.append({
            "category": "Reports",
            "title": r.report_title or (str(r.report_type) if r.report_type else "Report").title(),
            "subtitle": f"{name} · {code}",
            "url": url_for("report.doctor_report_list"),
            "icon": "fa-solid fa-file-medical"
        })

    # ------------------------------------------------------
    # NOTIFICATIONS    scoped to the logged-in doctor's own user id,
    # never another user's notifications.
    # ------------------------------------------------------
    notif_filters = [
        Notification.id.ilike(like),
        Notification.title.ilike(like),
        Notification.message.ilike(like),
        Notification.notification_type.cast(db.String).ilike(like)
    ]
    if q.lower() == "unread":
        notif_filters.append(Notification.is_read == False)  # noqa: E712
    elif q.lower() == "read":
        notif_filters.append(Notification.is_read == True)  # noqa: E712

    notifications = (
        Notification.query
        .filter(
            Notification.user_id == session["user"]["id"],
            db.or_(*notif_filters)
        )
        .order_by(Notification.created_at.desc())
        .limit(PER_CATEGORY_LIMIT)
        .all()
    )

    for n in notifications:
        results.append({
            "category": "Notifications",
            "title": n.title or "Notification",
            "subtitle": (n.message or "")[:80],
            "url": url_for("notification.doctor_notification_list"),
            "icon": "fa-solid fa-bell"
        })

    # ------------------------------------------------------
    # AI INSIGHTS
    # ------------------------------------------------------
    insights = (
        AIInsight.query
        .join(Patient, AIInsight.patient_id == Patient.id)
        .join(User, Patient.user_id == User.id)
        .filter(
            Patient.assigned_doctor_id == doctor.id,
            db.or_(
                AIInsight.title.ilike(like),
                AIInsight.description.ilike(like),
                AIInsight.recommendation.ilike(like),
                AIInsight.risk_level.cast(db.String).ilike(like),
                User.first_name.ilike(like),
                User.last_name.ilike(like),
                full_name.ilike(like),
                Patient.patient_code.ilike(like)
            )
        )
        .order_by(AIInsight.created_at.desc())
        .limit(PER_CATEGORY_LIMIT)
        .all()
    )

    for insight in insights:
        name, code = patient_label(insight.patient.user, insight.patient.patient_code)
        results.append({
            "category": "AI Insights",
            "title": insight.title or "AI Insight",
            "subtitle": f"{name} · {(str(insight.risk_level) if insight.risk_level else '-').title()} risk",
            "url": url_for("ai_insight.ai_insight_list"),
            "icon": "fa-solid fa-brain"
        })

    return jsonify({"results": results})


# ==========================================================
# ADMIN & SUPER ADMIN GLOBAL SEARCH
# ==========================================================
@pages_bp.route("/admin-global-search")
def admin_global_search():
    if "user" not in session:
        return jsonify({"results": []}), 401

    role = session.get("role") or session["user"].get("role")
    if role not in ("admin", "super_admin"):
        return jsonify({"results": []}), 403

    scope = get_hospital_scope()
    if scope.is_admin and scope.unassigned:
        return jsonify({"results": []})

    q = (request.args.get("q") or "").strip()
    if len(q) < 2:
        return jsonify({"results": []})

    like = f"%{q}%"
    full_name = func.concat(User.first_name, " ", User.last_name)
    PER_CATEGORY_LIMIT = 5
    results = []

    # 1. PATIENTS
    patients_q = (
        Patient.query
        .join(User, Patient.user_id == User.id)
        .filter(
            db.or_(
                User.first_name.ilike(like),
                User.last_name.ilike(like),
                full_name.ilike(like),
                Patient.patient_code.ilike(like),
                User.email.ilike(like),
                User.mobile.ilike(like)
            )
        )
    )
    patients = (
        scope.filter_patients(patients_q)
        .order_by(User.first_name.asc())
        .limit(PER_CATEGORY_LIMIT)
        .all()
    )
    for p in patients:
        p_name = f"{p.user.first_name} {p.user.last_name}".title() if p.user else "Patient"
        results.append({
            "category": "Patients",
            "title": p_name,
            "subtitle": f"{p.patient_code or '-'} · {(p.status or '-').title()}",
            "url": url_for("patient.patient_list"),
            "icon": "fa-solid fa-hospital-user"
        })

    # 2. DOCTORS
    doctors_q = (
        Doctor.query
        .join(User, Doctor.user_id == User.id)
        .filter(
            db.or_(
                User.first_name.ilike(like),
                User.last_name.ilike(like),
                full_name.ilike(like),
                Doctor.doctor_code.ilike(like),
                Doctor.specialization.ilike(like)
            )
        )
    )
    doctors = (
        scope.filter_doctors(doctors_q)
        .order_by(User.first_name.asc())
        .limit(PER_CATEGORY_LIMIT)
        .all()
    )
    for d in doctors:
        d_name = f"Dr. {d.user.first_name} {d.user.last_name}".title() if d.user else "Doctor"
        sub = d.specialization or d.doctor_code or "Doctor"
        results.append({
            "category": "Doctors",
            "title": d_name,
            "subtitle": f"{d.doctor_code or '-'} · {sub.title()}",
            "url": url_for("doctor.doctor_list"),
            "icon": "fa-solid fa-user-doctor"
        })

    # 3. HOSPITALS
    hospitals_q = (
        Hospital.query
        .filter(
            db.or_(
                Hospital.hospital_name.ilike(like),
                Hospital.hospital_code.ilike(like),
                Hospital.city.ilike(like),
                Hospital.state.ilike(like),
                Hospital.email.ilike(like),
                Hospital.phone.ilike(like)
            )
        )
    )
    hospitals = (
        scope.filter_hospitals(hospitals_q)
        .order_by(Hospital.hospital_name.asc())
        .limit(PER_CATEGORY_LIMIT)
        .all()
    )
    for h in hospitals:
        results.append({
            "category": "Hospitals",
            "title": h.hospital_name or "Hospital",
            "subtitle": f"{h.hospital_code or '-'} · {(h.city or h.state or '-').title()}",
            "url": url_for("hospital.hospital_list"),
            "icon": "fa-solid fa-hospital"
        })

    # 4. HEALTH RINGS
    rings_q = (
        HealthRing.query
        .join(Patient, HealthRing.patient_id == Patient.id)
        .join(User, Patient.user_id == User.id)
        .filter(
            db.or_(
                HealthRing.ring_serial_number.ilike(like),
                HealthRing.model.ilike(like),
                HealthRing.mac_address.ilike(like),
                User.first_name.ilike(like),
                User.last_name.ilike(like),
                full_name.ilike(like),
                Patient.patient_code.ilike(like)
            )
        )
    )
    rings = (
        scope.filter_rings(rings_q)
        .limit(PER_CATEGORY_LIMIT)
        .all()
    )
    for ring in rings:
        r_p_name = f"{ring.patient.user.first_name} {ring.patient.user.last_name}".title() if ring.patient and ring.patient.user else "-"
        results.append({
            "category": "Health Ring",
            "title": ring.ring_serial_number or "Ring",
            "subtitle": f"{r_p_name} · {ring.model or '-'}",
            "url": url_for("health_ring.ring_list"),
            "icon": "fa-solid fa-circle-dot"
        })

    # 5. APPOINTMENTS
    appointments_q = (
        Appointment.query
        .join(Patient, Appointment.patient_id == Patient.id)
        .join(User, Patient.user_id == User.id)
        .filter(
            db.or_(
                Appointment.id.ilike(like),
                User.first_name.ilike(like),
                User.last_name.ilike(like),
                full_name.ilike(like),
                Patient.patient_code.ilike(like),
                Appointment.status.cast(db.String).ilike(like),
                Appointment.appointment_type.cast(db.String).ilike(like),
                Appointment.reason.ilike(like)
            )
        )
    )
    appointments = (
        scope.filter_appointments(appointments_q)
        .order_by(Appointment.appointment_date.desc())
        .limit(PER_CATEGORY_LIMIT)
        .all()
    )
    for a in appointments:
        a_p_name = f"{a.patient.user.first_name} {a.patient.user.last_name}".title() if a.patient and a.patient.user else "-"
        when = a.appointment_date.strftime("%d %b %Y") if a.appointment_date else "-"
        results.append({
            "category": "Appointments",
            "title": a_p_name,
            "subtitle": f"{when} · {(str(a.status) if a.status else '-').title()}",
            "url": url_for("appointment.appointment_list"),
            "icon": "fa-solid fa-calendar-check"
        })

    # 6. PRESCRIPTIONS
    prescriptions_q = (
        Prescription.query
        .join(Patient, Prescription.patient_id == Patient.id)
        .join(User, Patient.user_id == User.id)
        .outerjoin(PrescriptionMedicine, PrescriptionMedicine.prescription_id == Prescription.id)
        .filter(
            db.or_(
                Prescription.id.ilike(like),
                User.first_name.ilike(like),
                User.last_name.ilike(like),
                full_name.ilike(like),
                Patient.patient_code.ilike(like),
                Prescription.diagnosis.ilike(like),
                Prescription.status.cast(db.String).ilike(like),
                Prescription.medicines.ilike(like),
                PrescriptionMedicine.medicine_name.ilike(like)
            )
        )
    )
    if scope.is_admin:
        prescriptions_q = prescriptions_q.filter(Prescription.patient_id.in_(scope.patient_ids))
    prescriptions = (
        prescriptions_q
        .order_by(Prescription.prescribed_date.desc())
        .limit(20)
        .all()
    )
    seen_rx = set()
    rx_c = 0
    for rx in prescriptions:
        if rx.id in seen_rx or rx_c >= PER_CATEGORY_LIMIT:
            continue
        seen_rx.add(rx.id)
        rx_c += 1
        rx_p_name = f"{rx.patient.user.first_name} {rx.patient.user.last_name}".title() if rx.patient and rx.patient.user else "-"
        med_summary = rx.diagnosis or rx.medicines or "-"
        results.append({
            "category": "Prescriptions",
            "title": rx_p_name,
            "subtitle": f"{med_summary} · {(str(rx.status) if rx.status else '-').title()}",
            "url": url_for("prescription.prescription_list"),
            "icon": "fa-solid fa-prescription"
        })

    # 7. REPORTS
    reports_q = (
        Report.query
        .join(Patient, Report.patient_id == Patient.id)
        .join(User, Patient.user_id == User.id)
        .filter(
            db.or_(
                Report.id.ilike(like),
                Report.report_title.ilike(like),
                Report.report_type.cast(db.String).ilike(like),
                Report.notes.ilike(like),
                User.first_name.ilike(like),
                User.last_name.ilike(like),
                full_name.ilike(like),
                Patient.patient_code.ilike(like)
            )
        )
    )
    reports = (
        scope.filter_reports(reports_q)
        .order_by(Report.generated_at.desc())
        .limit(PER_CATEGORY_LIMIT)
        .all()
    )
    for r in reports:
        r_p_name = f"{r.patient.user.first_name} {r.patient.user.last_name}".title() if r.patient and r.patient.user else "-"
        results.append({
            "category": "Reports",
            "title": r.report_title or (str(r.report_type) if r.report_type else "Report").title(),
            "subtitle": f"{r_p_name} · {r.patient.patient_code or '-' if r.patient else '-'}",
            "url": url_for("report.report_list"),
            "icon": "fa-solid fa-file-medical"
        })

    # 8. EMERGENCY ALERTS
    alerts_q = (
        EmergencyAlert.query
        .join(Patient, EmergencyAlert.patient_id == Patient.id)
        .join(User, Patient.user_id == User.id)
        .filter(
            db.or_(
                EmergencyAlert.id.ilike(like),
                EmergencyAlert.alert_type.ilike(like),
                EmergencyAlert.severity.cast(db.String).ilike(like),
                EmergencyAlert.message.ilike(like),
                EmergencyAlert.status.cast(db.String).ilike(like),
                User.first_name.ilike(like),
                User.last_name.ilike(like),
                full_name.ilike(like),
                Patient.patient_code.ilike(like)
            )
        )
    )
    alerts = (
        scope.filter_alerts(alerts_q)
        .order_by(EmergencyAlert.created_at.desc())
        .limit(PER_CATEGORY_LIMIT)
        .all()
    )
    for ea in alerts:
        ea_p_name = f"{ea.patient.user.first_name} {ea.patient.user.last_name}".title() if ea.patient and ea.patient.user else "-"
        results.append({
            "category": "Emergency Alerts",
            "title": f"{ea_p_name} — {(ea.alert_type or 'Alert').title()}",
            "subtitle": f"{(str(ea.severity) if ea.severity else '-').title()} · {(str(ea.status) if ea.status else '-').title()}",
            "url": url_for("emergency_alert.emergency_list"),
            "icon": "fa-solid fa-triangle-exclamation"
        })

    # 9. AI INSIGHTS
    insights_q = (
        AIInsight.query
        .join(Patient, AIInsight.patient_id == Patient.id)
        .join(User, Patient.user_id == User.id)
        .filter(
            db.or_(
                AIInsight.title.ilike(like),
                AIInsight.description.ilike(like),
                AIInsight.recommendation.ilike(like),
                AIInsight.risk_level.cast(db.String).ilike(like),
                User.first_name.ilike(like),
                User.last_name.ilike(like),
                full_name.ilike(like),
                Patient.patient_code.ilike(like)
            )
        )
    )
    insights = (
        scope.filter_insights(insights_q)
        .order_by(AIInsight.created_at.desc())
        .limit(PER_CATEGORY_LIMIT)
        .all()
    )
    for ins in insights:
        ins_p_name = f"{ins.patient.user.first_name} {ins.patient.user.last_name}".title() if ins.patient and ins.patient.user else "-"
        results.append({
            "category": "AI Insights",
            "title": ins.title or "AI Insight",
            "subtitle": f"{ins_p_name} · {(str(ins.risk_level) if ins.risk_level else '-').title()} risk",
            "url": url_for("ai_insight.ai_insight_list"),
            "icon": "fa-solid fa-brain"
        })

    return jsonify({"results": results})


# ==========================================================
# PATIENT GLOBAL SEARCH
# ==========================================================
# Patient Portal sections reachable from the topbar search:
# (title, endpoint, icon, extra words that should find the section)
PATIENT_SEARCH_PAGES = (
    ("Dashboard", "pages.patient_dashboard", "fa-solid fa-gauge",
     "overview home daily summary"),
    ("My Health", "pages.my_health", "fa-solid fa-heart-pulse",
     "health record bmi blood group allergies medical history vitals download"),
    ("Health Ring", "pages.health_ring", "fa-solid fa-ring",
     "device band battery firmware warranty purchase sync connection"),
    ("Health Trends", "pages.health_trends", "fa-solid fa-chart-line",
     "charts readings heart rate spo2 oxygen temperature blood pressure sleep steps stress"),
    ("Appointments", "pages.patient_appointments", "fa-solid fa-calendar-check",
     "book visit doctor schedule"),
    ("Medical Reports", "pages.medical_reports", "fa-solid fa-file-medical",
     "report scan blood test lab"),
    ("Prescriptions", "pages.prescriptions", "fa-solid fa-prescription",
     "medicine medication tablet dosage"),
    ("Emergency SOS", "pages.emergency_sos", "fa-solid fa-triangle-exclamation",
     "alert panic emergency contact"),
    ("AI Health Insights", "pages.ai_health_insights", "fa-solid fa-brain",
     "insight analysis risk recommendation"),
    ("Messages", "message.patient_messages", "fa-regular fa-comment-dots",
     "chat doctor conversation"),
    ("Notifications", "pages.notifications", "fa-regular fa-bell",
     "alerts unread"),
    ("My Profile", "pages.patient_my_profile", "fa-solid fa-user",
     "personal information account edit profile"),
    ("Settings", "pages.settings", "fa-solid fa-gear",
     "preferences password theme timezone notification privacy sync interval"),
)


@pages_bp.route("/patient-global-search")
def patient_global_search():
    user, patient = get_current_patient()
    if not patient:
        return jsonify({"results": []}), 401

    q = (request.args.get("q") or "").strip()
    if len(q) < 2:
        return jsonify({"results": []})

    like = f"%{q}%"
    PER_CATEGORY_LIMIT = 5
    results = []

    # 0. PORTAL SECTIONS (jump straight to a page)
    needle = q.lower()
    for title, endpoint, icon, words in PATIENT_SEARCH_PAGES:
        if needle in f"{title} {words}".lower():
            results.append({
                "category": "Pages",
                "title": title,
                "subtitle": "Open this section",
                "url": url_for(endpoint),
                "icon": icon
            })
            if sum(1 for r in results if r["category"] == "Pages") >= 4:
                break

    # 0b. ASSIGNED DOCTOR
    assigned = patient.doctor
    if assigned and assigned.user:
        doctor_name = f"Dr. {assigned.user.first_name or ''} {assigned.user.last_name or ''}".strip()
        doctor_text = f"{doctor_name} {assigned.specialization or ''}".lower()
        if needle in doctor_text:
            results.append({
                "category": "Doctors",
                "title": doctor_name,
                "subtitle": assigned.specialization or "Your doctor",
                "url": url_for("message.patient_messages", chat=assigned.user_id),
                "icon": "fa-solid fa-user-doctor"
            })

    # 1. REPORTS
    try:
        reports = (
            Report.query
            .outerjoin(Doctor, Doctor.id == Report.doctor_id)
            .outerjoin(User, User.id == Doctor.user_id)
            .filter(
                Report.patient_id == patient.id,
                db.or_(
                    Report.id.ilike(like),
                    Report.report_title.ilike(like),
                    Report.report_type.cast(db.String).ilike(like),
                    Report.notes.ilike(like),
                    User.first_name.ilike(like),
                    User.last_name.ilike(like)
                )
            )
            .order_by(Report.generated_at.desc())
            .limit(PER_CATEGORY_LIMIT)
            .all()
        )
        for r in reports:
            when = r.generated_at.strftime("%d %b %Y") if r.generated_at else "-"
            results.append({
                "category": "Reports",
                "title": r.report_title or (str(r.report_type) if r.report_type else "Report").title(),
                "subtitle": f"{when} · {(str(r.report_type) if r.report_type else 'Medical').title()}",
                "url": url_for("pages.medical_reports", q=q),
                "icon": "fa-solid fa-file-medical"
            })
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Patient search: Reports failed")

    # 2. MEDICINES / PRESCRIPTIONS
    try:
        prescriptions = (
            Prescription.query
            .outerjoin(PrescriptionMedicine, PrescriptionMedicine.prescription_id == Prescription.id)
            .outerjoin(Doctor, Doctor.id == Prescription.doctor_id)
            .outerjoin(User, User.id == Doctor.user_id)
            .filter(
                Prescription.patient_id == patient.id,
                db.or_(
                    Prescription.id.ilike(like),
                    Prescription.diagnosis.ilike(like),
                    Prescription.status.cast(db.String).ilike(like),
                    Prescription.medicines.ilike(like),
                    PrescriptionMedicine.medicine_name.ilike(like),
                    User.first_name.ilike(like),
                    User.last_name.ilike(like)
                )
            )
            .order_by(Prescription.prescribed_date.desc())
            .limit(20)
            .all()
        )
        seen_rx = set()
        rx_c = 0
        for rx in prescriptions:
            if rx.id in seen_rx or rx_c >= PER_CATEGORY_LIMIT:
                continue
            seen_rx.add(rx.id)
            rx_c += 1
            medicine_names = [m.medicine_name for m in rx.medicine_items if m.medicine_name]
            med_summary = ", ".join(medicine_names) if medicine_names else (rx.medicines or rx.diagnosis or "Prescription")
            results.append({
                "category": "Prescriptions",
                "title": rx.diagnosis or "Prescription",
                "subtitle": f"{med_summary} · {(str(rx.status) if rx.status else '-').title()}",
                "url": url_for("pages.prescriptions", q=q),
                "icon": "fa-solid fa-prescription"
            })
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Patient search: Medicines / Prescriptions failed")

    # 3. APPOINTMENTS
    try:
        appointments = (
            Appointment.query
            .outerjoin(Doctor, Doctor.id == Appointment.doctor_id)
            .outerjoin(User, User.id == Doctor.user_id)
            .filter(
                Appointment.patient_id == patient.id,
                db.or_(
                    Appointment.id.ilike(like),
                    Appointment.status.cast(db.String).ilike(like),
                    Appointment.appointment_type.cast(db.String).ilike(like),
                    Appointment.reason.ilike(like),
                    User.first_name.ilike(like),
                    User.last_name.ilike(like)
                )
            )
            .order_by(Appointment.appointment_date.desc())
            .limit(PER_CATEGORY_LIMIT)
            .all()
        )
        for a in appointments:
            when = a.appointment_date.strftime("%d %b %Y") if a.appointment_date else "-"
            results.append({
                "category": "Appointments",
                "title": (a.reason or "Appointment").title(),
                "subtitle": f"{when} · {(str(a.status) if a.status else '-').title()} · {(str(a.appointment_type) if a.appointment_type else '-').title()}",
                "url": url_for("pages.patient_appointments", q=q),
                "icon": "fa-solid fa-calendar-check"
            })
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Patient search: Appointments failed")

    # 4. HEALTH RING / DATA
    try:
        rings = (
            HealthRing.query
            .filter(
                HealthRing.patient_id == patient.id,
                db.or_(
                    HealthRing.ring_serial_number.ilike(like),
                    HealthRing.model.ilike(like),
                    HealthRing.mac_address.ilike(like),
                    HealthRing.connection_status.cast(db.String).ilike(like)
                )
            )
            .limit(PER_CATEGORY_LIMIT)
            .all()
        )
        for ring in rings:
            results.append({
                "category": "Health Ring",
                "title": ring.ring_serial_number or "Health Ring",
                "subtitle": f"{ring.model or 'Ring'} · {(str(ring.connection_status) if ring.connection_status else '-').title()}",
                "url": url_for("pages.health_ring"),
                "icon": "fa-solid fa-circle-dot"
            })
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Patient search: Health Ring / Data failed")

    # 5. EMERGENCY ALERTS / SOS
    try:
        alerts = (
            EmergencyAlert.query
            .filter(
                EmergencyAlert.patient_id == patient.id,
                db.or_(
                    EmergencyAlert.id.ilike(like),
                    EmergencyAlert.alert_type.ilike(like),
                    EmergencyAlert.severity.cast(db.String).ilike(like),
                    EmergencyAlert.message.ilike(like),
                    EmergencyAlert.status.cast(db.String).ilike(like)
                )
            )
            .order_by(EmergencyAlert.created_at.desc())
            .limit(PER_CATEGORY_LIMIT)
            .all()
        )
        for ea in alerts:
            results.append({
                "category": "Emergency Alerts",
                "title": (ea.alert_type or "Emergency SOS").title(),
                "subtitle": f"{(str(ea.severity) if ea.severity else '-').title()} · {(str(ea.status) if ea.status else '-').title()}",
                "url": url_for("pages.emergency_sos"),
                "icon": "fa-solid fa-triangle-exclamation"
            })
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Patient search: Emergency Alerts / Sos failed")

    # 6. AI HEALTH INSIGHTS
    try:
        insights = (
            AIInsight.query
            .filter(
                AIInsight.patient_id == patient.id,
                db.or_(
                    AIInsight.title.ilike(like),
                    AIInsight.description.ilike(like),
                    AIInsight.recommendation.ilike(like),
                    AIInsight.risk_level.cast(db.String).ilike(like)
                )
            )
            .order_by(AIInsight.created_at.desc())
            .limit(PER_CATEGORY_LIMIT)
            .all()
        )
        for ins in insights:
            results.append({
                "category": "AI Insights",
                "title": ins.title or "Health Insight",
                "subtitle": f"{(str(ins.risk_level) if ins.risk_level else '-').title()} risk · {ins.description[:50] if ins.description else ''}",
                "url": url_for("pages.ai_health_insights"),
                "icon": "fa-solid fa-brain"
            })
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Patient search: Ai Health Insights failed")

    # 7. NOTIFICATIONS
    try:
        notifications = (
            Notification.query
            .filter(
                Notification.user_id == user.id,
                db.or_(
                    Notification.id.ilike(like),
                    Notification.title.ilike(like),
                    Notification.message.ilike(like),
                    Notification.notification_type.cast(db.String).ilike(like)
                )
            )
            .order_by(Notification.created_at.desc())
            .limit(PER_CATEGORY_LIMIT)
            .all()
        )
        for n in notifications:
            results.append({
                "category": "Notifications",
                "title": n.title or "Notification",
                "subtitle": (n.message or "")[:80],
                "url": url_for("pages.notifications"),
                "icon": "fa-solid fa-bell"
            })
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Patient search: Notifications failed")

    # real records first, portal section shortcuts last (stable sort)
    results.sort(key=lambda r: r["category"] == "Pages")

    return jsonify({"results": results})


# ==========================================================
# FAMILY GLOBAL SEARCH
# ==========================================================
@pages_bp.route("/family-global-search")
def family_global_search():
    if "user" not in session:
        return jsonify({"results": []}), 401

    if session["user"]["role"] != "family":
        return jsonify({"results": []}), 403

    user = User.query.get(session["user"]["id"])
    if not user:
        return jsonify({"results": []}), 401

    family_member = FamilyMember.query.filter_by(user_id=user.id).first()
    linked_patients = _family_linked_patients(family_member)
    patient_ids = [p.id for p in linked_patients]

    q = (request.args.get("q") or "").strip()
    if len(q) < 2:
        return jsonify({"results": []})

    like = f"%{q}%"
    PER_CATEGORY_LIMIT = 5
    results = []

    if patient_ids:
        # 1. REPORTS
        reports = (
            Report.query
            .filter(
                Report.patient_id.in_(patient_ids),
                db.or_(
                    Report.id.ilike(like),
                    Report.report_title.ilike(like),
                    Report.report_type.cast(db.String).ilike(like),
                    Report.notes.ilike(like)
                )
            )
            .order_by(Report.generated_at.desc())
            .limit(PER_CATEGORY_LIMIT)
            .all()
        )
        for r in reports:
            results.append({
                "category": "Reports",
                "title": r.report_title or "Medical Report",
                "subtitle": f"{r.patient.user.first_name if r.patient and r.patient.user else 'Patient'} · {(str(r.report_type) if r.report_type else 'Report').title()}",
                "url": url_for("pages.family_dashboard"),
                "icon": "fa-solid fa-file-medical"
            })

        # 2. APPOINTMENTS
        appointments = (
            Appointment.query
            .filter(
                Appointment.patient_id.in_(patient_ids),
                db.or_(
                    Appointment.id.ilike(like),
                    Appointment.status.cast(db.String).ilike(like),
                    Appointment.appointment_type.cast(db.String).ilike(like),
                    Appointment.reason.ilike(like)
                )
            )
            .order_by(Appointment.appointment_date.desc())
            .limit(PER_CATEGORY_LIMIT)
            .all()
        )
        for a in appointments:
            when = a.appointment_date.strftime("%d %b %Y") if a.appointment_date else "-"
            results.append({
                "category": "Appointments",
                "title": (a.reason or "Appointment").title(),
                "subtitle": f"{when} · {(str(a.status) if a.status else '-').title()}",
                "url": url_for("pages.family_dashboard"),
                "icon": "fa-solid fa-calendar-check"
            })

        # 3. PRESCRIPTIONS
        prescriptions = (
            Prescription.query
            .filter(
                Prescription.patient_id.in_(patient_ids),
                db.or_(
                    Prescription.id.ilike(like),
                    Prescription.diagnosis.ilike(like),
                    Prescription.medicines.ilike(like)
                )
            )
            .order_by(Prescription.prescribed_date.desc())
            .limit(PER_CATEGORY_LIMIT)
            .all()
        )
        for rx in prescriptions:
            results.append({
                "category": "Prescriptions",
                "title": rx.diagnosis or "Prescription",
                "subtitle": (rx.medicines or "-")[:80],
                "url": url_for("pages.family_dashboard"),
                "icon": "fa-solid fa-prescription"
            })

    # Notifications
    notifications = (
        Notification.query
        .filter(
            Notification.user_id == user.id,
            db.or_(
                Notification.id.ilike(like),
                Notification.title.ilike(like),
                Notification.message.ilike(like),
                Notification.notification_type.cast(db.String).ilike(like)
            )
        )
        .order_by(Notification.created_at.desc())
        .limit(PER_CATEGORY_LIMIT)
        .all()
    )
    for n in notifications:
        results.append({
            "category": "Notifications",
            "title": n.title or "Notification",
            "subtitle": (n.message or "")[:80],
            "url": url_for("pages.family_dashboard"),
            "icon": "fa-solid fa-bell"
        })

    return jsonify({"results": results})


# ==========================================================
# UNIFIED GLOBAL SEARCH (Role-Aware Dispatcher)
# ==========================================================
@pages_bp.route("/global-search")
def global_search():
    if "user" not in session:
        return jsonify({"results": []}), 401

    role = session.get("role") or session["user"].get("role")
    if role == "doctor":
        return doctor_global_search()
    elif role in ("admin", "super_admin"):
        return admin_global_search()
    elif role == "patient":
        return patient_global_search()
    elif role == "family":
        return family_global_search()
    else:
        return jsonify({"results": []})

def _family_linked_patients(family_member):
    """Patients this family member may see: links that are still active
    (a doctor / admin can switch a link off without deleting it)."""
    if not family_member:
        return []

    return [
        link.patient
        for link in family_member.patients
        if link.patient is not None and link.is_active is not False
    ]


#--------------- family dashboard route -------------

@pages_bp.route("/family-dashboard")
def family_dashboard():
    # 1. Validate family login
    if "user" not in session:
        return redirect(url_for("pages.login"))

    session_user = session["user"]

    if session_user.get("role") != "family":
        return redirect(url_for("pages.login"))

    user = db.session.get(User, session_user.get("id"))

    if not user:
        session.clear()
        return redirect(url_for("pages.login"))

    # 2. Load family profile
    family_member = FamilyMember.query.filter_by(
        user_id=user.id
    ).first()

    linked_patients = _family_linked_patients(family_member)

    # The dashboard shows one patient at a time (never a mix of patients).
    # ?patient_id=<id> picks which linked patient; an id that is not linked
    # to this family account is ignored and the first linked patient is used.
    requested_id = (request.args.get("patient_id") or "").strip()
    patient = next(
        (p for p in linked_patients if p.id == requested_id),
        linked_patients[0] if linked_patients else None
    )

    # 3. Initialize empty database-backed data
    latest_health = None
    appointments = []
    reports = []
    alerts = []
    insights = []
    health_ring = None
    latest_sync = None

    if patient:
        # Latest health reading
        latest_health = (
            HealthData.query
            .filter_by(patient_id=patient.id)
            .order_by(HealthData.recorded_at.desc())
            .first()
        )

        # Upcoming appointments only: from today (India time) onwards, and
        # today's visits only while their time has not passed yet.
        now_ist = _to_ist(datetime.utcnow())
        appointments = (
            Appointment.query
            .filter(
                Appointment.patient_id == patient.id,
                Appointment.status.in_(["pending", "scheduled"]),
                db.or_(
                    Appointment.appointment_date > now_ist.date(),
                    db.and_(
                        Appointment.appointment_date == now_ist.date(),
                        db.or_(
                            Appointment.appointment_time.is_(None),
                            Appointment.appointment_time >= now_ist.time()
                        )
                    )
                )
            )
            .order_by(
                Appointment.appointment_date.asc(),
                Appointment.appointment_time.asc()
            )
            .limit(5)
            .all()
        )

        # Respect the family member's report permission
        if family_member and family_member.can_view_reports:
            reports = (
                Report.query
                .filter_by(patient_id=patient.id)
                .order_by(Report.generated_at.desc())
                .limit(5)
                .all()
            )

        # Recent emergency alerts
        alerts = (
            EmergencyAlert.query
            .filter_by(patient_id=patient.id)
            .order_by(EmergencyAlert.created_at.desc())
            .limit(5)
            .all()
        )

        # Latest AI insights from the database
        insights = (
            AIInsight.query
            .filter_by(patient_id=patient.id)
            .order_by(AIInsight.created_at.desc())
            .limit(6)
            .all()
        )

        # Ring shown for the patient (same choice as the patient dashboard)
        health_ring = _patient_ring(patient)

        # Latest sync log for this patient's ring
        if health_ring:
            latest_sync = (
                RingSyncLog.query
                .filter_by(
                    ring_id=health_ring.id,
                    patient_id=patient.id
                )
                .order_by(RingSyncLog.created_at.desc())
                .first()
            )

    # 4. Family account's own notifications
    notifications = (
        Notification.query
        .filter_by(user_id=user.id)
        .order_by(Notification.created_at.desc())
        .limit(10)
        .all()
    )

    unread_count = Notification.query.filter_by(
        user_id=user.id,
        is_read=False
    ).count()

    # 5. Cards and charts: the SAME helper the patient's own dashboard uses,
    #    so the family sees exactly the numbers the patient sees.
    live = _dashboard_live_payload(patient, health_ring) if patient else None
    charts = (live or {}).get("charts", {})

    def _floats(values):
        return [float(v) if v is not None else None for v in values or []]

    chart_data = {
        # sleep: latest recorded night vs the daily goal (same as the
        # patient's own dashboard donut)
        "sleep_hours": charts.get("sleepHours") or 0,
        "sleep_goal": charts.get("sleepGoal") or 7,
        # heart rate / SpO2: latest readings that actually have the vital
        "hr_labels": charts.get("hrLabels", []),
        "heart_rate": _floats(charts.get("hr", [])),
        "spo2_labels": charts.get("spo2Labels", []),
        "spo2": _floats(charts.get("spo2", [])),
        # last 7 days
        "week_labels": charts.get("weekLabels", []),
        "steps": _floats(charts.get("steps", [])),
        "calories": _floats(charts.get("calories", [])),
        "stress": _floats(charts.get("stress", [])),
    }

    # 6. Patient overview / emergency card values (real stored data only)
    patient_age = None
    patient_hospital = None
    active_alert = None
    health_score = None
    risk_level = None
    risk_is_high = False

    if patient:
        dob = getattr(patient.user, "date_of_birth", None)
        if dob:
            today = _ist_today()
            patient_age = today.year - dob.year - (
                (today.month, today.day) < (dob.month, dob.day)
            )

        if patient.hospital_id:
            patient_hospital = db.session.get(Hospital, patient.hospital_id)
        if patient_hospital is None and patient.doctor:
            patient_hospital = patient.doctor.hospital

        # any open alert counts, not only the 5 most recent ones
        active_alert = (
            EmergencyAlert.query
            .filter(
                EmergencyAlert.patient_id == patient.id,
                db.or_(
                    EmergencyAlert.status.is_(None),
                    func.lower(EmergencyAlert.status).notin_(
                        _ALERT_CLOSED_STATUSES
                    )
                )
            )
            .order_by(EmergencyAlert.created_at.desc())
            .first()
        )

        health_score = _my_health_score(latest_health, bool(active_alert))

        # The stored AI insight may be old. An open alert or a critical
        # vital always overrides it, so the page never says "Low risk"
        # next to an emergency.
        if active_alert or (health_score and health_score["critical"]):
            risk_level = "High"
            risk_is_high = True
        elif insights and insights[0].risk_level:
            risk_level = (insights[0].risk_level or "").title()
            risk_is_high = (
                (insights[0].risk_level or "").lower() in ("high", "critical")
            )

    return render_template(
        "dashboard/family_dashboard.html",
        user=user,
        family_member=family_member,
        linked_patients=linked_patients,
        patient=patient,
        latest_health=latest_health,
        chart_data=chart_data,
        appointments=appointments,
        reports=reports,
        alerts=alerts,
        insights=insights,
        health_ring=health_ring,
        latest_sync=latest_sync,
        notifications=notifications,
        unread_count=unread_count,
        live=live,
        patient_age=patient_age,
        patient_hospital=patient_hospital,
        active_alert=active_alert,
        health_score=health_score,
        risk_level=risk_level,
        risk_is_high=risk_is_high,
        can_view_reports=bool(family_member and family_member.can_view_reports),
        active_page="family_dashboard"
    )

#---------------family notifications: mark all read (one request)----------------
@pages_bp.route("/family/notifications/mark-all-read", methods=["POST"])
def family_notifications_mark_all_read():
    session_user = session.get("user") or {}

    if session_user.get("role") != "family":
        return jsonify({"success": False, "message": "Family access required."}), 403

    user = db.session.get(User, session_user.get("id"))

    if not user:
        return jsonify({"success": False, "message": "User account not found."}), 401

    # only this account's own notifications
    updated = (
        Notification.query
        .filter_by(user_id=user.id, is_read=False)
        .update({Notification.is_read: True}, synchronize_session=False)
    )
    db.session.commit()

    return jsonify({
        "success": True,
        "updated": updated,
        "message": "All notifications marked as read."
    })


#---------------family_trigger_sos----------------------
@pages_bp.route("/family/sos", methods=["POST"])
def family_trigger_sos():
    if "user" not in session:
        return jsonify({
            "success": False,
            "message": "Please log in first."
        }), 401

    session_user = session["user"]

    if session_user.get("role") != "family":
        return jsonify({
            "success": False,
            "message": "Family access required."
        }), 403

    user = db.session.get(User, session_user.get("id"))

    if not user:
        return jsonify({
            "success": False,
            "message": "User account not found."
        }), 401

    family_member = FamilyMember.query.filter_by(
        user_id=user.id
    ).first()

    if not family_member:
        return jsonify({
            "success": False,
            "message": "Family profile not found."
        }), 404

    data = request.get_json(silent=True) or {}
    patient_id = (data.get("patient_id") or "").strip()
    message = (data.get("message") or "").strip()

    # If no patient ID is supplied, use the first linked patient.
    linked_patients = _family_linked_patients(family_member)

    if not patient_id and linked_patients:
        patient_id = linked_patients[0].id

    patient = next(
        (p for p in linked_patients if p.id == patient_id),
        None
    )

    # Never permit SOS for an unrelated patient.
    if not patient:
        return jsonify({
            "success": False,
            "message": "No linked patient was found for this request."
        }), 403

    patient_first = patient.user.first_name if patient.user else "the linked patient"

    # An SOS for this patient is already open: do not create another one
    # (repeated clicks would flood doctors with identical critical alerts).
    existing = (
        EmergencyAlert.query
        .filter(
            EmergencyAlert.patient_id == patient.id,
            EmergencyAlert.alert_type == "Family SOS",
            db.or_(
                EmergencyAlert.status.is_(None),
                func.lower(EmergencyAlert.status).notin_(
                    _ALERT_CLOSED_STATUSES
                )
            )
        )
        .first()
    )

    if existing:
        return jsonify({
            "success": False,
            "already_active": True,
            "alert_id": existing.id,
            "message": (
                f"An SOS alert for {patient_first} is already active and the "
                f"care team has been notified. Please wait for a response."
            )
        }), 409

    latest = (
        HealthData.query
        .filter_by(patient_id=patient.id)
        .order_by(HealthData.recorded_at.desc())
        .first()
    )

    ring = (
        HealthRing.query
        .filter_by(patient_id=patient.id)
        .order_by(HealthRing.created_at.desc())
        .first()
    )

    alert = EmergencyAlert(
        patient_id=patient.id,
        ring_id=ring.id if ring else None,
        alert_type="Family SOS",
        severity="critical",
        heart_rate=latest.heart_rate if latest else None,
        spo2=latest.spo2 if latest else None,
        message=message or (
            f"Emergency assistance requested by a family member "
            f"for patient {patient.patient_code or patient.id}."
        ),
        status="active"
    )

    db.session.add(alert)

    patient_label = patient.patient_code or patient.id
    doctor = patient.doctor
    hospital_id = patient.hospital_id or (doctor.hospital_id if doctor else None)

    # Who is told (each user once):
    #   - the family member who pressed SOS (confirmation)
    #   - other family members of this patient who have alerts switched on
    #   - the patient
    #   - the assigned doctor
    #   - the admin(s) of the patient's hospital
    recipients = {}

    recipients[user.id] = (
        "Family SOS Created",
        f"An emergency alert was created for {patient_first}."
    )

    other_family = (
        db.session.query(FamilyMember.user_id)
        .join(PatientFamily, PatientFamily.family_member_id == FamilyMember.id)
        .filter(
            PatientFamily.patient_id == patient.id,
            PatientFamily.is_active.isnot(False),
            FamilyMember.can_receive_alerts.is_(True),
            FamilyMember.user_id != user.id
        )
        .all()
    )
    for (family_user_id,) in other_family:
        recipients.setdefault(family_user_id, (
            "Family Emergency Alert",
            f"A family member requested emergency assistance for {patient_first}."
        ))

    if patient.user_id:
        recipients.setdefault(patient.user_id, (
            "Emergency Alert Raised",
            "A family member requested emergency assistance for you."
        ))

    if doctor and doctor.user_id:
        recipients.setdefault(doctor.user_id, (
            "Family Emergency Alert",
            f"A family member requested emergency assistance for patient {patient_label}."
        ))

    if hospital_id:
        for (admin_user_id,) in (
            db.session.query(User.id)
            .filter(User.role == "admin", User.hospital_id == hospital_id)
            .all()
        ):
            recipients.setdefault(admin_user_id, (
                "Family Emergency Alert",
                f"A family member requested emergency assistance for patient {patient_label}."
            ))

    for recipient_id, (title, body) in recipients.items():
        db.session.add(Notification(
            user_id=recipient_id,
            title=title,
            message=body,
            notification_type="alert",
            is_read=False
        ))

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Family SOS creation failed")
        return jsonify({
            "success": False,
            "message": "Unable to create the emergency alert."
        }), 500

    return jsonify({
        "success": True,
        "message": "Emergency alert created successfully.",
        "alert_id": alert.id
    }), 201


# ==========================================================
# ADMIN DASHBOARD  (data limited to the Admin's assigned hospital)
# ==========================================================
# A patient "belongs" to a hospital when any of these is true:
#   - their assigned doctor works at the hospital (Patient.assigned_doctor_id)
#   - an active doctor_patient link points to a doctor at the hospital
#   - they have an appointment booked at the hospital
# Rings, alerts and reports are scoped through those patients (reports are
# also included when written by a doctor at the hospital).

_ADM_AVATAR_COLORS = [
    "var(--hr-primary)", "var(--hr-purple)", "var(--hr-green)",
    "var(--hr-red)", "var(--hr-orange)",
]

_ADM_RING_CSS = {
    "Online": "online",
    "Charging": "charging",
    "Low Battery": "low",
    "Offline": "offline",
    "Disconnected": "disconnected",
}


def _adm_name(user):
    if not user:
        return "Unknown"
    return f"{user.first_name or ''} {user.last_name or ''}".strip() or "Unknown"


def _adm_initials(name):
    parts = (name or "").split()
    return "".join(p[0] for p in parts[:2]).upper() or "?"


def _adm_time_ago(dt):
    if not dt:
        return ""
    if isinstance(dt, date) and not isinstance(dt, datetime):
        dt = datetime(dt.year, dt.month, dt.day)
    secs = int((datetime.utcnow() - dt).total_seconds())
    if secs < 60:
        return "Just now"
    mins = secs // 60
    if mins < 60:
        return f"{mins} min ago"
    hrs = mins // 60
    if hrs < 24:
        return f"{hrs} hr{'s' if hrs != 1 else ''} ago"
    days = hrs // 24
    return f"{days} day{'s' if days != 1 else ''} ago"


def _adm_months(n=6):
    """Last n (year, month) tuples, oldest first."""
    now = _ist_today()
    out = []
    for i in range(n - 1, -1, -1):
        year, month = now.year, now.month - i
        while month <= 0:
            month += 12
            year -= 1
        out.append((year, month))
    return out


def _adm_monthly_counts(query, date_col, months):
    # Timestamps are stored as naive UTC; bucket them by IST month.
    start = datetime(months[0][0], months[0][1], 1) - IST_OFFSET
    shifted = date_col + IST_OFFSET
    rows = (
        query.filter(date_col >= start)
        .with_entities(
            db.extract("year", shifted),
            db.extract("month", shifted),
            func.count(),
        )
        .group_by(sa_literal_column("1"), sa_literal_column("2"))
        .all()
    )
    lookup = {(int(y), int(m)): c for y, m, c in rows}
    return [lookup.get(ym, 0) for ym in months]


def _adm_trend(series, bad_when_up=False):
    """Stat-card badge: NEW records this month.

    The current month is only partly over, so it is never compared with the
    full previous month (that showed a false "-100%"). tone: good/bad/neutral.
    """
    current = int(series[-1] or 0) if series else 0
    if current <= 0:
        return {"dir": "neutral", "tone": "good" if bad_when_up else "neutral",
                "text": "None this month" if bad_when_up else "No new this month"}
    tone = "bad" if bad_when_up else "good"
    return {"dir": "up", "tone": tone, "text": f"+{current} this month"}


def _adm_ring_bucket(battery, connection):
    state = (connection or "").strip().lower()
    if state == "disconnected":
        return "Disconnected"
    if state in ("", "offline"):
        return "Offline"
    if state == "charging":
        return "Charging"
    if battery is not None and battery < 20:
        return "Low Battery"
    return "Online"


def _adm_scope(hospital_id):
    """(doctor_ids, patient_ids) subqueries for one hospital; empty if None."""
    if not hospital_id:
        return (
            sa_select(Doctor.id).where(sa_false()),
            sa_select(Patient.id).where(sa_false()),
        )
    doctor_ids = sa_select(Doctor.id).where(Doctor.hospital_id == hospital_id)
    patient_ids = sa_union(
        sa_select(Patient.id).where(Patient.hospital_id == hospital_id),
        sa_select(Patient.id).join(User, Patient.user_id == User.id).where(User.hospital_id == hospital_id),
        sa_select(Patient.id).where(Patient.assigned_doctor_id.in_(doctor_ids)),
        sa_select(DoctorPatient.patient_id).where(
            DoctorPatient.doctor_id.in_(doctor_ids),
            DoctorPatient.status == "active",
        ),
        sa_select(Appointment.patient_id).where(
            Appointment.hospital_id == hospital_id
        ),
    )
    return doctor_ids, patient_ids


def _admin_dashboard_data(hospital, user):
    """Everything the admin dashboard shows. hospital=None -> all empty."""
    hid = hospital.id if hospital else None
    doctor_ids, patient_ids = _adm_scope(hid)

    patients_q = Patient.query.filter(Patient.id.in_(patient_ids))
    doctors_q = Doctor.query.filter(
        Doctor.hospital_id == hid if hid else sa_false()
    )
    appts_q = Appointment.query.filter(
        Appointment.hospital_id == hid if hid else sa_false()
    )
    rings_q = HealthRing.query.filter(HealthRing.patient_id.in_(patient_ids))
    reports_q = Report.query.filter(
        db.or_(
            Report.patient_id.in_(patient_ids),
            Report.doctor_id.in_(doctor_ids),
        )
    )
    alerts_q = EmergencyAlert.query.filter(
        EmergencyAlert.patient_id.in_(patient_ids)
    )

    today = _ist_today()
    months = _adm_months(6)
    month_labels = [datetime(y, m, 1).strftime("%b") for y, m in months]

    # ---------------- Stat cards ----------------
    patient_series = _adm_monthly_counts(patients_q, Patient.created_at, months)
    doctor_series = _adm_monthly_counts(doctors_q, Doctor.created_at, months)
    appt_series = _adm_monthly_counts(appts_q, Appointment.created_at, months)
    ring_series = _adm_monthly_counts(rings_q, HealthRing.created_at, months)
    report_series = _adm_monthly_counts(reports_q, Report.generated_at, months)
    alert_series = _adm_monthly_counts(alerts_q, EmergencyAlert.created_at, months)

    active_alerts_q = alerts_q.filter(func.lower(EmergencyAlert.status) == "active")

    stats = {
        "total_patients": patients_q.count(),
        "total_doctors": doctors_q.count(),
        "total_appointments": appts_q.count(),
        "todays_appointments": appts_q.filter(
            Appointment.appointment_date == today
        ).count(),
        "total_rings": rings_q.count(),
        "total_reports": reports_q.count(),
        "total_alerts": active_alerts_q.count(),
        "critical_alerts": active_alerts_q.filter(
            func.lower(EmergencyAlert.severity) == "critical"
        ).count(),
    }
    trends = {
        "patients": _adm_trend(patient_series),
        "doctors": _adm_trend(doctor_series),
        "appointments": _adm_trend(appt_series),
        "rings": _adm_trend(ring_series),
        "reports": _adm_trend(report_series),
        "alerts": _adm_trend(alert_series, bad_when_up=True),
    }

    db_status = "Online"
    try:
        db.session.execute(text("SELECT 1"))
    except Exception:
        db_status = "Degraded"

    # ---------------- Ring status ----------------
    ring_counts = {label: 0 for label in _ADM_RING_CSS}
    batteries = []
    for battery, connection in rings_q.with_entities(
        HealthRing.battery_percentage, HealthRing.connection_status
    ).all():
        ring_counts[_adm_ring_bucket(battery, connection)] += 1
        if battery is not None:
            batteries.append(battery)
    avg_battery = round(sum(batteries) / len(batteries)) if batteries else None
    # "Online" = the ring is actually connected (not Offline / Disconnected)
    online_rings = sum(
        c for label, c in ring_counts.items() if label not in ("Offline", "Disconnected")
    )
    ring_legend = [
        {"label": label, "css": _ADM_RING_CSS[label], "count": count}
        for label, count in ring_counts.items()
    ]

    # ---------------- Appointments this week ----------------
    monday = today - timedelta(days=today.weekday())
    week_rows = (
        appts_q.filter(
            Appointment.appointment_date >= monday,
            Appointment.appointment_date <= monday + timedelta(days=6),
        )
        .with_entities(Appointment.appointment_date, func.count())
        .group_by(Appointment.appointment_date)
        .all()
    )
    week_lookup = {d: c for d, c in week_rows}
    week_data = [
        week_lookup.get(monday + timedelta(days=i), 0) for i in range(7)
    ]

    # ---------------- Emergency alerts, last 6 weeks ----------------
    first_monday = monday - timedelta(weeks=5)
    alert_weeks = [0] * 6
    for (created,) in alerts_q.filter(
        EmergencyAlert.created_at
        >= datetime.combine(first_monday, datetime.min.time()) - IST_OFFSET
    ).with_entities(EmergencyAlert.created_at).all():
        idx = ((created + IST_OFFSET).date() - first_monday).days // 7
        if 0 <= idx < 6:
            alert_weeks[idx] += 1
    alert_labels = [
        (first_monday + timedelta(weeks=i)).strftime("%d %b") for i in range(6)
    ]

    # ---------------- Doctors by specialization ----------------
    spec_expr = func.coalesce(Doctor.specialization, "General")
    spec_rows = (
        doctors_q.with_entities(spec_expr, func.count())
        .group_by(spec_expr)
        .order_by(func.count().desc())
        .limit(6)
        .all()
    )

    # ---------------- Reports by type, last 6 months ----------------
    start = datetime(months[0][0], months[0][1], 1) - IST_OFFSET
    report_rows = (
        reports_q.filter(Report.generated_at >= start)
        .with_entities(Report.report_type, Report.generated_at)
        .all()
    )
    type_totals = {}
    for rtype, _generated in report_rows:
        key = str(rtype).title() if rtype else "Other"
        type_totals[key] = type_totals.get(key, 0) + 1
    top_types = [
        t for t, _n in sorted(type_totals.items(), key=lambda kv: -kv[1])[:3]
    ]
    month_index = {ym: i for i, ym in enumerate(months)}
    type_series = {t: [0] * 6 for t in top_types}
    other_series = [0] * 6
    for rtype, generated in report_rows:
        generated_ist = generated + IST_OFFSET
        i = month_index.get((generated_ist.year, generated_ist.month))
        if i is None:
            continue
        key = str(rtype).title() if rtype else "Other"
        if key in type_series:
            type_series[key][i] += 1
        else:
            other_series[i] += 1
    report_datasets = [{"label": t, "data": type_series[t]} for t in top_types]
    if any(other_series):
        report_datasets.append({"label": "Other", "data": other_series})

    charts_data = {
        "patient_growth": {"labels": month_labels, "data": patient_series},
        "ring_status": {
            "labels": [r["label"] for r in ring_legend],
            "data": [r["count"] for r in ring_legend],
        },
        "appointments": {
            "labels": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
            "data": week_data,
        },
        "emergency_alerts": {"labels": alert_labels, "data": alert_weeks},
        "doctor_specialties": {
            "labels": [row[0] for row in spec_rows],
            "data": [row[1] for row in spec_rows],
        },
        "monthly_reports": {"labels": month_labels, "datasets": report_datasets},
    }

    # ---------------- Recent activity ----------------
    recent_appointments = (
        appts_q.order_by(Appointment.created_at.desc()).limit(5).all()
    )

    recent_alerts = []
    for alert in alerts_q.order_by(EmergencyAlert.created_at.desc()).limit(4).all():
        severity = (alert.severity or "medium").strip().lower()
        if severity not in ("critical", "high", "medium"):
            severity = "medium"
        status = (alert.status or "").strip().lower()
        recent_alerts.append({
            "title": alert.message or alert.alert_type or "Emergency alert",
            "severity": severity,
            "severity_label": severity.title(),
            "icon_bg": "hr-bg-red" if severity == "critical" else "hr-bg-orange",
            "patient": _adm_name(alert.patient.user if alert.patient else None),
            "ago": _adm_time_ago(alert.created_at),
            "status_label": status.title() or "Unknown",
            "status_class": (
                "hr-badge-danger" if status == "active"
                else "hr-badge-success" if status == "resolved"
                else "hr-badge-warning"
            ),
        })

    recent_patients = []
    for i, patient in enumerate(
        patients_q.order_by(Patient.created_at.desc()).limit(5).all()
    ):
        name = _adm_name(patient.user)
        latest = (
            HealthData.query.filter_by(patient_id=patient.id)
            .order_by(HealthData.recorded_at.desc())
            .first()
        )
        score = _my_health_score(
            latest, patient.id in _active_alert_patient_ids([patient.id])
        )
        ring = (
            HealthRing.query.filter_by(patient_id=patient.id)
            .order_by(HealthRing.last_sync.desc().nullslast())
            .first()
        )
        ring_label = (
            _adm_ring_bucket(ring.battery_percentage, ring.connection_status)
            if ring else None
        )
        recent_patients.append({
            "name": name,
            "initials": _adm_initials(name),
            "code": patient.patient_code or "",
            "color": _ADM_AVATAR_COLORS[i % len(_ADM_AVATAR_COLORS)],
            "score": score["value"] if score else None,
            "score_color": {
                "good": "var(--hr-green)",
                "warn": "var(--hr-orange)",
                "bad": "var(--hr-red)",
            }.get(score["tone"] if score else "", "var(--hr-text-400)"),
            "heart_rate": (
                int(latest.heart_rate) if latest and latest.heart_rate else None
            ),
            "ring_label": ring_label,
            "ring_css": _ADM_RING_CSS.get(ring_label, "disconnected"),
            "last_sync": _adm_time_ago(ring.last_sync) if ring and ring.last_sync else "",
        })

    # Notifications belong to the signed-in admin (Notification.user_id).
    notif_icons = [
        (("emergency", "alert", "critical"), "hr-bg-red", "fa-triangle-exclamation"),
        (("ring", "device", "sync"), "hr-bg-orange", "fa-circle-dot"),
        (("appointment",), "hr-bg-teal", "fa-calendar-check"),
        (("report",), "hr-bg-purple", "fa-file-medical"),
        (("doctor", "patient", "user"), "hr-bg-green", "fa-user-check"),
    ]
    notifications = []
    for n in (
        Notification.query.filter_by(user_id=user.id)
        .order_by(Notification.created_at.desc())
        .limit(6)
        .all()
    ):
        kind = (n.notification_type or "").lower()
        bg, icon = "hr-bg-blue", "fa-bell"
        for keys, key_bg, key_icon in notif_icons:
            if any(k in kind for k in keys):
                bg, icon = key_bg, key_icon
                break
        text_line = n.title or ""
        if n.message:
            text_line = f"{text_line} — {n.message}" if text_line else n.message
        notifications.append({
            "text": text_line[:140] or "Notification",
            "icon_bg": bg,
            "icon": icon,
            "ago": _adm_time_ago(n.created_at),
            "unread": not n.is_read,
        })
    unread_notifications = Notification.query.filter_by(
        user_id=user.id, is_read=False
    ).count()

    full_name = _adm_name(user)
    return {
        **stats,
        "trends": trends,
        "db_status": db_status,
        "ring_legend": ring_legend,
        "online_rings": online_rings,
        "avg_battery": avg_battery,
        "charts_data": charts_data,
        "recent_appointments": recent_appointments,
        "recent_alerts": recent_alerts,
        "recent_patients": recent_patients,
        "notifications": notifications,
        "unread_notifications": unread_notifications,
        "hospital": hospital,
        "admin_name": full_name,
        "admin_first_name": user.first_name or full_name,
        "admin_initials": _adm_initials(full_name),
        "current_date": today.strftime("%B %d, %Y"),
    }


@pages_bp.app_context_processor
def inject_topbar_user():
    """Real name / initials / role for the admin & super-admin top bar.

    Used by the many admin list/edit templates so they no longer show a
    hard-coded user. Never raises: on any problem a safe default is used.
    """
    role = session.get("role") or (session.get("user") or {}).get("role")
    if role not in ("admin", "super_admin"):
        return {}
    role_label = "Super Admin" if role == "super_admin" else "Administrator"
    name = "Super Admin" if role == "super_admin" else "Admin"
    uid = session.get("user_id") or (session.get("user") or {}).get("id")
    su = session.get("user") or {}
    session_name = f"{su.get('first_name') or ''} {su.get('last_name') or ''}".strip()
    if session_name:
        name = session_name
    else:
        try:
            user = User.query.get(uid) if uid else None
            if user:
                name = f"{user.first_name or ''} {user.last_name or ''}".strip() or name
        except Exception:
            db.session.rollback()
    recent, unread, email = [], 0, ""
    try:
        account = User.query.get(uid) if uid else None
        if account:
            email = account.email or ""
            mine = Notification.query.filter_by(user_id=account.id)
            unread = mine.filter_by(is_read=False).count()
            recent = mine.order_by(Notification.created_at.desc()).limit(5).all()
    except Exception:
        db.session.rollback()
    return {
        "topbar_recent": recent,
        "topbar_unread": unread,
        "topbar_user": {
            "email": email,
            "name": name,
            "initials": _adm_initials(name),
            "role_label": role_label,
        }
    }


@pages_bp.route("/admin/notifications/mark-all-read", methods=["POST"])
def admin_notifications_mark_all_read():
    """Mark the signed-in admin's own notifications as read (DB)."""
    user = _get_current_admin()
    if not user:
        return jsonify({"success": False, "message": "Unauthorized"}), 401
    try:
        Notification.query.filter_by(user_id=user.id, is_read=False).update(
            {Notification.is_read: True}
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        return jsonify({"success": False, "message": "Could not update notifications."}), 500
    return jsonify({"success": True, "unread_count": 0})


@pages_bp.route("/admin-dashboard")
def admin_dashboard():
    session_user = session.get("user")
    if not session_user:
        return redirect(url_for("pages.login"))

    role = session.get("role") or (
        session_user.get("role") if isinstance(session_user, dict)
        else getattr(session_user, "role", None)
    )
    # Super Admin keeps its own platform-wide dashboard.
    if role == "super_admin":
        return redirect(url_for("pages.super_admin_dashboard"))

    # Admin-only: every other role is denied.
    if role != "admin":
        flash("Access restricted. Administrator role required.", "warning")
        return redirect(url_for("pages.login"))

    user_id = session.get("user_id") or (
        session_user.get("id") if isinstance(session_user, dict) else None
    )
    user = User.query.get(user_id) if user_id else None
    if not user or user.role != "admin":
        session.clear()
        return redirect(url_for("pages.login"))

    # One Admin -> one Hospital. Unassigned admins get an empty dashboard
    # (never platform-wide data) until a Super Admin assigns them.
    return render_template(
        "dashboard/admin_dashboard.html",
        user=user,
        active_page="dashboard",
        **_admin_dashboard_data(user.hospital, user)
    )


# ==========================================================
# SUPER ADMIN: assign an existing Admin to a Hospital
# ==========================================================
@pages_bp.route("/super-admin/assign-admin-hospital", methods=["POST"])
def assign_admin_hospital():
    if "user" not in session or session.get("role") != "super_admin":
        flash("Access restricted. Super Administrator role required.", "warning")
        return redirect(url_for("pages.login"))

    actor_id = session.get("user_id") or session["user"].get("id")
    actor = User.query.get(actor_id) if actor_id else None
    if not actor or actor.role != "super_admin":
        session.clear()
        return redirect(url_for("pages.login"))

    admin_id = (request.form.get("admin_id") or "").strip()
    hospital_id = (request.form.get("hospital_id") or "").strip()

    admin = User.query.get(admin_id) if admin_id else None
    if not admin or admin.role != "admin":
        flash("Select a valid Admin account.", "danger")
        return redirect(url_for("pages.super_admin_dashboard"))

    hospital = None
    if hospital_id:
        hospital = Hospital.query.get(hospital_id)
        if not hospital:
            flash("Selected hospital does not exist.", "danger")
            return redirect(url_for("pages.super_admin_dashboard"))

    try:
        admin.hospital_id = hospital.id if hospital else None
        db.session.commit()
    except Exception:
        db.session.rollback()
        flash("Could not update the assignment. Please try again.", "danger")
        return redirect(url_for("pages.super_admin_dashboard"))

    if hospital:
        flash(
            f"{_adm_name(admin)} is now assigned to {hospital.hospital_name}.",
            "success",
        )
    else:
        flash(f"{_adm_name(admin)} was unassigned from their hospital.", "success")
    return redirect(url_for("pages.super_admin_dashboard"))

# ==========================================================
# ADMIN MY PROFILE (topbar -> My Profile)  - admin & super_admin
# ==========================================================
ADMIN_GENDERS = ["Male", "Female", "Other"]


def _get_current_admin():
    """Return the signed-in admin / super admin User, or None."""
    session_user = session.get("user")
    if not isinstance(session_user, dict):
        session_user = {}

    user_id = session.get("user_id") or session_user.get("id")
    role = session.get("role") or session_user.get("role")

    if not user_id or role not in ("admin", "super_admin"):
        return None

    user = User.query.get(user_id)

    if not user or user.role not in ("admin", "super_admin"):
        return None

    return user


def _admin_profile_counts(user):
    """Super Admin: platform totals. Admin: only their own hospital."""
    if user.role == "super_admin":
        return {
            "total_hospitals": Hospital.query.count(),
            "total_doctors": Doctor.query.count(),
            "total_patients": Patient.query.count(),
            "total_rings": HealthRing.query.count(),
        }
    hid = user.hospital_id
    doctor_ids, patient_ids = _adm_scope(hid)
    return {
        "total_hospitals": 1 if hid else 0,
        "total_doctors": Doctor.query.filter(Doctor.id.in_(doctor_ids)).count(),
        "total_patients": Patient.query.filter(Patient.id.in_(patient_ids)).count(),
        "total_rings": HealthRing.query.filter(HealthRing.patient_id.in_(patient_ids)).count(),
    }


@pages_bp.route("/admin/my-profile")
def admin_my_profile():

    user = _get_current_admin()
    if not user:
        return redirect(url_for("pages.login"))

    recent_logins = (
        LoginHistory.query
        .filter_by(user_id=user.id)
        .order_by(LoginHistory.login_time.desc())
        .limit(5)
        .all()
    )

    last_login = next(
        (log for log in recent_logins if (log.login_status or "").lower() == "success"),
        None
    )

    return render_template(
        "admin/admin_my_profile.html",
        user=user,
        age=_calc_age(user.date_of_birth),
        role_label=(user.role or "admin").replace("_", " ").title(),
        last_login=last_login,
        recent_logins=recent_logins,
        **_admin_profile_counts(user)
    )


@pages_bp.route("/admin/my-profile/edit", methods=["GET", "POST"])
def admin_edit_my_profile():

    user = _get_current_admin()
    if not user:
        return redirect(url_for("pages.login"))

    def render_form(form=None):
        return render_template(
            "admin/admin_edit_my_profile.html",
            user=user,
            form=form or {},
            genders=ADMIN_GENDERS,
            role_label=(user.role or "admin").replace("_", " ").title(),
            today=date.today().isoformat()
        )

    if request.method == "GET":
        return render_form()

    f = request.form
    first_name = (f.get("first_name") or "").strip()
    last_name = (f.get("last_name") or "").strip()
    email = (f.get("email") or "").strip().lower()
    mobile = (f.get("mobile") or "").strip()
    gender = (f.get("gender") or "").strip().title()
    dob_raw = (f.get("date_of_birth") or "").strip()
    address = (f.get("address") or "").strip()

    def fail(message):
        flash(message, "danger")
        return render_form(f)

    if not first_name or not last_name:
        return fail("First name and last name are required.")

    if len(first_name) > 100 or len(last_name) > 100:
        return fail("Names must be 100 characters or fewer.")

    if not email or len(email) > 255 or not _EMAIL_RE.match(email):
        return fail("Please enter a valid email address.")

    taken = (
        User.query
        .filter(func.lower(User.email) == email, User.id != user.id)
        .first()
    )
    if taken:
        return fail("An account with this email already exists.")

    if mobile and not _PHONE_RE.match(mobile):
        return fail("Please enter a valid mobile number.")

    if gender and gender not in ADMIN_GENDERS:
        return fail("Please choose a valid gender.")

    dob = None
    if dob_raw:
        try:
            dob = datetime.strptime(dob_raw, "%Y-%m-%d").date()
        except ValueError:
            return fail("Please enter a valid date of birth.")

        if dob > date.today() or _calc_age(dob) > 120:
            return fail("Please enter a realistic date of birth.")

    if len(address) > 255:
        return fail("Address must be 255 characters or fewer.")

    user.first_name = first_name
    user.last_name = last_name
    user.email = email
    user.mobile = mobile or None
    user.gender = gender or None
    user.date_of_birth = dob
    user.address = address or None

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return fail("Could not save your profile. That email may already be in use.")

    # Keep the name shown in the topbar in sync
    if isinstance(session.get("user"), dict):
        session["user"]["first_name"] = user.first_name
        session["user"]["last_name"] = user.last_name
        session["user"]["email"] = user.email
        session.modified = True

    flash("Profile updated successfully!", "success")
    return redirect(url_for("pages.admin_my_profile"))


# ==========================================================
# SUPER ADMIN DASHBOARD
# ==========================================================
# ================================================
# SUPER ADMIN DASHBOARD HELPERS
# ================================================
def _sa_month_keys(months=6):
    """Last `months` calendar months (IST), oldest first, as (year, month)."""
    today = _ist_today()
    keys = []
    for i in range(months - 1, -1, -1):
        year, month = today.year, today.month - i
        while month <= 0:
            month += 12
            year -= 1
        keys.append((year, month))
    return keys


def _sa_monthly(created_col, month_keys, agg=None, filters=(), extra=None):
    """One GROUP BY query for a whole 6-month chart.

    Timestamps are stored as naive UTC, so they are shifted to IST before
    the month is extracted. Returns {(year, month): value}, or
    {(year, month, extra_value): value} when `extra` is given.
    """
    ist_col = created_col + IST_OFFSET
    year_x = db.extract("year", ist_col)
    month_x = db.extract("month", ist_col)
    agg = agg if agg is not None else func.count()

    cols = [year_x, month_x]
    group_cols = [sa_literal_column("1"), sa_literal_column("2")]
    if extra is not None:
        cols.append(extra)
        group_cols.append(sa_literal_column("3"))
    cols.append(agg)

    first = month_keys[0]
    rows = (
        db.session.query(*cols)
        .filter(created_col >= _ist_to_utc(datetime(first[0], first[1], 1)), *filters)
        .group_by(*group_cols)
        .all()
    )
    out = {}
    for row in rows:
        key = (int(row[0]), int(row[1]))
        if extra is not None:
            key = key + (row[2],)
        out[key] = row[-1]
    return out


def _sa_monthly_value_expr():
    """Subscription price normalised to a per-month amount (MRR)."""
    cycle = func.lower(func.coalesce(Subscription.billing_cycle, "monthly"))
    price = func.coalesce(Subscription.price, 0)
    return sa_case(
        (cycle.like("%half%"), price / 6),
        (cycle.like("%semi%"), price / 6),
        (cycle.like("%quarter%"), price / 3),
        (cycle.like("%year%"), price / 12),
        (cycle.like("%annual%"), price / 12),
        else_=price,
    )


def _sa_trend(current, previous, prefix=""):
    """Stat-card badge: new records this month vs last month.

    The current month is usually only partly over, so a lower number than
    last month is NOT shown as a drop; it is shown as a neutral count.
    """
    current = float(current or 0)
    previous = float(previous or 0)
    if current <= 0:
        return {"dir": "neutral", "text": "No new this month"}
    shown = f"{prefix}{current:,.0f}"
    if previous > 0 and current >= previous:
        pct = (current - previous) / previous * 100
        if pct >= 0.5:
            return {"dir": "up", "text": f"{pct:+.0f}% vs last month"}
        return {"dir": "neutral", "text": f"+{shown} this month"}
    if previous > 0:
        return {"dir": "neutral", "text": f"+{shown} this month"}
    return {"dir": "up", "text": f"+{shown} this month"}


@pages_bp.route("/super-admin-dashboard")
def super_admin_dashboard():

    # 1. Role Protection & Session Validation
    if "user" not in session or "role" not in session:
        return redirect(url_for("pages.login"))

    if session.get("role") != "super_admin":
        flash("Access restricted. Super Administrator role required.", "warning")
        return redirect(url_for("pages.login"))

    user = User.query.get(session["user"]["id"])
    if not user or user.role != "super_admin":
        session.clear()
        return redirect(url_for("pages.login"))

    # 2. Dashboard data (all real DB data; months computed in IST)
    from sqlalchemy.orm import joinedload
    import time as _time

    today = _ist_today()
    month_keys = _sa_month_keys(6)
    month_labels = [date(y, m, 1).strftime("%b") for (y, m) in month_keys]
    cur_key, prev_key = month_keys[-1], month_keys[-2]

    # Active = paid/active status AND not expired (no end date = open-ended)
    from sqlalchemy import and_ as sa_and, or_ as sa_or
    active_sub_filter = sa_and(
        func.lower(Subscription.payment_status).in_(["active", "paid"]),
        sa_or(Subscription.end_date.is_(None), Subscription.end_date >= today),
    )
    monthly_value = _sa_monthly_value_expr()

    # 2a. All headline counts in ONE query
    def _cnt(col, *flt):
        return db.session.query(func.count(col)).filter(*flt).scalar_subquery()

    counts = db.session.query(
        _cnt(User.id).label("users"),
        _cnt(Hospital.id).label("hospitals"),
        _cnt(Hospital.id, func.lower(Hospital.status) == "active").label("hospitals_active"),
        _cnt(Doctor.id).label("doctors"),
        db.session.query(func.count(Doctor.id))
        .join(User, User.id == Doctor.user_id)
        .filter(User.is_verified.is_(True))
        .scalar_subquery()
        .label("doctors_verified"),
        _cnt(Patient.id).label("patients"),
        _cnt(HealthRing.id).label("rings"),
        _cnt(HealthRing.id, func.lower(HealthRing.status) == "active").label("rings_active"),
        _cnt(HealthRing.id, HealthRing.battery_percentage < 20).label("rings_low_battery"),
        _cnt(Subscription.id).label("subs_total"),
        _cnt(Subscription.id, active_sub_filter).label("subs_active"),
        db.session.query(func.coalesce(func.sum(monthly_value), 0))
        .filter(active_sub_filter)
        .scalar_subquery()
        .label("mrr"),
        _cnt(EmergencyAlert.id, func.lower(EmergencyAlert.status) == "active").label("alerts_active"),
        _cnt(EmergencyAlert.id).label("alerts_total"),
        _cnt(Notification.id, Notification.is_read.is_(False)).label("notifications_unread"),
    ).one()

    total_users = counts.users
    total_hospitals = counts.hospitals
    active_hospitals = counts.hospitals_active
    total_doctors = counts.doctors
    verified_doctors = counts.doctors_verified
    total_patients = counts.patients
    total_rings = counts.rings
    active_health_rings = counts.rings_active
    low_battery_rings = counts.rings_low_battery
    total_subscriptions = counts.subs_total
    active_subscriptions = counts.subs_active
    # MRR: yearly plans are divided by 12 (quarterly by 3, half-yearly by 6)
    monthly_revenue = float(counts.mrr or 0)
    active_emergency_count = counts.alerts_active
    total_emergency_alerts = counts.alerts_total
    unread_notifications_count = counts.notifications_unread

    # 2b. Time series: one GROUP BY query per chart (not one per month)
    patients_by_month = _sa_monthly(Patient.created_at, month_keys)
    doctors_by_month = _sa_monthly(Doctor.created_at, month_keys)
    users_by_month = _sa_monthly(User.created_at, month_keys)
    patients_growth = [int(patients_by_month.get(k, 0)) for k in month_keys]
    doctors_growth = [int(doctors_by_month.get(k, 0)) for k in month_keys]

    # Revenue chart uses the SAME filter + monthly value as the MRR card
    revenue_by_month = _sa_monthly(
        Subscription.created_at,
        month_keys,
        agg=func.coalesce(func.sum(monthly_value), 0),
        filters=(active_sub_filter,),
    )
    revenue_trend = [round(float(revenue_by_month.get(k, 0) or 0), 2) for k in month_keys]

    emergency_by_month = _sa_monthly(EmergencyAlert.created_at, month_keys)
    emergency_trend = [int(emergency_by_month.get(k, 0)) for k in month_keys]

    plan_name_l = func.lower(func.coalesce(Subscription.plan_name, ""))
    tier_expr = sa_case(
        (plan_name_l.like("%enterprise%"), "enterprise"),
        (plan_name_l.like("%premium%"), "premium"),
        (plan_name_l.like("%basic%"), "basic"),
        else_="other",
    )
    tier_by_month = _sa_monthly(Subscription.created_at, month_keys, extra=tier_expr)
    sub_basic = [int(tier_by_month.get((y, m, "basic"), 0)) for (y, m) in month_keys]
    sub_premium = [int(tier_by_month.get((y, m, "premium"), 0)) for (y, m) in month_keys]
    sub_enterprise = [int(tier_by_month.get((y, m, "enterprise"), 0)) for (y, m) in month_keys]

    # Hospital distribution: state, or city when state is empty. Biggest
    # regions first; anything beyond the top 5 is rolled into "Others".
    region_expr = func.coalesce(
        func.nullif(func.trim(Hospital.state), ""),
        func.nullif(func.trim(Hospital.city), ""),
        "Unspecified",
    )
    region_rows = (
        db.session.query(region_expr, func.count(Hospital.id))
        .group_by(sa_literal_column("1"))
        .order_by(sa_literal_column("2 DESC"), sa_literal_column("1"))
        .all()
    )
    hosp_dist_labels = [r[0] for r in region_rows[:5]]
    hosp_dist_data = [int(r[1]) for r in region_rows[:5]]
    if len(region_rows) > 5:
        hosp_dist_labels.append("Others")
        hosp_dist_data.append(sum(int(r[1]) for r in region_rows[5:]))

    # Device status: every ring lands in exactly ONE slice
    conn_l = func.lower(func.coalesce(HealthRing.connection_status, "offline"))
    device_bucket = sa_case(
        (conn_l.in_(["connected", "online"]), "online"),
        (conn_l == "syncing", "syncing"),
        else_="offline",
    )
    device_rows = dict(
        db.session.query(device_bucket, func.count(HealthRing.id))
        .group_by(sa_literal_column("1"))
        .all()
    )
    device_status_labels = ["Online", "Offline", "Syncing"]
    device_status_data = [
        int(device_rows.get("online", 0)),
        int(device_rows.get("offline", 0)),
        int(device_rows.get("syncing", 0)),
    ]

    # Stat-card trends: this month vs last month (IST months)
    trend_users = _sa_trend(users_by_month.get(cur_key), users_by_month.get(prev_key))
    trend_patients = _sa_trend(patients_by_month.get(cur_key), patients_by_month.get(prev_key))
    new_mrr_this_month = float(revenue_by_month.get(cur_key, 0) or 0)
    if new_mrr_this_month > 0:
        trend_revenue = {"dir": "up", "text": f"+₹{new_mrr_this_month:,.0f} new this month"}
    else:
        trend_revenue = {"dir": "neutral", "text": "No new plans this month"}
    trend_hospitals = {"dir": "neutral", "text": f"{active_hospitals} active"}
    trend_doctors = {"dir": "neutral", "text": f"{verified_doctors} verified"}
    trend_rings = {"dir": "neutral", "text": f"of {total_rings} registered"}
    trend_subscriptions = {"dir": "neutral", "text": f"of {total_subscriptions} total"}

    # 3. System health (real checks only)
    db_status = "Operational"
    db_ms = None
    try:
        _t0 = _time.perf_counter()
        db.session.execute(text("SELECT 1"))
        db_ms = int((_time.perf_counter() - _t0) * 1000)
    except Exception:
        db.session.rollback()
        db_status = "Error"

    db_size_text = "N/A"
    try:
        size_bytes = db.session.execute(
            text("SELECT pg_database_size(current_database())")
        ).scalar()
        if size_bytes is not None:
            mb = float(size_bytes) / (1024 * 1024)
            db_size_text = f"{mb / 1024:.2f} GB" if mb >= 1024 else f"{mb:.1f} MB"
    except Exception:
        db.session.rollback()

    since_24h = datetime.utcnow() - timedelta(hours=24)
    sync_row = db.session.query(
        func.coalesce(func.sum(sa_case((RingSyncLog.created_at >= since_24h, 1), else_=0)), 0),
        func.coalesce(
            func.sum(
                sa_case(
                    (
                        (RingSyncLog.created_at >= since_24h)
                        & (func.lower(RingSyncLog.sync_status) == "failed"),
                        1,
                    ),
                    else_=0,
                )
            ),
            0,
        ),
        func.max(RingSyncLog.created_at),
    ).one()
    sync_total_24h = int(sync_row[0] or 0)
    sync_failed_24h = int(sync_row[1] or 0)
    sync_ok_24h = sync_total_24h - sync_failed_24h
    last_sync_at = sync_row[2]
    last_sync_text = (
        (last_sync_at + IST_OFFSET).strftime("%d %b, %I:%M %p") if last_sync_at else "No syncs yet"
    )
    sync_fail_rate = (sync_failed_24h / sync_total_24h * 100) if sync_total_24h else 0
    # Degraded only when at least 5 syncs happened and over 20% failed
    api_status = "Degraded" if (sync_total_24h >= 5 and sync_fail_rate > 20) else "Operational"

    if db_status != "Operational":
        health_overall = {"label": "Database error", "color": "red"}
    elif api_status != "Operational":
        health_overall = {"label": "Ring sync degraded", "color": "orange"}
    else:
        health_overall = {"label": "All systems operational", "color": "green"}

    # 4. Recent Activity & Records
    recent_patients = (
        Patient.query.order_by(Patient.created_at.desc()).limit(5).all()
    )
    recent_doctors = (
        Doctor.query.order_by(Doctor.created_at.desc()).limit(5).all()
    )
    recent_ai_insights = (
        AIInsight.query.order_by(AIInsight.created_at.desc()).limit(4).all()
    )
    recent_notifications = (
        Notification.query.order_by(Notification.created_at.desc()).limit(5).all()
    )
    recent_logins = (
        LoginHistory.query.order_by(LoginHistory.login_time.desc()).limit(5).all()
    )
    recent_audit_logs = (
        AuditLog.query.order_by(AuditLog.created_at.desc()).limit(5).all()
    )

    # Bundle charts payload for clean JSON rendering in template
    charts_data = {
        "user_growth": {
            "labels": month_labels,
            "patients": patients_growth,
            "doctors": doctors_growth
        },
        "hospital_dist": {
            "labels": hosp_dist_labels,
            "data": hosp_dist_data
        },
        "revenue": {
            "labels": month_labels,
            "data": revenue_trend
        },
        "device_status": {
            "labels": device_status_labels,
            "data": device_status_data
        },
        "emergency_trends": {
            "labels": month_labels,
            "data": emergency_trend
        },
        "subscription_growth": {
            "labels": month_labels,
            "basic": sub_basic,
            "premium": sub_premium,
            "enterprise": sub_enterprise
        }
    }

    # IST date (UTC date is a day behind between 12:00 AM and 5:30 AM IST)
    current_date_str = today.strftime("%B %d, %Y")

    # Admin -> Hospital assignment card (additive; see assign_admin_hospital)
    admin_accounts = (
        User.query.options(joinedload(User.hospital))
        .filter_by(role="admin")
        .order_by(User.first_name, User.last_name)
        .limit(100)
        .all()
    )
    unassigned_admin_count = sum(1 for a in admin_accounts if not a.hospital_id)
    assignable_hospitals = Hospital.query.order_by(Hospital.hospital_name).all()

    return render_template(
        "dashboard/super_admin_dashboard.html",
        admin_accounts=admin_accounts,
        assignable_hospitals=assignable_hospitals,
        unassigned_admin_count=unassigned_admin_count,
        user=user,
        current_date=current_date_str,
        total_users=total_users,
        total_hospitals=total_hospitals,
        active_hospitals=active_hospitals,
        total_doctors=total_doctors,
        verified_doctors=verified_doctors,
        total_patients=total_patients,
        total_rings=total_rings,
        active_health_rings=active_health_rings,
        low_battery_rings=low_battery_rings,
        total_subscriptions=total_subscriptions,
        active_subscriptions=active_subscriptions,
        monthly_revenue=monthly_revenue,
        active_emergency_count=active_emergency_count,
        total_emergency_alerts=total_emergency_alerts,
        unread_notifications_count=unread_notifications_count,
        trend_users=trend_users,
        trend_hospitals=trend_hospitals,
        trend_doctors=trend_doctors,
        trend_patients=trend_patients,
        trend_rings=trend_rings,
        trend_subscriptions=trend_subscriptions,
        trend_revenue=trend_revenue,
        db_status=db_status,
        db_ms=db_ms,
        db_size_text=db_size_text,
        api_status=api_status,
        sync_ok_24h=sync_ok_24h,
        sync_failed_24h=sync_failed_24h,
        sync_fail_rate=round(sync_fail_rate),
        last_sync_text=last_sync_text,
        health_overall=health_overall,
        recent_patients=recent_patients,
        recent_doctors=recent_doctors,
        recent_ai_insights=recent_ai_insights,
        recent_notifications=recent_notifications,
        recent_logins=recent_logins,
        recent_audit_logs=recent_audit_logs,
        charts_data=charts_data,
        active_page="dashboard"
    )# ================================================
# VIEW PATIENT MEDICAL REPORT
# ================================================
@pages_bp.route("/medical-reports/<string:report_id>/view")
def view_medical_report(report_id):
    import os
    from flask import send_from_directory, current_app
    user, patient = get_current_patient()
    if not patient:
        return redirect(url_for("pages.login"))
    report = Report.query.filter_by(
        id=report_id,
        patient_id=patient.id
    ).first()
    if not report:
        flash("Medical report not found.", "danger")
        return redirect(url_for("pages.medical_reports"))
    if not report.report_file:
        flash("No file is attached to this report.", "warning")
        return redirect(url_for("pages.medical_reports"))
    stored_path = report.report_file.replace("\\", "/").lstrip("/")
    filename = os.path.basename(stored_path)
    report_folder = os.path.join(
        current_app.root_path,
        "static",
        "uploads",
        "reports"
    )
    if not os.path.isfile(os.path.join(report_folder, filename)):
        flash("Report file is currently unavailable.", "warning")
        return redirect(url_for("pages.medical_reports"))
    return send_from_directory(
        report_folder,
        filename,
        as_attachment=False
    )


def _ai_patient_insight_response(patient):
    """Build the AI Health Insights JSON response for one already-authorized
    patient. Shared by the Doctor Portal and the Family Portal; the CALLER is
    responsible for checking that the user may see this patient."""
    from sqlalchemy.orm import joinedload  # noqa: F401

    key, label, start, end_exclusive, display_end, error = _ai_resolve_period(request.args)

    if error:
        return jsonify({"success": False, "message": error}), 400

    try:
        columns = [HealthData.recorded_at] + [
            getattr(HealthData, c) for c in AI_INSIGHT_COLUMNS
        ]

        # Rows inside the selected period, oldest first
        period_query = (
            db.session.query(*columns)
            .filter(
                HealthData.patient_id == patient.id,
                HealthData.recorded_at >= start
            )
        )
        if end_exclusive is not None:
            period_query = period_query.filter(HealthData.recorded_at < end_exclusive)

        rows = period_query.order_by(HealthData.recorded_at.asc()).all()

        # Newest rows overall, for the "current health" cards
        latest_rows = (
            db.session.query(*columns)
            .filter(
                HealthData.patient_id == patient.id,
                HealthData.recorded_at.isnot(None)
            )
            .order_by(HealthData.recorded_at.desc())
            .limit(AI_INSIGHT_LATEST_LOOKBACK)
            .all()
        )

        # Stored AIInsight records for this patient (read only)
        insight_rows = (
            AIInsight.query
            .filter_by(patient_id=patient.id)
            .order_by(AIInsight.created_at.desc())
            .limit(AI_INSIGHT_HISTORY_LIMIT + 1)
            .all()
        )

        # ---------------- latest readings ----------------
        latest = {}
        for attr in AI_INSIGHT_COLUMNS:
            if attr in ("blood_pressure_systolic", "blood_pressure_diastolic"):
                continue
            latest[attr] = None
            for r in latest_rows:
                value = getattr(r, attr)
                if value is not None:
                    latest[attr] = {
                        "value": value,
                        "recorded_at": _ai_fmt_dt(r.recorded_at)
                    }
                    break

        latest["blood_pressure"] = None
        for r in latest_rows:
            if (
                r.blood_pressure_systolic is not None
                and r.blood_pressure_diastolic is not None
            ):
                latest["blood_pressure"] = {
                    "systolic": r.blood_pressure_systolic,
                    "diastolic": r.blood_pressure_diastolic,
                    "recorded_at": _ai_fmt_dt(r.recorded_at)
                }
                break

        # ---------------- trend series ----------------
        span_days = (
            (rows[-1].recorded_at - rows[0].recorded_at).days if rows else 0
        )

        trends = {
            "heart_rate": _ai_build_series(rows, ["heart_rate"], ["Heart Rate"], span_days),
            "spo2": _ai_build_series(rows, ["spo2"], ["SpO₂"], span_days),
            "blood_pressure": _ai_build_series(
                rows,
                ["blood_pressure_systolic", "blood_pressure_diastolic"],
                ["Systolic", "Diastolic"],
                span_days
            ),
            "sleep_hours": _ai_build_series(rows, ["sleep_hours"], ["Sleep"], span_days),
            "stress_level": _ai_build_series(rows, ["stress_level"], ["Stress"], span_days),
        }

        # ---------------- period text + analysis ----------------
        period_text = f"{_ai_fmt_dt(start)} – {_ai_fmt_dt(display_end)}"
        if key == "custom":
            period_text = (
                f"{start.strftime('%d %b %Y')} – {display_end.strftime('%d %b %Y')}"
            )

        analysis = _ai_analyze_health_data(rows, period_text) if rows else None

        # ---------------- insight history ----------------
        insights = [
            {
                "created_at": _ai_fmt_dt(i.created_at),
                "insight_type": i.insight_type,
                "risk_level": i.risk_level,
                "title": i.title,
                "description": i.description,
                "recommendation": i.recommendation,
                "confidence_score": (
                    float(i.confidence_score) if i.confidence_score is not None else None
                ),
            }
            for i in insight_rows[:AI_INSIGHT_HISTORY_LIMIT]
        ]

        # ---------------- patient summary ----------------
        p_user = patient.user
        name = None
        gender = None
        age = None
        if p_user:
            name = f"{p_user.first_name or ''} {p_user.last_name or ''}".strip() or None
            gender = p_user.gender or None
            age = _ai_age(p_user.date_of_birth)

        return jsonify({
            "success": True,
            "patient": {
                "id": patient.id,
                "name": name,
                "code": patient.patient_code,
                "age": age,
                "gender": gender,
                "blood_group": patient.blood_group or None,
            },
            "period": {
                "key": key,
                "label": label,
                "text": period_text,
            },
            "has_any_data": len(latest_rows) > 0,
            "record_count": len(rows),
            "latest_recorded_at": (
                _ai_fmt_dt(latest_rows[0].recorded_at) if latest_rows else None
            ),
            "latest": latest,
            "trends": trends,
            "analysis": analysis,
            "insights": insights,
            "insights_has_more": len(insight_rows) > AI_INSIGHT_HISTORY_LIMIT,
        })

    except Exception:
        import logging
        logging.getLogger(__name__).exception("Doctor AI Health Insights failed")
        db.session.rollback()
        return jsonify({
            "success": False,
            "message": "Unable to load health insights right now. Please try again."
        }), 500


# ==========================================================
# SUPER ADMIN - ADMIN MANAGEMENT
# ==========================================================

def _require_super_admin():
    """Return the authenticated Super Admin or None."""
    if "user" not in session:
        return None

    if session.get("role") != "super_admin":
        return None

    session_user = session.get("user") or {}
    user_id = session.get("user_id") or (
        session_user.get("id")
        if isinstance(session_user, dict)
        else None
    )

    if not user_id:
        return None

    actor = db.session.get(User, user_id)

    if not actor or actor.role != "super_admin":
        return None

    return actor


@pages_bp.route("/super-admin/admin-management")
def admin_management():
    actor = _require_super_admin()

    if not actor:
        flash("Super Admin access is required.", "danger")
        return redirect(url_for("pages.login"))

    admins = (
        User.query.filter_by(role="admin")
        .order_by(User.first_name, User.last_name)
        .all()
    )

    return render_template(
        "super_admin/admin_management.html",
        admins=admins,
        user=actor,
        active_page="admin_management",
    )


@pages_bp.route("/super-admin/admin-management/add", methods=["GET", "POST"])
def admin_management_add():
    actor = _require_super_admin()

    if not actor:
        flash("Super Admin access is required.", "danger")
        return redirect(url_for("pages.login"))

    hospitals = Hospital.query.order_by(Hospital.hospital_name).all()

    if request.method == "POST":
        first_name = (request.form.get("first_name") or "").strip()
        last_name = (request.form.get("last_name") or "").strip()
        email = (request.form.get("email") or "").strip().lower()
        mobile = (request.form.get("mobile") or "").strip()
        hospital_id = (request.form.get("hospital_id") or "").strip()

        if not first_name or not last_name or not email or not hospital_id:
            flash("Name, email and hospital are required.", "danger")
            return render_template(
                "super_admin/admin_form.html",
                admin=None,
                hospitals=hospitals,
            )

        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            flash("Enter a valid email address.", "danger")
            return render_template(
                "super_admin/admin_form.html",
                admin=None,
                hospitals=hospitals,
            )

        hospital = db.session.get(Hospital, hospital_id)

        if not hospital:
            flash("Select a valid hospital.", "danger")
            return render_template(
                "super_admin/admin_form.html",
                admin=None,
                hospitals=hospitals,
            )

        duplicate = User.query.filter(
            func.lower(User.email) == email
        ).first()

        if duplicate:
            flash("An account with this email already exists.", "danger")
            return render_template(
                "super_admin/admin_form.html",
                admin=None,
                hospitals=hospitals,
            )

        admin = User(
            role="admin",
            first_name=first_name,
            last_name=last_name,
            email=email,
            mobile=mobile or None,
            hospital_id=hospital.id,
            is_verified=False,
        )

        # Store only a hash; the password is not sent by email.
        admin.set_password(uuid.uuid4().hex)

        try:
            db.session.add(admin)
            db.session.flush()

            activation_token = generate_activation_token(admin)

            activation_path = url_for(
                "pages.admin_activate",
                token=activation_token,
            )

            activation_url = f"http://127.0.0.1:5000{activation_path}"

            send_activation_email(admin, activation_url)
            db.session.commit()

        except Exception:
            db.session.rollback()
            current_app.logger.exception(
                "Failed to create Admin account or send activation email."
            )
            flash(
                "Admin account was not created because the operation failed. "
                "Check the server log for details.",
                "danger",
            )
            return render_template(
                "super_admin/admin_form.html",
                admin=None,
                hospitals=hospitals,
            )
        flash("Admin created. Activation email sent.", "success")
        return redirect(url_for("pages.admin_management"))

    return render_template(
        "super_admin/admin_form.html",
        admin=None,
        hospitals=hospitals,
    )

@pages_bp.route("/super-admin/admin-management/<admin_id>")
def admin_management_view(admin_id):
    actor = _require_super_admin()

    if not actor:
        flash("Super Admin access is required.", "danger")
        return redirect(url_for("pages.login"))

    admin = User.query.filter_by(
        id=admin_id,
        role="admin",
    ).first_or_404()

    return render_template(
        "super_admin/admin_view.html",
        admin=admin,
    )


@pages_bp.route(
    "/super-admin/admin-management/<admin_id>/edit",
    methods=["GET", "POST"],
)
def admin_management_edit(admin_id):
    actor = _require_super_admin()

    if not actor:
        flash("Super Admin access is required.", "danger")
        return redirect(url_for("pages.login"))

    admin = User.query.filter_by(
        id=admin_id,
        role="admin",
    ).first_or_404()

    hospitals = Hospital.query.order_by(Hospital.hospital_name).all()

    if request.method == "POST":
        first_name = (request.form.get("first_name") or "").strip()
        last_name = (request.form.get("last_name") or "").strip()
        email = (request.form.get("email") or "").strip().lower()
        mobile = (request.form.get("mobile") or "").strip()
        hospital_id = (request.form.get("hospital_id") or "").strip()

        if not first_name or not last_name or not email or not hospital_id:
            flash("Name, email and hospital are required.", "danger")
            return render_template(
                "super_admin/admin_form.html",
                admin=admin,
                hospitals=hospitals,
            )

        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            flash("Enter a valid email address.", "danger")
            return render_template(
                "super_admin/admin_form.html",
                admin=admin,
                hospitals=hospitals,
            )

        hospital = db.session.get(Hospital, hospital_id)

        if not hospital:
            flash("Select a valid hospital.", "danger")
            return render_template(
                "super_admin/admin_form.html",
                admin=admin,
                hospitals=hospitals,
            )

        duplicate = User.query.filter(
            func.lower(User.email) == email,
            User.id != admin.id,
        ).first()

        if duplicate:
            flash("That email is already used by another account.", "danger")
            return render_template(
                "super_admin/admin_form.html",
                admin=admin,
                hospitals=hospitals,
            )

        try:
            admin.first_name = first_name
            admin.last_name = last_name
            admin.email = email
            admin.mobile = mobile or None
            admin.hospital_id = hospital.id

            db.session.commit()

        except IntegrityError:
            db.session.rollback()
            flash("The changes conflict with existing account data.", "danger")
            return render_template(
                "super_admin/admin_form.html",
                admin=admin,
                hospitals=hospitals,
            )
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Admin update failed.")
            flash("Could not update this Admin.", "danger")
            return render_template(
                "super_admin/admin_form.html",
                admin=admin,
                hospitals=hospitals,
            )

        flash("Admin details updated.", "success")
        return redirect(
            url_for("pages.admin_management_view", admin_id=admin.id)
        )

    return render_template(
        "super_admin/admin_form.html",
        admin=admin,
        hospitals=hospitals,
    )


@pages_bp.route(
    "/super-admin/admin-management/<admin_id>/delete",
    methods=["POST"],
)
def admin_management_delete(admin_id):
    actor = _require_super_admin()

    if not actor:
        flash("Super Admin access is required.", "danger")
        return redirect(url_for("pages.login"))

    admin = User.query.filter_by(
        id=admin_id,
        role="admin",
    ).first_or_404()

    if admin.id == actor.id:
        flash("You cannot delete your own account here.", "danger")
        return redirect(url_for("pages.admin_management"))

    try:
        # Preserve audit history while removing the user association.
        AuditLog.query.filter_by(user_id=admin.id).update(
            {AuditLog.user_id: None},
            synchronize_session=False,
        )

        # These records are tied to the account and have non-null user IDs.
        Notification.query.filter_by(user_id=admin.id).delete(
            synchronize_session=False
        )
        LoginHistory.query.filter_by(user_id=admin.id).delete(
            synchronize_session=False
        )

        # Setting is a one-to-one relationship with delete-orphan configured.
        if admin.setting:
            db.session.delete(admin.setting)

        db.session.delete(admin)
        db.session.commit()

    except Exception:
        db.session.rollback()
        current_app.logger.exception("Admin deletion failed.")
        flash(
            "Could not delete this Admin. Related database records may "
            "require additional handling.",
            "danger",
        )
        return redirect(url_for("pages.admin_management"))

    flash("Admin account deleted.", "success")
    return redirect(url_for("pages.admin_management"))


@pages_bp.route("/admin/activate/<token>", methods=["GET", "POST"])
def admin_activate(token):
    admin, state = load_activation_user(
        token,
        allowed_roles=("admin",),
    )

    if state == "expired":
        return render_template(
            "auth/activate_account.html",
            invalid=True,
            error="This activation link has expired.",
        )

    if not admin:
        return render_template(
            "auth/activate_account.html",
            invalid=True,
            error="This activation link is invalid or has already been used.",
        )

    if request.method == "POST":
        new_password = request.form.get("new_password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        problem = None

        if len(new_password) < 8:
            problem = "Password must be at least 8 characters long."
        elif not re.search(r"[A-Z]", new_password):
            problem = "Password must include an uppercase letter."
        elif not re.search(r"[a-z]", new_password):
            problem = "Password must include a lowercase letter."
        elif not re.search(r"\d", new_password):
            problem = "Password must include a number."
        elif new_password != confirm_password:
            problem = "Passwords do not match."

        if problem:
            return render_template(
                "auth/activate_account.html",
                error=problem,
            )

        try:
            admin.set_password(new_password)
            admin.is_verified = True
            db.session.commit()
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Admin activation failed.")
            return render_template(
                "auth/activate_account.html",
                error="We couldn't activate your account. Please try again.",
            )

        return render_template(
            "auth/activate_account.html",
            done=True,
        )

    return render_template("auth/activate_account.html")