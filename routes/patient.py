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

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from werkzeug.security import generate_password_hash

from database import db
from models import (
    User,
    Patient,
    Doctor,
    HealthData,
    HealthRing,
    Appointment,
    Report,
    Prescription,
    AIInsight,
    Notification
)
from utils import get_hospital_scope


patient_bp = Blueprint(
    "patient",
    __name__,
    url_prefix="/patient"
)


# ==========================================================
# Patient Code Generator
# ==========================================================

def generate_patient_code(hospital_id=None):
    """
    Generate the next available patient code for a hospital:
    PAT001, PAT002, PAT003, ...

    Numbering is per hospital, so every hospital starts at PAT001.
    Without a hospital (super admin) the numbering is for patients
    that do not belong to a hospital.

    Existing patient codes are preserved.
    """

    query = db.session.query(
        Patient.patient_code
    ).filter(
        Patient.patient_code.like("PAT%")
    )

    if hospital_id:
        query = query.filter(Patient.hospital_id == hospital_id)
    else:
        query = query.filter(Patient.hospital_id.is_(None))

    used_numbers = set()

    for (code,) in query.all():
        if code and code.startswith("PAT"):
            suffix = code[3:]

            if suffix.isdigit():
                used_numbers.add(int(suffix))

    number = 1

    while number in used_numbers:
        number += 1

    return f"PAT{number:03d}"



# ==========================================================
# Patient List
# ==========================================================

@patient_bp.route("/")
def patient_list():
    scope = get_hospital_scope()

    if scope.is_admin:
        if scope.unassigned:
            patients = []
            doctors = []
        else:
            patients = (
                Patient.query
                .filter(Patient.id.in_(scope.patient_ids))
                .order_by(Patient.created_at.desc())
                .all()
            )
            doctors = (
                Doctor.query
                .filter(
                    Doctor.hospital_id == scope.hospital_id,
                    Doctor.status == "active"
                )
                .all()
            )
    else:
        patients = Patient.query.order_by(
            Patient.created_at.desc()
        ).all()
        doctors = Doctor.query.filter_by(
            status="active"
        ).all()

    generated_patient_code = generate_patient_code(scope.hospital_id if scope.is_admin else None)

    return render_template(
        "patient/patient_list.html",
        patients=patients,
        doctors=doctors,
        generated_patient_code=generated_patient_code
    )
# ==========================================================
# Add Patient
# ==========================================================

@patient_bp.route("/add", methods=["GET", "POST"])
def patient_add():
    scope = get_hospital_scope()

    if scope.is_admin:
        if scope.unassigned:
            flash("You must be assigned to a hospital to add patients.", "danger")
            return redirect(url_for("patient.patient_list"))
        doctors = Doctor.query.filter(
            Doctor.hospital_id == scope.hospital_id,
            Doctor.status == "active"
        ).all()
    else:
        doctors = Doctor.query.filter_by(
            status="active"
        ).all()

    if request.method == "POST":

        generated_patient_code = None

        try:
            # Generate the patient code on the backend.
            # Do not trust a code submitted by the browser.
            generated_patient_code = generate_patient_code(scope.hospital_id if scope.is_admin else None)

            assigned_doctor_id = request.form.get("assigned_doctor_id") or None
            if scope.is_admin and assigned_doctor_id:
                doc = Doctor.query.get(assigned_doctor_id)
                if not doc or doc.hospital_id != scope.hospital_id:
                    flash("Selected doctor does not belong to your hospital.", "danger")
                    return render_template(
                        "patient/patient_add.html",
                        doctors=doctors,
                        generated_patient_code=generated_patient_code
                    )

            # ---------------- User ----------------

            user = User(
                role="patient",
                first_name=request.form["first_name"],
                last_name=request.form["last_name"],
                email=request.form["email"],
                mobile=request.form.get("mobile"),
                gender=request.form.get("gender"),
                address=request.form.get("address"),
                hospital_id=scope.hospital_id if scope.is_admin else None,
                is_verified=True
            )

            user.password_hash = generate_password_hash(
                "Patient@123"
            )

            db.session.add(user)

            # Flush is inside the try block so database errors
            # are handled by the exception handlers below.
            db.session.flush()

            # ---------------- Patient ----------------

            patient = Patient(
                user_id=user.id,
                patient_code=generated_patient_code,
                hospital_id=scope.hospital_id if scope.is_admin else None,
                blood_group=request.form.get("blood_group"),
                height=request.form.get("height") or None,
                weight=request.form.get("weight") or None,
                emergency_contact_name=request.form.get(
                    "emergency_contact_name"
                ),
                emergency_contact_phone=request.form.get(
                    "emergency_contact_phone"
                ),
                medical_history=request.form.get(
                    "medical_history"
                ),
                allergies=request.form.get("allergies"),
                assigned_doctor_id=assigned_doctor_id,
                status=request.form.get("status", "active")
            )

            db.session.add(patient)
            db.session.commit()

            flash(
                "Patient added successfully.",
                "success"
            )

            return redirect(
                url_for("patient.patient_list")
            )

        except IntegrityError:
            db.session.rollback()

            flash(
                "Could not add patient. Email or patient code "
                "may already be in use. Please try again.",
                "danger"
            )

        except SQLAlchemyError:
            db.session.rollback()

            flash(
                "An unexpected database error occurred "
                "while adding the patient.",
                "danger"
            )

        return render_template(
            "patient/patient_add.html",
            doctors=doctors,
            generated_patient_code=(
                generated_patient_code
                if generated_patient_code
                else ""
            )
        )

    # ---------------- GET: Show Add Patient Form ----------------

    generated_patient_code = generate_patient_code(scope.hospital_id if scope.is_admin else None)

    return render_template(
        "patient/patient_add.html",
        doctors=doctors,
        generated_patient_code=generated_patient_code
    )


