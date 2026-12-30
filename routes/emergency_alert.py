from flask import (
    Blueprint,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session,
    abort,
    jsonify,
)

from datetime import timedelta

from database import db
from models import (
    Patient,
    HealthRing,
    EmergencyAlert,
    Doctor,
    HealthData,
    Notification,
)
from utils import get_hospital_scope


emergency_alert_bp = Blueprint(
    "emergency_alert",
    __name__,
    url_prefix="/emergency-alert",
)


# ==========================================================
# Helpers
# ==========================================================

def _to_float_or_none(value):
    return value if value not in (None, "") else None


def _get_form_data(scope):
    """Return active patients and rings permitted by hospital scope."""

    patients = scope.filter_patients(
        Patient.query.filter_by(status="active")
    ).all()

    rings = scope.filter_rings(
        HealthRing.query.filter_by(status="active")
    ).all()

    return patients, rings


def _validate_alert_selection(scope, patient_id, ring_id):
    """Validate patient and optional ring against the user's scope."""

    patient = Patient.query.get(patient_id) if patient_id else None

    if not patient or patient.status != "active":
        return False, "Please select a valid active patient."

    if not scope.can_access_patient(patient):
        return False, "Access denied. Invalid patient selected for your hospital."

    if ring_id:
        ring = HealthRing.query.get(ring_id)

        if not ring or ring.status != "active":
            return False, "Please select a valid active health ring."

        if ring.patient_id != patient.id:
            return False, "The selected health ring does not belong to this patient."

        if not scope.can_access_ring(ring):
            return False, "Access denied. Invalid ring selected for your hospital."

    return True, None


# ==========================================================
# Emergency Alert List
# Keep endpoint name for existing sidebar links.
# ==========================================================

@emergency_alert_bp.route("/", endpoint="emergency_list")
def alert_list():
    scope = get_hospital_scope()

    alerts = scope.filter_alerts(
        EmergencyAlert.query
    ).order_by(
        EmergencyAlert.created_at.desc()
    ).all()

    patients, rings = _get_form_data(scope)

    return render_template(
        "emergency_alert/emergency_alert_list.html",
        alerts=alerts,
        patients=patients,
        rings=rings,
    )


# ==========================================================
# Add Emergency Alert
# ==========================================================

@emergency_alert_bp.route("/add", methods=["GET", "POST"])
def alert_add():
    scope = get_hospital_scope()

    if scope.unassigned:
        flash(
            "Access denied. Please contact system administrator "
            "to assign a hospital.",
            "danger",
        )
        return redirect(url_for("emergency_alert.emergency_list"))

    patients, rings = _get_form_data(scope)

    if request.method == "POST":
        patient_id = request.form.get("patient_id")
        ring_id = request.form.get("ring_id") or None

        valid, error_message = _validate_alert_selection(
            scope,
            patient_id,
            ring_id,
        )

        if not valid:
            flash(error_message, "danger")
            return redirect(url_for("emergency_alert.alert_add"))

        alert = EmergencyAlert(
            patient_id=patient_id,
            ring_id=ring_id,
            alert_type=request.form.get("alert_type"),
            severity=request.form.get("severity"),
            heart_rate=_to_float_or_none(request.form.get("heart_rate")),
            spo2=_to_float_or_none(request.form.get("spo2")),
            message=request.form.get("message"),
            latitude=_to_float_or_none(request.form.get("latitude")),
            longitude=_to_float_or_none(request.form.get("longitude")),
            status=request.form.get("status") or "active",
        )

        try:
            db.session.add(alert)
            db.session.commit()
        except Exception:
            db.session.rollback()
            flash("Unable to add the emergency alert. Please try again.", "danger")
            return redirect(url_for("emergency_alert.alert_add"))

        flash("Emergency alert added successfully.", "success")
        return redirect(url_for("emergency_alert.emergency_list"))

    return render_template(
        "emergency_alert/emergency_alert_add.html",
        patients=patients,
        rings=rings,
    )


# ==========================================================
# Edit Emergency Alert
# ==========================================================

