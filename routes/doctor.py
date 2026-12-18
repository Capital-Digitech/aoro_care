from flask import (
    Blueprint,
    current_app,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session
)

import re
import secrets
import uuid

from werkzeug.security import generate_password_hash, check_password_hash

from database import db
from models import (
    User, Doctor, Hospital, DoctorPatient, Appointment,
    Prescription, Report, Patient, Notification, AuditLog, LoginHistory,
    Setting
)
from utils import (
    generate_activation_token,
    load_activation_user,
    send_activation_email,
    get_hospital_scope,
)
from routes.settings import get_or_create_user_setting, get_system_settings

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Single source of truth for the Specialization dropdowns (add, edit and the
# list filter) so the three can never drift apart again.
SPECIALIZATIONS = [
    "Cardiology",
    "Neurology",
    "Orthopedics",
    "Pediatrics",
    "Dermatology",
    "General Medicine",
    "Oncology",
    "Gynecology",
]


def _admin_only():
    """Return a redirect response unless an admin / super admin is signed in."""
    if session.get("role") not in ("admin", "super_admin"):
        return redirect(url_for("pages.login"))
    return None


def _specialization_problem(value, current=None):
    """Return an error message for a bad specialization, else None.

    A doctor saved earlier with a value outside the list may keep it
    (``current``) so editing other fields does not force a change.
    """
    if not value:
        return "Specialization is required."
    if value not in SPECIALIZATIONS and value != current:
        return "Please choose a valid specialization."
    return None


doctor_bp = Blueprint(
    "doctor",
    __name__,
    url_prefix="/doctor"
)

# ==========================================================
# Doctor Code Generator
# ==========================================================

def generate_doctor_code(hospital_id):
    """
    Generate the next available doctor code for a hospital:
    DOC001, DOC002, DOC003, ...

    Numbering is per hospital, so every hospital starts at DOC001.
    Existing doctor codes are preserved.
    """

    used_numbers = set()

    if hospital_id:
        rows = db.session.query(Doctor.doctor_code).filter(
            Doctor.hospital_id == hospital_id,
            Doctor.doctor_code.like("DOC%")
        ).all()

        for (code,) in rows:
            suffix = (code or "")[3:]

            if suffix.isdigit():
                used_numbers.add(int(suffix))

    number = 1

    while number in used_numbers:
        number += 1

    return f"DOC{number:03d}"



# ==========================================================
# Doctor My Profile
# ==========================================================

@doctor_bp.app_context_processor
def _inject_specializations():
    return {"SPECIALIZATIONS": SPECIALIZATIONS}


@doctor_bp.route("/my-profile")
def doctor_my_profile():

    user_id = session.get("user_id")

    if not user_id or session.get("role") != "doctor":
        return redirect(url_for("pages.login"))

    doctor = Doctor.query.filter_by(user_id=user_id).first()

    if not doctor:
        flash("Doctor profile not found.", "danger")
        return redirect(url_for("pages.doctor_dashboard"))

    return render_template(
        "doctor/doctor_my_profile.html",
        doctor=doctor
    )

# ==========================================================
# Doctor Edit My Profile
# ==========================================================

@doctor_bp.route("/my-profile/edit", methods=["GET", "POST"])
def doctor_edit_my_profile():

    user_id = session.get("user_id")

    if not user_id or session.get("role") != "doctor":
        return redirect(url_for("pages.login"))

    doctor = Doctor.query.filter_by(user_id=user_id).first()

    if not doctor:
        flash("Doctor profile not found.", "danger")
        return redirect(url_for("pages.doctor_dashboard"))

    if request.method == "POST":

        # Personal Information
        doctor.user.first_name = (request.form.get("first_name") or "").strip()
        doctor.user.last_name = (request.form.get("last_name") or "").strip()
        doctor.user.email = (request.form.get("email") or "").strip()
        doctor.user.mobile = (request.form.get("mobile") or "").strip()
        doctor.user.gender = (request.form.get("gender") or "").strip()
        doctor.user.address = (request.form.get("address") or "").strip()

        # Professional Information
        doctor.specialization = (request.form.get("specialization") or "").strip() or None
        doctor.qualification = (request.form.get("qualification") or "").strip() or None

        experience = (request.form.get("experience_years") or "").strip()
        doctor.experience_years = int(experience) if experience.isdigit() else None

        doctor.medical_license = (request.form.get("medical_license") or "").strip() or None

        fee = (request.form.get("consultation_fee") or "").strip()
        doctor.consultation_fee = float(fee) if fee else None

        doctor.available_days = (request.form.get("available_days") or "").strip() or None
        doctor.available_time = (request.form.get("available_time") or "").strip() or None
        doctor.about = (request.form.get("about") or "").strip() or None

        db.session.commit()

        flash("Profile updated successfully!", "success")

        return redirect(url_for("doctor.doctor_my_profile"))

    return render_template(
        "doctor/doctor_edit_my_profile.html",
        doctor=doctor
    )

# ==========================================================
# Doctor List
# ==========================================================

@doctor_bp.route("/")
def doctor_list():
    scope = get_hospital_scope()

    if scope.is_admin:
        if scope.unassigned:
            doctors = []
            hospitals = []
            total_doctors = 0
            active_doctors = 0
            total_specializations = 0
        else:
            doctors = Doctor.query.filter(Doctor.hospital_id == scope.hospital_id).all()
            hospitals = [scope.hospital] if scope.hospital else []
            total_doctors = len(doctors)
            active_doctors = Doctor.query.filter(
                Doctor.hospital_id == scope.hospital_id,
                Doctor.status == "active"
            ).count()
            total_specializations = db.session.query(
                Doctor.specialization
            ).filter(
                Doctor.hospital_id == scope.hospital_id,
                Doctor.specialization.isnot(None),
                Doctor.specialization != ""
            ).distinct().count()
    else:
        doctors = Doctor.query.all()
        hospitals = Hospital.query.all()
        total_doctors = len(doctors)
        active_doctors = Doctor.query.filter_by(
            status="active"
        ).count()
        total_specializations = db.session.query(
            Doctor.specialization
        ).filter(
            Doctor.specialization.isnot(None),
            Doctor.specialization != ""
        ).distinct().count()

    total_patients_treated = 0

    generated_doctor_code = (
        generate_doctor_code(scope.hospital_id)
        if scope.is_admin and not scope.unassigned
        else ""
    )

    return render_template(
        "doctor/doctor_list.html",
        generated_doctor_code=generated_doctor_code,
        doctors=doctors,
        hospitals=hospitals,
        total_doctors=total_doctors,
        active_doctors=active_doctors,
        total_specializations=total_specializations,
        total_patients_treated=total_patients_treated
    )



# ==========================================================
# Add Doctor
# ==========================================================

@doctor_bp.route(
    "/add",
    methods=["GET", "POST"]
)
def doctor_add():

    denied = _admin_only()
    if denied:
        return denied

    scope = get_hospital_scope()
    if scope.is_admin and scope.unassigned:
        flash("You must be assigned to a hospital to add doctors.", "danger")
        return redirect(url_for("doctor.doctor_list"))

    hospitals = [scope.hospital] if (scope.is_admin and scope.hospital) else Hospital.query.all()

    if request.method == "POST":

        # --------------------------------------------------
        # Read form values
        # --------------------------------------------------

        first_name = (request.form.get("first_name") or "").strip()
        last_name = (request.form.get("last_name") or "").strip()
        email = (request.form.get("email") or "").strip().lower()
        mobile = (request.form.get("mobile") or "").strip()
        gender = (request.form.get("gender") or "").strip()
        address = (request.form.get("address") or "").strip()

        hospital_id = scope.hospital_id if scope.is_admin else (request.form.get("hospital_id") or None)

        specialization = (request.form.get("specialization") or "").strip()
        qualification = (request.form.get("qualification") or "").strip()
        medical_license = (request.form.get("medical_license") or "").strip()
        about = (request.form.get("about") or "").strip()
        available_days = (request.form.get("available_days") or "").strip()
        available_time = (request.form.get("available_time") or "").strip()

        status = (request.form.get("status") or "active").strip()
        if status not in ("active", "inactive"):
            status = "active"

        experience_value = (
            request.form.get("experience_years") or ""
        ).strip()

        consultation_fee_value = (
            request.form.get("consultation_fee") or ""
        ).strip()

        try:

            # --------------------------------------------------
            # Required field validation
            # --------------------------------------------------

            if not first_name:
                flash("First name is required.", "danger")
                return render_template(
                    "doctor/add_doctor.html",
                    hospitals=hospitals
                )

            if not last_name:
                flash("Last name is required.", "danger")
                return render_template(
                    "doctor/add_doctor.html",
                    hospitals=hospitals
                )

            if not email:
                flash("Email is required.", "danger")
                return render_template(
                    "doctor/add_doctor.html",
                    hospitals=hospitals
                )

            if not EMAIL_REGEX.match(email):
                flash("Please enter a valid email address.", "danger")
                return render_template(
                    "doctor/add_doctor.html",
                    hospitals=hospitals
                )

            spec_problem = _specialization_problem(specialization)
            if spec_problem:
                flash(spec_problem, "danger")
                return render_template(
                    "doctor/add_doctor.html",
                    hospitals=hospitals
                )

            if not hospital_id:
                flash("Please select a hospital.", "danger")
                return render_template(
                    "doctor/add_doctor.html",
                    hospitals=hospitals
                )

            # --------------------------------------------------
            # Verify hospital exists
            # --------------------------------------------------

            hospital = Hospital.query.get(hospital_id)

            if not hospital:
                flash("Selected hospital was not found.", "danger")
                return render_template(
                    "doctor/add_doctor.html",
                    hospitals=hospitals
                )

            # --------------------------------------------------
            # Duplicate email check
            # --------------------------------------------------

            existing_user = User.query.filter_by(
                email=email
            ).first()

            if existing_user:
                old_doc = Doctor.query.filter_by(user_id=existing_user.id).first()
                if (
                    old_doc
                    and old_doc.status == "inactive"
                    and scope.can_access_doctor(old_doc)
                ):
                    flash(
                        f"Dr. {existing_user.first_name} {existing_user.last_name} "
                        f"({old_doc.doctor_code or 'no code'}) was deactivated earlier "
                        "and uses this email. Use the Reactivate button in the "
                        "Doctor list instead of adding a new record.",
                        "warning"
                    )
                else:
                    flash(
                        "A user with this email already exists.",
                        "danger"
                    )
                return render_template(
                    "doctor/add_doctor.html",
                    hospitals=hospitals
                )

            # --------------------------------------------------
            # Doctor code is generated here, never taken from the browser
            # --------------------------------------------------

            doctor_code = generate_doctor_code(hospital.id)

            # --------------------------------------------------
            # Numeric fields
            # --------------------------------------------------

            if experience_value:
                try:
                    experience_years = int(experience_value)

                    if experience_years < 0:
                        raise ValueError

                except ValueError:
                    flash(
                        "Experience years must be a valid non-negative number.",
                        "danger"
                    )
                    return render_template(
                        "doctor/add_doctor.html",
                        hospitals=hospitals
                    )
            else:
                experience_years = None

            if consultation_fee_value:
                try:
                    consultation_fee = float(
                        consultation_fee_value
                    )

                    if consultation_fee < 0:
                        raise ValueError

                except ValueError:
                    flash(
                        "Consultation fee must be a valid non-negative number.",
                        "danger"
                    )
                    return render_template(
                        "doctor/add_doctor.html",
                        hospitals=hospitals
                    )
            else:
                consultation_fee = None

            # --------------------------------------------------
            # Create User
            # --------------------------------------------------

            user = User(
                role="doctor",
                first_name=first_name,
                last_name=last_name,
                email=email,
                mobile=mobile or None,
                gender=gender or None,
                address=address or None,
                hospital_id=hospital.id,
                is_verified=True
            )

            # No usable password yet: the doctor sets it through the
            # activation link emailed below.
            user.password_hash = generate_password_hash(
                secrets.token_urlsafe(32)
            )

            db.session.add(user)

            # Generate user.id before creating Doctor
            db.session.flush()

            # --------------------------------------------------
            # Create Doctor
            # --------------------------------------------------

            doctor = Doctor(
                user_id=user.id,
                hospital_id=hospital.id,
                doctor_code=doctor_code,
                specialization=specialization or None,
                qualification=qualification or None,
                experience_years=experience_years,
                medical_license=medical_license or None,
                consultation_fee=consultation_fee,
                about=about or None,
                available_days=available_days or None,
                available_time=available_time or None,
                status=status or "active"
            )

            db.session.add(doctor)

            # --------------------------------------------------
            # Send activation email, then commit User + Doctor together.
            # If the email cannot be sent nothing is saved.
            # --------------------------------------------------

            db.session.flush()

            activation_url = url_for(
                "doctor.doctor_activate",
                token=generate_activation_token(user),
                _external=True
            )

            try:
                send_activation_email(user, activation_url)
            except Exception as mail_exc:
                db.session.rollback()
                current_app.logger.exception(
                    "Failed to send doctor activation email."
                )
                flash(
                    "Doctor was not created because the activation email "
                    "could not be sent "
                    f"({type(mail_exc).__name__}). Check the server log "
                    "and the mail settings, then try again.",
                    "danger"
                )
                return render_template(
                    "doctor/add_doctor.html",
                    hospitals=hospitals
                )

            db.session.commit()

            flash(
                "Doctor added successfully! An activation email has been "
                "sent so the doctor can set a password.",
                "success"
            )

            return redirect(
                url_for("doctor.doctor_list")
            )

        except Exception as e:

            db.session.rollback()

            current_app.logger.exception("Unable to add doctor.")
            flash(
                "Unable to add doctor. Please try again.",
                "danger"
            )

            return render_template(
                "doctor/add_doctor.html",
                hospitals=hospitals
            )

    return render_template(
        "doctor/add_doctor.html",
        hospitals=hospitals,
        generated_doctor_code=(
            generate_doctor_code(scope.hospital_id) if scope.is_admin else ""
        )
    )




# ==========================================================
# Reactivate a deactivated doctor (returning after a break)
# ==========================================================

@doctor_bp.route("/reactivate/<string:id>", methods=["POST"])
def doctor_reactivate(id):
    denied = _admin_only()
    if denied:
        return denied

    scope = get_hospital_scope()
    doctor = Doctor.query.get_or_404(id)

    if not scope.can_access_doctor(doctor):
        flash("Access denied. You do not have permission to reactivate this doctor.", "danger")
        return redirect(url_for("doctor.doctor_list"))

    if doctor.status != "inactive":
        flash("Only deactivated doctors can be reactivated.", "warning")
        return redirect(url_for("doctor.doctor_list"))

    user = doctor.user
    if user is None:
        flash("Doctor account not found.", "danger")
        return redirect(url_for("doctor.doctor_list"))

    try:
        # Old password must not work after a long break: replace it with an
        # unusable one; the doctor sets a new password via the emailed link.
        user.password_hash = generate_password_hash(secrets.token_urlsafe(32))
        user.is_verified = True
        doctor.status = "active"
        db.session.flush()

        activation_url = url_for(
            "doctor.doctor_activate",
            token=generate_activation_token(user),
            _external=True
        )
        send_activation_email(user, activation_url, reactivated=True)

        db.session.add(AuditLog(
            user_id=(session.get("user") or {}).get("id") or session.get("user_id"),
            action="doctor_reactivated",
            table_name="doctors",
            record_id=doctor.id,
            description=(
                f"Reactivated Dr. {user.first_name} {user.last_name} "
                f"({doctor.doctor_code})"
            ),
            ip_address=request.remote_addr
        ))
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        current_app.logger.exception("Doctor reactivation failed.")
        flash(
            "Could not reactivate the doctor "
            f"({type(exc).__name__}). Nothing was changed. "
            "Check the server log and mail settings, then try again.",
            "danger"
        )
        return redirect(url_for("doctor.doctor_list"))

    flash(
        "Doctor reactivated. An email was sent so they can set a new password. "
        "Please review their details below (license, fee, hospital, timings).",
        "success"
    )
    return redirect(url_for("doctor.doctor_edit", id=doctor.id))


# ==========================================================
# Doctor account activation (link emailed by Add Doctor)
# ==========================================================

@doctor_bp.route("/activate/<token>", methods=["GET", "POST"])
def doctor_activate(token):

    user, state = load_activation_user(
    token,
    allowed_roles=("doctor",),
)

    if state == "expired":
        return render_template(
            "auth/activate_account.html",
            invalid=True,
            error="This activation link has expired."
        )

    if not user:
        return render_template(
            "auth/activate_account.html",
            invalid=True,
            error="This activation link is invalid or has already been used."
        )

    if request.method == "POST":

        new_password = request.form.get("new_password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        problem = None

        if len(new_password) < 8:
            problem = "Password must be at least 8 characters long."
        elif not re.search(r"[A-Z]", new_password):
            problem = "Password must include uppercase letter."
        elif not re.search(r"[a-z]", new_password):
            problem = "Password must include lowercase letter."
        elif not re.search(r"\d", new_password):
            problem = "Password must include a number."
        elif new_password != confirm_password:
            problem = "Passwords do not match."

        if problem:
            return render_template(
                "auth/activate_account.html",
                error=problem
            )

        try:
            user.set_password(new_password)
            user.is_verified = True
            db.session.commit()
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Doctor activation failed.")
            return render_template(
                "auth/activate_account.html",
                error="We couldn't activate your account. Please try again."
            )

        return render_template("auth/activate_account.html", done=True)

    return render_template("auth/activate_account.html")


# ==========================================================
# Edit Doctor
# ==========================================================

@doctor_bp.route(
    "/edit/<string:id>",
    methods=["GET","POST"]
)
def doctor_edit(id):

    denied = _admin_only()
    if denied:
        return denied

    scope = get_hospital_scope()
    doctor = Doctor.query.get_or_404(id)

    if not scope.can_access_doctor(doctor):
        flash("Access denied. You do not have permission to edit this doctor.", "danger")
        return redirect(url_for("doctor.doctor_list"))

    hospitals = [scope.hospital] if (scope.is_admin and scope.hospital) else Hospital.query.all()
    if scope.is_admin and scope.unassigned:
        hospitals = []

    if request.method == "POST":
        first_name = (request.form.get("first_name") or "").strip()
        last_name = (request.form.get("last_name") or "").strip()
        email = (request.form.get("email") or "").strip().lower()

        problem = None
        if not first_name:
            problem = "First name is required."
        elif not last_name:
            problem = "Last name is required."
        elif not email:
            problem = "Email is required."
        elif not EMAIL_REGEX.match(email):
            problem = "Please enter a valid email address."
        else:
            clash = User.query.filter(
                User.email == email,
                User.id != doctor.user_id
            ).first()
            if clash:
                problem = "A user with this email already exists."

        specialization_value = (request.form.get("specialization") or "").strip()
        if not problem:
            problem = _specialization_problem(
                specialization_value, current=doctor.specialization
            )

        status_value = (request.form.get("status") or "active").strip()
        if status_value not in ("active", "inactive", "pending"):
            status_value = doctor.status or "active"

        if not problem and status_value == "inactive" and doctor.status != "inactive":
            if Patient.query.filter_by(assigned_doctor_id=doctor.id).count():
                problem = (
                    "This doctor still has assigned patients. "
                    "Reassign them before setting the doctor to inactive."
                )

        if problem:
            flash(problem, "danger")
            return render_template(
                "doctor/edit_doctor.html",
                doctor=doctor,
                hospitals=hospitals
            )

        doctor.user.first_name = first_name
        doctor.user.last_name = last_name
        old_email = (doctor.user.email or "").strip().lower()
        doctor.user.email = email
        doctor.user.mobile = request.form.get("mobile")
        doctor.user.gender = request.form.get("gender")
        doctor.user.address = request.form.get("address")

        if scope.is_admin:
            doctor.hospital_id = scope.hospital_id
            if doctor.user:
                doctor.user.hospital_id = scope.hospital_id
        else:
            new_hid = request.form.get("hospital_id") or None
            doctor.hospital_id = new_hid
            if doctor.user:
                doctor.user.hospital_id = new_hid

        doctor.specialization = specialization_value
        doctor.qualification = request.form.get("qualification")

        exp = request.form.get("experience_years")
        doctor.experience_years = int(exp) if exp and str(exp).strip().isdigit() else None

        doctor.medical_license = request.form.get("medical_license")

        fee = request.form.get("consultation_fee")
        try:
            doctor.consultation_fee = float(fee) if fee and str(fee).strip() else None
        except ValueError:
            db.session.rollback()
            flash("Consultation fee must be a number.", "danger")
            return render_template(
                "doctor/edit_doctor.html",
                doctor=doctor,
                hospitals=hospitals
            )

        doctor.about = request.form.get("about")
        doctor.available_days = request.form.get("available_days")
        doctor.available_time = request.form.get("available_time")
        doctor.status = status_value

        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Doctor update failed.")
            flash("Unable to update the doctor. Please try again.", "danger")
            return render_template(
                "doctor/edit_doctor.html",
                doctor=doctor,
                hospitals=hospitals
            )

        # Email corrected before the doctor ever activated/logged in:
        # send a fresh activation link to the new address.
        if email != old_email:
            never_logged_in = not LoginHistory.query.filter_by(
                user_id=doctor.user_id
            ).first()

            if never_logged_in:
                try:
                    activation_url = url_for(
                        "doctor.doctor_activate",
                        token=generate_activation_token(doctor.user),
                        _external=True
                    )
                    send_activation_email(doctor.user, activation_url)
                    flash(
                        f"Doctor updated. Activation email sent to {email}.",
                        "success"
                    )
                except Exception as exc:
                    current_app.logger.exception(
                        "Activation email failed after email change."
                    )
                    flash(
                        f"Doctor updated, but the activation email to {email} "
                        f"could not be sent ({type(exc).__name__}). "
                        "Check the mail settings.",
                        "warning"
                    )
                return redirect(url_for("doctor.doctor_list"))

        flash("Doctor updated successfully!", "success")
        return redirect(url_for("doctor.doctor_list"))

    return render_template(
        "doctor/edit_doctor.html",
        doctor=doctor,
        hospitals=hospitals
    )


# ==========================================================
# Delete Doctor
# ==========================================================

@doctor_bp.route(
    "/delete/<string:id>",
    methods=["POST"]
)
def doctor_delete(id):
    denied = _admin_only()
    if denied:
        return denied

    scope = get_hospital_scope()
    doctor = Doctor.query.get_or_404(id)

    if not scope.can_access_doctor(doctor):
        flash("Access denied. You do not have permission to delete this doctor.", "danger")
        return redirect(url_for("doctor.doctor_list"))

    # Block while patients are still assigned, otherwise their SOS alerts,
    # messages and appointments would silently lose their doctor.
    assigned = Patient.query.filter_by(assigned_doctor_id=doctor.id).count()
    if assigned:
        flash(
            f"Cannot remove Dr. {doctor.user.first_name} {doctor.user.last_name}: "
            f"{assigned} patient(s) are still assigned. "
            "Reassign them to another doctor first.",
            "danger"
        )
        return redirect(url_for("doctor.doctor_list"))

    # Soft delete: keep prescriptions, appointments and reports intact.
    try:
        doctor.status = "inactive"
        DoctorPatient.query.filter_by(doctor_id=doctor.id).update(
            {DoctorPatient.status: "inactive"}
        )
        db.session.commit()
        flash(
            "Doctor deactivated. Their records are kept and they can no "
            "longer sign in.",
            "success"
        )
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception("Doctor deactivate failed.")
        flash("Unable to deactivate the doctor. Please try again.", "danger")

    return redirect(url_for("doctor.doctor_list"))
# ============================================================
# DOCTOR SETTINGS
#
# A doctor is also a user, so this page manages only what applies
# to a doctor's own account: portal preferences, notification
# preferences, sign-in security and password. Patient-ring options
# (auto-sync, battery alert %, data sharing) are intentionally not
# shown here.
# ============================================================

DOCTOR_LANGUAGES = [
    "English", "Tamil", "Hindi", "Malayalam", "Telugu", "Kannada"
]

DOCTOR_TIMEZONES = [
    ("Asia/Kolkata", "India Standard Time (Asia/Kolkata)"),
    ("Asia/Dubai", "Gulf Standard Time (Asia/Dubai)"),
    ("Asia/Singapore", "Singapore Time (Asia/Singapore)"),
    ("Europe/London", "UK Time (Europe/London)"),
    ("America/New_York", "US Eastern (America/New_York)"),
    ("America/Los_Angeles", "US Pacific (America/Los_Angeles)"),
    ("Australia/Sydney", "Australia Eastern (Australia/Sydney)"),
    ("UTC", "Coordinated Universal Time (UTC)"),
]

DOCTOR_NOTIFICATION_FIELDS = (
    "email_notifications",
    "sms_notifications",
    "emergency_notifications",
    "appointment_notifications",
    "report_notifications",
    "ai_notifications",
)


def _get_or_create_doctor_setting(user_id):
    """Return this user's Setting row.

    A missing row is created from the platform defaults that the
    Super Admin manages under Settings > System Settings.
    """
    return get_or_create_user_setting(user_id)


def _validate_new_password(password):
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


@doctor_bp.route("/settings", methods=["GET", "POST"])
def doctor_settings():

    user_id = session.get("user_id")

    if not user_id or session.get("role") != "doctor":
        return redirect(url_for("pages.login"))

    doctor = Doctor.query.filter_by(user_id=user_id).first()

    if not doctor:
        flash("Doctor profile not found.", "danger")
        return redirect(url_for("pages.doctor_dashboard"))

    setting = _get_or_create_doctor_setting(user_id)

    if request.method == "POST":

        section = request.form.get("section", "")

        # ---------------- Portal preferences ----------------
        if section == "preferences":

            theme = request.form.get("theme", "light")
            language = request.form.get("language", "English")
            timezone = request.form.get("timezone", "Asia/Kolkata")

            valid_timezones = {tz for tz, _ in DOCTOR_TIMEZONES}
            valid_timezones.add(setting.timezone)
            valid_languages = set(DOCTOR_LANGUAGES)
            valid_languages.add(setting.language)

            if (
                theme not in ("light", "dark")
                or language not in valid_languages
                or timezone not in valid_timezones
            ):
                flash("Please choose valid preference options.", "danger")
                return redirect(
                    url_for("doctor.doctor_settings", _anchor="preferences")
                )

            setting.theme = theme
            setting.language = language
            setting.timezone = timezone
            db.session.commit()

            flash("Preferences saved successfully.", "success")
            return redirect(
                url_for("doctor.doctor_settings", _anchor="preferences")
            )

        # ---------------- Notification preferences ----------------
        if section == "notifications":

            for field in DOCTOR_NOTIFICATION_FIELDS:
                setattr(setting, field, field in request.form)

            db.session.commit()

            flash("Notification preferences saved successfully.", "success")
            return redirect(
                url_for("doctor.doctor_settings", _anchor="notifications")
            )

        # ---------------- Sign-in security ----------------
        if section == "security":

            setting.login_alerts = "login_alerts" in request.form
            db.session.commit()

            flash("Security preferences saved successfully.", "success")
            return redirect(
                url_for("doctor.doctor_settings", _anchor="security")
            )

        # ---------------- Reset to defaults ----------------
        if section == "reset_preferences":

            system = get_system_settings()
            setting.theme = "light"
            setting.language = system.default_language or "English"
            setting.timezone = system.default_timezone or "Asia/Kolkata"
            db.session.commit()

            flash("Preferences reset to platform defaults.", "success")
            return redirect(
                url_for("doctor.doctor_settings", _anchor="preferences")
            )

        if section == "reset_notifications":

            setting.email_notifications = True
            setting.sms_notifications = False
            setting.emergency_notifications = True
            setting.appointment_notifications = True
            setting.report_notifications = True
            setting.ai_notifications = True
            db.session.commit()

            flash("Notification preferences reset to defaults.", "success")
            return redirect(
                url_for("doctor.doctor_settings", _anchor="notifications")
            )

        flash("Invalid request.", "danger")
        return redirect(url_for("doctor.doctor_settings"))

    recent_logins = (
        LoginHistory.query
        .filter_by(user_id=user_id)
        .order_by(LoginHistory.login_time.desc())
        .limit(5)
        .all()
    )

    return render_template(
        "doctor/doctor_settings.html",
        doctor=doctor,
        setting=setting,
        languages=DOCTOR_LANGUAGES,
        timezones=DOCTOR_TIMEZONES,
        recent_logins=recent_logins
    )


@doctor_bp.route("/settings/password", methods=["POST"])
def doctor_change_password():

    user_id = session.get("user_id")

    if not user_id or session.get("role") != "doctor":
        return redirect(url_for("pages.login"))

    user = User.query.get(user_id)

    if not user:
        return redirect(url_for("pages.login"))

    current_pwd = request.form.get("current_password", "")
    new_pwd = request.form.get("new_password", "")
    confirm_pwd = request.form.get("confirm_password", "")

    back = url_for("doctor.doctor_settings", _anchor="password")

    if not check_password_hash(user.password_hash, current_pwd):
        flash("Current password is incorrect.", "danger")
        return redirect(back)

    problem = _validate_new_password(new_pwd)

    if problem:
        flash(problem, "warning")
        return redirect(back)

    if new_pwd != confirm_pwd:
        flash("New passwords do not match.", "warning")
        return redirect(back)

    if check_password_hash(user.password_hash, new_pwd):
        flash("New password must be different from the current password.", "warning")
        return redirect(back)

    user.password_hash = generate_password_hash(new_pwd)
    db.session.commit()

    flash("Password changed successfully.", "success")
    return redirect(back)