# ==========================================================
# View Patient
#
# Returns an HTML fragment (no sidebar/topbar).
# It is loaded into the View modal on the patient list page.
# ==========================================================

@patient_bp.route("/view/<string:id>")
def patient_view(id):

    patient = Patient.query.get_or_404(id)
    scope = get_hospital_scope()
    if not scope.can_access_patient(patient):
        abort(403)

    return render_template(
        "patient/_patient_view_partial.html",
        patient=patient
    )


# ==========================================================
# Edit Patient
# ==========================================================

@patient_bp.route("/edit/<string:id>", methods=["GET", "POST"])
def edit_patient(id):

    patient = Patient.query.get_or_404(id)
    scope = get_hospital_scope()

    if not scope.can_access_patient(patient):
        flash("Access denied. You do not have permission to edit this patient.", "danger")
        return redirect(url_for("patient.patient_list"))

    user = patient.user

    if scope.is_admin:
        doctors = Doctor.query.filter(
            Doctor.hospital_id == scope.hospital_id,
            Doctor.status == "active"
        ).all()
    else:
        doctors = Doctor.query.filter_by(
            status="active"
        ).all()

    if request.method == "POST":

        # ---- Basic required-field validation ----

        required_fields = {
            "first_name": "First name",
            "last_name": "Last name",
            "email": "Email",
            "patient_code": "Patient code",
        }

        missing = [
            label
            for field, label in required_fields.items()
            if not request.form.get(field, "").strip()
        ]

        if missing:
            flash(
                f"Please fill in the required field(s): "
                f"{', '.join(missing)}.",
                "danger"
            )

            return render_template(
                "patient/edit_patient.html",
                patient=patient,
                doctors=doctors
            )

        assigned_doctor_id = request.form.get("assigned_doctor_id") or None
        if scope.is_admin and assigned_doctor_id:
            doc = Doctor.query.get(assigned_doctor_id)
            if not doc or doc.hospital_id != scope.hospital_id:
                flash("Selected doctor does not belong to your hospital.", "danger")
                return render_template(
                    "patient/edit_patient.html",
                    patient=patient,
                    doctors=doctors
                )

        # ---------------- User Table ----------------

        user.first_name = request.form["first_name"]
        user.last_name = request.form["last_name"]
        user.email = request.form["email"]
        user.mobile = request.form.get("mobile")
        user.gender = request.form.get("gender")
        user.address = request.form.get("address")
        if scope.is_admin:
            user.hospital_id = scope.hospital_id
            patient.hospital_id = scope.hospital_id

        # ---------------- Patient Table ----------------

        patient.patient_code = request.form["patient_code"]
        patient.blood_group = request.form.get("blood_group")
        patient.height = request.form.get("height") or None
        patient.weight = request.form.get("weight") or None

        patient.emergency_contact_name = request.form.get(
            "emergency_contact_name"
        )

        patient.emergency_contact_phone = request.form.get(
            "emergency_contact_phone"
        )

        patient.medical_history = request.form.get(
            "medical_history"
        )

        patient.allergies = request.form.get("allergies")

        patient.assigned_doctor_id = assigned_doctor_id

        patient.status = request.form.get("status")

        try:
            db.session.commit()

        except IntegrityError:
            db.session.rollback()

            flash(
                "Update failed. Email or patient code may "
                "already be used by another patient.",
                "danger"
            )

            return render_template(
                "patient/edit_patient.html",
                patient=patient,
                doctors=doctors
            )

        except SQLAlchemyError:
            db.session.rollback()

            flash(
                "An unexpected error occurred while "
                "updating the patient.",
                "danger"
            )

            return render_template(
                "patient/edit_patient.html",
                patient=patient,
                doctors=doctors
            )

        flash(
            "Patient updated successfully.",
            "success"
        )

        return redirect(
            url_for("patient.patient_list")
        )

    return render_template(
        "patient/edit_patient.html",
        patient=patient,
        doctors=doctors
    )