@emergency_alert_bp.route("/edit/<string:id>", methods=["GET", "POST"])
def alert_edit(id):
    scope = get_hospital_scope()
    alert = EmergencyAlert.query.get_or_404(id)

    if not scope.can_access_alert(alert):
        flash(
            "Access denied. You do not have permission to access this emergency alert.",
            "danger",
        )
        return redirect(url_for("emergency_alert.emergency_list"))

    if scope.unassigned:
        flash(
            "Access denied. Please contact system administrator "
            "to assign a hospital.",
            "danger",
        )
        return redirect(url_for("emergency_alert.emergency_list"))

    patients, rings = _get_form_data(scope)

    if request.method == "POST":
        patient_id = request.form.get("patient_id")
        ring_id = request.form.get("ring_id") or None

        valid, error_message = _validate_alert_selection(
            scope,
            patient_id,
            ring_id,
        )

        if not valid:
            flash(error_message, "danger")
            return redirect(url_for("emergency_alert.alert_edit", id=id))

        alert.patient_id = patient_id
        alert.ring_id = ring_id
        alert.alert_type = request.form.get("alert_type")
        alert.severity = request.form.get("severity")
        alert.heart_rate = _to_float_or_none(request.form.get("heart_rate"))
        alert.spo2 = _to_float_or_none(request.form.get("spo2"))
        alert.message = request.form.get("message")
        alert.latitude = _to_float_or_none(request.form.get("latitude"))
        alert.longitude = _to_float_or_none(request.form.get("longitude"))
        alert.status = request.form.get("status") or alert.status

        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            flash("Unable to update the emergency alert. Please try again.", "danger")
            return redirect(url_for("emergency_alert.alert_edit", id=id))

        flash("Emergency alert updated successfully.", "success")
        return redirect(url_for("emergency_alert.emergency_list"))

    return render_template(
        "emergency_alert/emergency_alert_edit.html",
        alert=alert,
        patients=patients,
        rings=rings,
    )


# ==========================================================
# Delete Emergency Alert
# ==========================================================

@emergency_alert_bp.route("/delete/<string:id>", methods=["POST"])
def alert_delete(id):
    scope = get_hospital_scope()
    alert = EmergencyAlert.query.get_or_404(id)

    if not scope.can_access_alert(alert):
        flash(
            "Access denied. You do not have permission to delete this emergency alert.",
            "danger",
        )
        return redirect(url_for("emergency_alert.emergency_list"))

    try:
        db.session.delete(alert)
        db.session.commit()
    except Exception:
        db.session.rollback()
        flash("Unable to delete the emergency alert. Please try again.", "danger")
        return redirect(url_for("emergency_alert.emergency_list"))

    flash("Emergency alert deleted successfully.", "success")
    return redirect(url_for("emergency_alert.emergency_list"))


# ==========================================================
# Doctor Emergency Alert List
# ==========================================================

@emergency_alert_bp.route("/doctor")
def doctor_emergency_alert_list():
    if "user" not in session:
        return redirect(url_for("pages.login"))

    session_user = session.get("user") or {}

    if session_user.get("role") != "doctor":
        abort(403)

    doctor = Doctor.query.filter_by(
        user_id=session_user.get("id")
    ).first_or_404()

    alerts = (
        EmergencyAlert.query
        .join(Patient)
        .filter(Patient.assigned_doctor_id == doctor.id)
        .order_by(EmergencyAlert.created_at.desc())
        .all()
    )

    # Alerts saved without vitals (older SOS alerts) fall back to the patient's
    # real reading recorded in the 15 minutes up to the alert time. Nothing is
    # written to the database and nothing is estimated.
    vitals = {}
    for alert in alerts:
        if alert.created_at is None:
            continue
        found = {}
        for field, column in (
            ("heart_rate", HealthData.heart_rate),
            ("spo2", HealthData.spo2),
        ):
            if getattr(alert, field) is not None:
                continue
            row = (
                HealthData.query
                .filter(
                    HealthData.patient_id == alert.patient_id,
                    column.isnot(None),
                    HealthData.recorded_at <= alert.created_at,
                    HealthData.recorded_at >= alert.created_at - timedelta(minutes=15),
                )
                .order_by(HealthData.recorded_at.desc())
                .first()
            )
            if row is not None:
                found[field] = getattr(row, field)
        if found:
            vitals[alert.id] = found

    # Stored times are UTC; show them in India time (nothing is saved)
    for alert in alerts:
        alert.local_time = (
            alert.created_at + timedelta(hours=5, minutes=30)
            if alert.created_at else None
        )

    return render_template(
        "doctor/doctor_emergency_alert_list.html",
        doctor=doctor,
        alerts=alerts,
        vitals=vitals,
    )


