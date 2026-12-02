from datetime import datetime

from flask import (
    Blueprint,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session,
    abort
)

from database import db
from models import Patient, HealthRing, Doctor
from utils import get_hospital_scope


health_ring_bp = Blueprint(
    "health_ring",
    __name__,
    url_prefix="/health-ring"
)


# ==========================================================
# Helpers
# ==========================================================

def _parse_date(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None


def _parse_datetime(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M")
    except ValueError:
        return None


# ==========================================================
# Health Ring List
# ==========================================================

def _normalize_mac(value):
    """Trim, upper-case and format a band MAC as AA:BB:CC:DD:EE:FF.
    Anything that is not a 12-digit hex MAC (for example a phone-specific ID)
    is only trimmed and upper-cased.
    """
    cleaned = (value or "").strip().upper().replace(" ", "")
    digits = cleaned.replace(":", "").replace("-", "")
    if len(digits) == 12 and all(c in "0123456789ABCDEF" for c in digits):
        return ":".join(digits[i:i + 2] for i in range(0, 12, 2))
    return cleaned
@health_ring_bp.route("/")
def ring_list():
    scope = get_hospital_scope()

    if scope.is_admin:
        if scope.unassigned:
            rings = []
            patients = []
        else:
            rings = (
                HealthRing.query
                .filter(HealthRing.patient_id.in_(scope.patient_ids))
                .order_by(HealthRing.created_at.desc())
                .all()
            )
            patients = Patient.query.filter(
                Patient.id.in_(scope.patient_ids),
                Patient.status == "active"
            ).all()
    else:
        rings = HealthRing.query.order_by(
            HealthRing.created_at.desc()
        ).all()
        patients = Patient.query.filter_by(
            status="active"
        ).all()

    return render_template(
        "health_ring/ring_list.html",
        rings=rings,
        patients=patients
    )

# ==========================================================
# Add Health Ring
# ==========================================================

@health_ring_bp.route("/add", methods=["GET", "POST"])
def ring_add():
    scope = get_hospital_scope()

    if scope.is_admin:
        if scope.unassigned:
            flash("You must be assigned to a hospital to add health rings.", "danger")
            return redirect(url_for("health_ring.ring_list"))
        patients = Patient.query.filter(
            Patient.id.in_(scope.patient_ids),
            Patient.status == "active"
        ).all()
    else:
        patients = Patient.query.filter_by(
            status="active"
        ).all()

    if request.method == "POST":
        patient_id = request.form["patient_id"]
        if scope.is_admin:
            from models import Patient as PatientModel
            patient_valid = db.session.query(
                PatientModel.query.filter(
                    PatientModel.id == patient_id,
                    PatientModel.id.in_(scope.patient_ids)
                ).exists()
            ).scalar()
            if not patient_valid:
                flash("Selected patient does not belong to your hospital.", "danger")
                return redirect(url_for("health_ring.ring_list"))

        ring_serial_number = request.form["ring_serial_number"]
        mac_address = _normalize_mac(request.form["mac_address"])

        # ---------------- Duplicate Serial Number ----------------

        existing_serial = HealthRing.query.filter_by(
            ring_serial_number=ring_serial_number
        ).first()

        if existing_serial:
            flash("Ring Serial Number already exists.", "danger")
            return redirect(url_for("health_ring.ring_list"))

        # ---------------- Duplicate MAC Address ----------------

        existing_mac = HealthRing.query.filter_by(
            mac_address=mac_address
        ).first()

        if existing_mac:
            flash("MAC Address already exists.", "danger")
            return redirect(url_for("health_ring.ring_list"))

        # ---------------- Create Health Ring ----------------

        ring = HealthRing(
            patient_id=patient_id,
            ring_serial_number=ring_serial_number,
            model=request.form.get("model"),
            firmware_version=request.form.get("firmware_version"),
            mac_address=mac_address,
            battery_percentage=request.form.get("battery_percentage") or None,
            connection_status=request.form.get("connection_status", "offline"),
            last_sync=_parse_datetime(request.form.get("last_sync")),
            purchased_date=_parse_date(request.form.get("purchased_date")),
            warranty_expiry=_parse_date(request.form.get("warranty_expiry")),
            status=request.form.get("status", "active")
        )

        db.session.add(ring)
        db.session.commit()

        flash(
            "Health ring added successfully.",
            "success"
        )

        return redirect(
            url_for("health_ring.ring_list")
        )

    return render_template(
        "health_ring/ring_add.html",
        patients=patients
    )
# ==========================================================
# Edit Health Ring
# ==========================================================

@health_ring_bp.route("/edit/<string:id>", methods=["GET", "POST"])
def ring_edit(id):

    ring = HealthRing.query.get_or_404(id)
    scope = get_hospital_scope()

    if not scope.can_access_ring(ring):
        flash("Access denied. You do not have permission to edit this health ring.", "danger")
        return redirect(url_for("health_ring.ring_list"))

    if scope.is_admin:
        patients = Patient.query.filter(
            Patient.id.in_(scope.patient_ids),
            Patient.status == "active"
        ).all()
    else:
        patients = Patient.query.filter_by(
            status="active"
        ).all()

    if request.method == "POST":
        patient_id = request.form["patient_id"]
        if scope.is_admin:
            from models import Patient as PatientModel
            patient_valid = db.session.query(
                PatientModel.query.filter(
                    PatientModel.id == patient_id,
                    PatientModel.id.in_(scope.patient_ids)
                ).exists()
            ).scalar()
            if not patient_valid:
                flash("Selected patient does not belong to your hospital.", "danger")
                return redirect(url_for("health_ring.ring_edit", id=id))

        ring_serial_number = request.form["ring_serial_number"]
        mac_address = _normalize_mac(request.form["mac_address"])

        # ---------------- Duplicate Serial Number ----------------

        existing_serial = HealthRing.query.filter(
            HealthRing.ring_serial_number == ring_serial_number,
            HealthRing.id != id
        ).first()

        if existing_serial:
            flash("Ring Serial Number already exists.", "danger")
            return redirect(url_for("health_ring.ring_edit", id=id))

        # ---------------- Duplicate MAC Address ----------------

        existing_mac = HealthRing.query.filter(
            HealthRing.mac_address == mac_address,
            HealthRing.id != id
        ).first()

        if existing_mac:
            flash("MAC Address already exists.", "danger")
            return redirect(url_for("health_ring.ring_edit", id=id))

        # ---------------- Update Health Ring ----------------

        ring.patient_id = patient_id
        ring.ring_serial_number = ring_serial_number
        ring.model = request.form.get("model")
        ring.firmware_version = request.form.get("firmware_version")
        ring.mac_address = mac_address
        ring.battery_percentage = request.form.get("battery_percentage") or None
        ring.connection_status = request.form.get("connection_status")
        ring.last_sync = _parse_datetime(request.form.get("last_sync"))
        ring.purchased_date = _parse_date(request.form.get("purchased_date"))
        ring.warranty_expiry = _parse_date(request.form.get("warranty_expiry"))
        ring.status = request.form.get("status")

        db.session.commit()

        flash("Health ring updated successfully.", "success")

        if "user" in session and session["user"]["role"] == "doctor":
            return redirect(url_for("health_ring.doctor_health_ring_list"))

        return redirect(url_for("health_ring.ring_list"))

    return render_template(
        "health_ring/ring_edit.html",
        ring=ring,
        patients=patients
    )
# ==========================================================
# Delete Health Ring
# ==========================================================

@health_ring_bp.route("/delete/<string:id>", methods=["POST"])
def ring_delete(id):

    ring = HealthRing.query.get_or_404(id)
    scope = get_hospital_scope()

    if not scope.can_access_ring(ring):
        flash("Access denied. You do not have permission to delete this health ring.", "danger")
        return redirect(url_for("health_ring.ring_list"))

    db.session.delete(ring)
    db.session.commit()

    flash("Health ring deleted successfully.", "success")

    # Send doctors back to their own scoped list instead of the
    # admin-wide list, mirroring the redirect ring_edit already does.
    if "user" in session and session["user"]["role"] == "doctor":
        return redirect(url_for("health_ring.doctor_health_ring_list"))

    return redirect(url_for("health_ring.ring_list"))


# ==========================================================
# Doctor Health Ring List
# ==========================================================

@health_ring_bp.route("/doctor")
def doctor_health_ring_list():

    if "user" not in session:
        return redirect(url_for("pages.login"))

    if session["user"]["role"] != "doctor":
        abort(403)

    doctor = Doctor.query.filter_by(
        user_id=session["user"]["id"]
    ).first_or_404()

    rings = (
        HealthRing.query
        .join(Patient)
        .filter(Patient.assigned_doctor_id == doctor.id)
        .all()
    )

    return render_template(
        "doctor/doctor_health_ring_list.html",
        doctor=doctor,
        rings=rings
    )

# ==========================================================
# Ring Mapping (admin assigns a band MAC address to a patient)
# ==========================================================
def _mapping_role():
    user = session.get("user") or {}
    return session.get("role") or user.get("role")
@health_ring_bp.route("/mapping")
def ring_mapping():
    if _mapping_role() not in ("admin", "super_admin"):
        return redirect(url_for("pages.login"))
    scope = get_hospital_scope()
    unassigned = bool(scope.is_admin and getattr(scope, "unassigned", False))
    if scope.is_admin:
        if unassigned:
            patients = []
        else:
            patients = Patient.query.filter(
                Patient.id.in_(scope.patient_ids),
                Patient.status == "active",
            ).all()
    else:
        patients = Patient.query.filter_by(status="active").all()
    patients.sort(
        key=lambda p: ((p.user.first_name or "").lower() if p.user else "")
    )
    return render_template(
        "health_ring/ring_mapping.html",
        patients=patients,
        unassigned=unassigned,
    )
@health_ring_bp.route("/mapping/assign", methods=["POST"])
def ring_mapping_assign():
    if _mapping_role() not in ("admin", "super_admin"):
        return redirect(url_for("pages.login"))
    from sqlalchemy import func as sa_func
    back = redirect(url_for("health_ring.ring_mapping"))
    scope = get_hospital_scope()
    patient_id = (request.form.get("patient_id") or "").strip()
    mac = _normalize_mac(request.form.get("mac_address"))
    digits = mac.replace(":", "")
    if len(digits) != 12 or not all(c in "0123456789ABCDEF" for c in digits):
        flash("Enter a valid MAC address, for example AA:BB:CC:DD:EE:FF.", "danger")
        return back
    query = Patient.query.filter(
        Patient.id == patient_id, Patient.status == "active"
    )
    if scope.is_admin:
        if getattr(scope, "unassigned", False):
            flash("You must be assigned to a hospital first.", "danger")
            return back
        query = query.filter(Patient.id.in_(scope.patient_ids))
    patient = query.first()
    if not patient:
        flash("Selected patient does not belong to your hospital.", "danger")
        return back
    stored_key = sa_func.upper(
        sa_func.replace(
            sa_func.replace(sa_func.replace(HealthRing.mac_address, ":", ""), "-", ""),
            " ",
            "",
        )
    )
    ring = HealthRing.query.filter_by(patient_id=patient.id).first()
    clash = HealthRing.query.filter(stored_key == digits).first()
    # Same message whoever owns the MAC, so it does not reveal other patients.
    if clash and (ring is None or clash.id != ring.id):
        flash("This MAC address is already registered to another band.", "danger")
        return back
    serial = "BLE-" + digits
    try:
        if ring:
            ring.mac_address = mac
            taken = HealthRing.query.filter(
                HealthRing.ring_serial_number == serial,
                HealthRing.id != ring.id,
            ).first()
            if (ring.ring_serial_number or "").startswith("BLE-") and not taken:
                ring.ring_serial_number = serial
            ring.connection_status = "offline"
            flash("Band updated for this patient.", "success")
        else:
            if HealthRing.query.filter_by(ring_serial_number=serial).first():
                flash("This band is already registered.", "danger")
                return back
            db.session.add(
                HealthRing(
                    patient_id=patient.id,
                    ring_serial_number=serial,
                    mac_address=mac,
                    connection_status="offline",
                    status="active",
                )
            )
            flash("Band mapped to the patient.", "success")
        db.session.commit()
    except Exception:
        db.session.rollback()
        flash("Could not save the mapping. Please try again.", "danger")
    return back