# ==========================================================
# Delete Patient
# ==========================================================

@patient_bp.route("/delete/<string:id>", methods=["POST"])
def patient_delete(id):

    patient = Patient.query.get_or_404(id)
    scope = get_hospital_scope()

    if not scope.can_access_patient(patient):
        flash("Access denied. You do not have permission to delete this patient.", "danger")
        return redirect(url_for("patient.patient_list"))

    user = patient.user

    try:
        db.session.delete(patient)
        db.session.delete(user)
        db.session.commit()

        flash(
            "Patient deleted successfully.",
            "success"
        )

    except IntegrityError:
        db.session.rollback()

        flash(
            "This patient cannot be deleted because related "
            "records (appointments, reports, prescriptions, "
            "health data, etc.) still reference them. "
            "Remove or reassign those records first.",
            "danger"
        )

    except SQLAlchemyError:
        db.session.rollback()

        flash(
            "An unexpected error occurred while deleting "
            "the patient.",
            "danger"
        )

    return redirect(
        url_for("patient.patient_list")
    )


# ==========================================================
# Patient Dashboard
# ==========================================================

@patient_bp.route("/dashboard")
def dashboard():

    if "user" not in session:
        return redirect(
            url_for("pages.login")
        )

    if session["user"]["role"] != "patient":
        abort(403)

    patient = Patient.query.filter_by(
        user_id=session["user"]["id"]
    ).first()

    if patient is None:
        abort(404)

    latest_health = HealthData.query.filter_by(
        patient_id=patient.id
    ).order_by(
        HealthData.recorded_at.desc()
    ).first()

    health_history = HealthData.query.filter_by(
        patient_id=patient.id
    ).order_by(
        HealthData.recorded_at.desc()
    ).limit(30).all()

    ring = HealthRing.query.filter_by(
        patient_id=patient.id
    ).first()

    notifications = Notification.query.filter_by(
        user_id=session["user"]["id"]
    ).order_by(
        Notification.created_at.desc()
    ).all()

    appointments = Appointment.query.filter_by(
        patient_id=patient.id
    ).order_by(
        Appointment.appointment_date.asc(),
        Appointment.appointment_time.asc()
    ).all()

    reports = Report.query.filter_by(
        patient_id=patient.id
    ).order_by(
        Report.generated_at.desc()
    ).all()

    prescriptions = Prescription.query.filter_by(
        patient_id=patient.id
    ).all()

    ai_insights = AIInsight.query.filter_by(
        patient_id=patient.id
    ).order_by(
        AIInsight.created_at.desc()
    ).all()

    return render_template(
        "patient/patient_dashboard.html",
        patient=patient,
        latest_health=latest_health,
        ring=ring,
        appointments=appointments,
        reports=reports,
        prescriptions=prescriptions,
        ai_insights=ai_insights,
        notifications=notifications
    )