# ==========================================================
# Doctor: Acknowledge / Resolve (AJAX, JSON)
# ==========================================================

def _doctor_alert_status_update(alert_id, new_status, allowed_from):
    """Shared logic for acknowledge / resolve. Returns (json_response, http_code)."""
    if "user" not in session:
        return jsonify(description="Session expired. Please log in again."), 401

    session_user = session.get("user") or {}
    if session_user.get("role") != "doctor":
        return jsonify(description="Not allowed."), 403

    doctor = Doctor.query.filter_by(user_id=session_user.get("id")).first()
    if doctor is None:
        return jsonify(description="Doctor profile not found."), 404

    alert = (
        EmergencyAlert.query
        .join(Patient)
        .filter(
            EmergencyAlert.id == alert_id,
            Patient.assigned_doctor_id == doctor.id,
        )
        .first()
    )
    if alert is None:
        return jsonify(description="Alert not found."), 404

    if alert.status not in allowed_from:
        return jsonify(
            description=f"Alert is already {alert.status}.",
            status=alert.status,
        ), 409

    try:
        alert.status = new_status
        db.session.commit()
    except Exception:
        db.session.rollback()
        return jsonify(description="Unable to update the alert. Please try again."), 500

    return jsonify(success=True, status=new_status), 200


@emergency_alert_bp.route("/doctor/<string:alert_id>/acknowledge", methods=["POST"])
def doctor_alert_acknowledge(alert_id):
    return _doctor_alert_status_update(alert_id, "acknowledged", ("active",))


@emergency_alert_bp.route("/doctor/<string:alert_id>/resolve", methods=["POST"])
def doctor_alert_resolve(alert_id):
    return _doctor_alert_status_update(alert_id, "resolved", ("active", "acknowledged"))


# SOS notification click: open the alert that created this notification.
# Both rows are saved together, so match on text + time (no new column).
@emergency_alert_bp.route("/doctor/from-notification/<string:notification_id>")
def doctor_alert_from_notification(notification_id):
    if "user" not in session:
        return redirect(url_for("pages.login"))

    session_user = session.get("user") or {}

    if session_user.get("role") != "doctor":
        abort(403)

    doctor = Doctor.query.filter_by(
        user_id=session_user.get("id")
    ).first_or_404()

    notification = Notification.query.filter_by(
        id=notification_id,
        user_id=session_user.get("id")
    ).first_or_404()

    if not notification.is_read:
        notification.is_read = True
        db.session.commit()

    match = None

    if notification.created_at:
        window = timedelta(minutes=2)
        candidates = (
            EmergencyAlert.query
            .join(Patient)
            .filter(
                Patient.assigned_doctor_id == doctor.id,
                EmergencyAlert.created_at >= notification.created_at - window,
                EmergencyAlert.created_at <= notification.created_at + window,
            )
            .all()
        )

        text = notification.message or ""
        matches = []

        for a in candidates:
            if a.alert_type == "Family SOS":
                code = a.patient.patient_code or a.patient.id
                same = text.endswith(f"for patient {code}.")
            else:
                same = text == f"{a.alert_type} ({a.severity}). {a.message}"

            if same:
                matches.append(a)

        if matches:
            match = min(
                matches,
                key=lambda a: abs(a.created_at - notification.created_at)
            )

    return redirect(url_for(
        "emergency_alert.doctor_emergency_alert_list",
        alert=match.id if match else None
    ))
