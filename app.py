from datetime import date, datetime, time, timedelta
from functools import wraps

from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from flask_login import (
    LoginManager,
    current_user,
    login_required,
    login_user,
    logout_user,
)

from config import Config
from models import (
    Medicine,
    Notification,
    Reminder,
    Schedule,
    Tracking,
    User,
    UserSetting,
    db,
)
from utils import (
    build_adherence_pdf,
    calculate_adherence,
    generate_reminders_for_schedule,
    send_reminder_email,
)

app = Flask(__name__)
app.config.from_object(Config)

db.init_app(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message_category = "warning"


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role != "admin":
            abort(403)
        return f(*args, **kwargs)

    return decorated


def init_db_and_admin():
    """Create tables if they do not exist and seed a default admin account."""
    db.create_all()
    if not User.query.filter_by(email="admin@meditrack.local").first():
        admin = User(
            name="System Admin",
            email="admin@meditrack.local",
            phone="0000000000",
            role="admin",
        )
        admin.set_password("Admin@123")
        db.session.add(admin)
        db.session.flush()
        db.session.add(UserSetting(user_id=admin.user_id))
        db.session.commit()


with app.app_context():
    try:
        init_db_and_admin()
    except Exception:
        pass


# -------------------- Public Routes --------------------
@app.route("/")
def home():
    if current_user.is_authenticated:
        return redirect(url_for("admin_dashboard" if current_user.role == "admin" else "dashboard"))
    return render_template("home.html")


@app.route("/about")
def about():
    return render_template("about.html")


@app.route("/privacy")
def privacy():
    return render_template("privacy.html")


@app.route("/terms")
def terms():
    return render_template("terms.html")


@app.route("/contact")
def contact():
    return render_template("contact.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")

        if not name or not email or not password:
            flash("Please fill in all required fields.", "danger")
            return redirect(url_for("register"))

        if User.query.filter_by(email=email).first():
            flash("An account with this email already exists.", "danger")
            return redirect(url_for("register"))

        user = User(name=name, email=email, phone=phone, role="user")
        user.set_password(password)
        db.session.add(user)
        db.session.flush()
        db.session.add(UserSetting(user_id=user.user_id))
        db.session.commit()
        flash("Registration successful! Please log in.", "success")
        return redirect(url_for("login"))

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        identifier = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        user = User.query.filter(
            (User.email == identifier.lower()) | (User.phone == identifier)
        ).first()

        if not user or not user.check_password(password):
            flash("Invalid email or password.", "danger")
            return redirect(url_for("login"))

        if not user.is_active_account:
            flash("Your account has been disabled by an administrator.", "danger")
            return redirect(url_for("login"))

        login_user(user)
        if user.role == "admin":
            return redirect(url_for("admin_dashboard"))
        return redirect(url_for("dashboard"))

    return render_template("login.html")


@app.route("/logout")
@login_required
def logout():
    logout_user()
    flash("You have been logged out.", "info")
    return redirect(url_for("home"))


# -------------------- User Dashboard --------------------
@app.route("/dashboard")
@login_required
def dashboard():
    today = date.today()
    start_dt = datetime.combine(today, time.min)
    end_dt = datetime.combine(today, time.max)

    total_medicines = Medicine.query.filter_by(user_id=current_user.user_id, status="Active").count()

    today_trackings = (
        Tracking.query.join(Reminder)
        .filter(
            Tracking.user_id == current_user.user_id,
            Reminder.reminder_datetime >= start_dt,
            Reminder.reminder_datetime <= end_dt,
        )
        .order_by(Reminder.reminder_datetime.asc())
        .all()
    )

    taken_today = sum(1 for t in today_trackings if t.medicine_status == "Taken")
    pending_today = sum(1 for t in today_trackings if t.medicine_status in ("Pending", "Snoozed"))
    missed_today = sum(1 for t in today_trackings if t.medicine_status == "Missed")

    # 7-day adherence for Chart.js
    week_start = datetime.combine(today - timedelta(days=6), time.min)
    week_trackings = (
        Tracking.query.join(Reminder)
        .filter(
            Tracking.user_id == current_user.user_id,
            Reminder.reminder_datetime >= week_start,
            Reminder.reminder_datetime <= end_dt,
        )
        .all()
    )
    _, w_taken, w_missed, w_pending, w_pct = calculate_adherence(week_trackings)

    settings = UserSetting.query.filter_by(user_id=current_user.user_id).first()

    return render_template(
        "dashboard.html",
        total_medicines=total_medicines,
        taken_today=taken_today,
        pending_today=pending_today,
        missed_today=missed_today,
        today_trackings=today_trackings,
        w_taken=w_taken,
        w_missed=w_missed,
        w_pending=w_pending,
        w_pct=w_pct,
        settings=settings,
        today=today,
    )


# -------------------- Medicine Management --------------------
@app.route("/medicines", methods=["GET", "POST"])
@login_required
def medicines():
    if request.method == "POST":
        name = request.form.get("medicine_name", "").strip()
        dosage = request.form.get("dosage", "").strip()
        med_type = request.form.get("medicine_type", "Tablet").strip()
        food_instruction = request.form.get("food_instruction", "After Food").strip()
        start_date_str = request.form.get("start_date")
        end_date_str = request.form.get("end_date")
        instructions = request.form.get("instructions", "").strip()

        if not name or not dosage or not start_date_str or not end_date_str:
            flash("Please fill in all required medicine fields.", "danger")
            return redirect(url_for("medicines"))

        med = Medicine(
            user_id=current_user.user_id,
            medicine_name=name,
            dosage=dosage,
            medicine_type=med_type,
            food_instruction=food_instruction,
            start_date=datetime.strptime(start_date_str, "%Y-%m-%d").date(),
            end_date=datetime.strptime(end_date_str, "%Y-%m-%d").date(),
            instructions=instructions,
            status="Active",
        )
        db.session.add(med)
        db.session.commit()
        flash(f"{name} added! Now set a reminder schedule for it.", "success")
        return redirect(url_for("schedules"))

    user_meds = Medicine.query.filter_by(user_id=current_user.user_id).order_by(Medicine.created_at.desc()).all()
    return render_template("medicines.html", medicines=user_meds)


@app.route("/medicines/delete/<int:medicine_id>", methods=["POST"])
@login_required
def delete_medicine(medicine_id):
    med = Medicine.query.filter_by(medicine_id=medicine_id, user_id=current_user.user_id).first_or_404()
    db.session.delete(med)
    db.session.commit()
    flash("Medicine removed.", "info")
    return redirect(url_for("medicines"))


# -------------------- Scheduling --------------------
@app.route("/schedules", methods=["GET", "POST"])
@login_required
def schedules():
    if request.method == "POST":
        medicine_id = int(request.form.get("medicine_id"))
        med = Medicine.query.filter_by(medicine_id=medicine_id, user_id=current_user.user_id).first_or_404()
        time_str = request.form.get("reminder_time")
        frequency = request.form.get("frequency", "Daily")
        days = request.form.getlist("repeat_days")
        repeat_days = ",".join(days) if days else "Mon,Tue,Wed,Thu,Fri,Sat,Sun"

        rem_time = datetime.strptime(time_str, "%H:%M").time()
        sched = Schedule(
            medicine_id=med.medicine_id,
            reminder_time=rem_time,
            frequency=frequency,
            repeat_days=repeat_days,
            status="Active",
        )
        db.session.add(sched)
        db.session.commit()
        generate_reminders_for_schedule(sched)
        flash("Schedule created and automated reminders generated!", "success")
        return redirect(url_for("schedules"))

    user_meds = Medicine.query.filter_by(user_id=current_user.user_id, status="Active").all()
    user_schedules = (
        Schedule.query.join(Medicine)
        .filter(Medicine.user_id == current_user.user_id)
        .order_by(Schedule.reminder_time.asc())
        .all()
    )
    return render_template("schedules.html", medicines=user_meds, schedules=user_schedules)


@app.route("/schedules/delete/<int:schedule_id>", methods=["POST"])
@login_required
def delete_schedule(schedule_id):
    sched = (
        Schedule.query.join(Medicine)
        .filter(Schedule.schedule_id == schedule_id, Medicine.user_id == current_user.user_id)
        .first_or_404()
    )
    db.session.delete(sched)
    db.session.commit()
    flash("Schedule deleted.", "info")
    return redirect(url_for("schedules"))


# -------------------- Tracking Actions --------------------
@app.route("/tracking/<int:tracking_id>/<action>", methods=["POST"])
@login_required
def update_tracking(tracking_id, action):
    trk = Tracking.query.filter_by(tracking_id=tracking_id, user_id=current_user.user_id).first_or_404()
    now = datetime.now()

    if action == "taken":
        trk.medicine_status = "Taken"
        trk.taken_at = now
        trk.snooze_until = None
    elif action == "snooze":
        settings = UserSetting.query.filter_by(user_id=current_user.user_id).first()
        mins = settings.snooze_minutes if settings else 10
        trk.medicine_status = "Snoozed"
        trk.snooze_until = now + timedelta(minutes=mins)
    elif action == "missed":
        trk.medicine_status = "Missed"
    else:
        abort(400)

    db.session.commit()
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"status": "ok", "medicine_status": trk.medicine_status})
    flash(f"Dose marked as {trk.medicine_status}.", "success")
    return redirect(request.referrer or url_for("dashboard"))


# -------------------- History & Reports + PDF --------------------
@app.route("/history")
@login_required
def history():
    period = request.args.get("period", "all")
    now = datetime.now()
    query = Tracking.query.join(Reminder).filter(Tracking.user_id == current_user.user_id)

    if period == "today":
        query = query.filter(Reminder.reminder_datetime >= datetime.combine(date.today(), time.min))
    elif period == "weekly":
        query = query.filter(Reminder.reminder_datetime >= now - timedelta(days=7))
    elif period == "monthly":
        query = query.filter(Reminder.reminder_datetime >= now - timedelta(days=30))

    records = query.order_by(Reminder.reminder_datetime.desc()).all()
    return render_template("history.html", records=records, period=period)


@app.route("/reports")
@login_required
def reports():
    period = request.args.get("period", "weekly")
    now = datetime.now()
    query = Tracking.query.join(Reminder).filter(Tracking.user_id == current_user.user_id)

    if period == "daily":
        query = query.filter(Reminder.reminder_datetime >= datetime.combine(date.today(), time.min))
    elif period == "weekly":
        query = query.filter(Reminder.reminder_datetime >= now - timedelta(days=7))
    elif period == "monthly":
        query = query.filter(Reminder.reminder_datetime >= now - timedelta(days=30))

    records = query.order_by(Reminder.reminder_datetime.desc()).all()
    total, taken, missed, pending, pct = calculate_adherence(records)
    return render_template(
        "reports.html",
        records=records,
        period=period,
        total=total,
        taken=taken,
        missed=missed,
        pending=pending,
        pct=pct,
    )


@app.route("/reports/pdf")
@login_required
def export_reports_pdf():
    period = request.args.get("period", "weekly")
    now = datetime.now()
    query = Tracking.query.join(Reminder).filter(Tracking.user_id == current_user.user_id)

    if period == "daily":
        query = query.filter(Reminder.reminder_datetime >= datetime.combine(date.today(), time.min))
        label = "Today"
    elif period == "weekly":
        query = query.filter(Reminder.reminder_datetime >= now - timedelta(days=7))
        label = "Last 7 Days"
    elif period == "monthly":
        query = query.filter(Reminder.reminder_datetime >= now - timedelta(days=30))
        label = "Last 30 Days"
    else:
        label = "All Time"

    records = query.order_by(Reminder.reminder_datetime.desc()).all()
    stats = calculate_adherence(records)
    pdf_buffer = build_adherence_pdf(current_user, records, stats, period_label=label)
    return send_file(
        pdf_buffer,
        as_attachment=True,
        download_name=f"MediTrack_Adherence_Report_{period}.pdf",
        mimetype="application/pdf",
    )


# -------------------- Profile & Settings --------------------
@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    settings = UserSetting.query.filter_by(user_id=current_user.user_id).first()
    if not settings:
        settings = UserSetting(user_id=current_user.user_id)
        db.session.add(settings)
        db.session.commit()

    if request.method == "POST":
        current_user.name = request.form.get("name", current_user.name).strip()
        current_user.phone = request.form.get("phone", current_user.phone).strip()
        settings.email_notifications = "email_notifications" in request.form
        settings.browser_notifications = "browser_notifications" in request.form
        settings.sound_alarm = "sound_alarm" in request.form
        settings.snooze_minutes = int(request.form.get("snooze_minutes", 10))
        db.session.commit()
        flash("Profile and notification settings updated.", "success")
        return redirect(url_for("profile"))

    return render_template("profile.html", settings=settings)


# -------------------- Automated Reminder & Email Cron APIs --------------------
@app.route("/api/reminders/due")
@login_required
def api_due_reminders():
    """Return due Pending/Snoozed reminders for in-app alarm & browser notification."""
    now = datetime.now()
    window_start = now - timedelta(minutes=15)

    due_trackings = (
        Tracking.query.join(Reminder)
        .filter(
            Tracking.user_id == current_user.user_id,
            Tracking.medicine_status.in_(["Pending", "Snoozed"]),
            Reminder.reminder_datetime <= now,
            Reminder.reminder_datetime >= window_start,
        )
        .all()
    )

    items = []
    for trk in due_trackings:
        if trk.medicine_status == "Snoozed" and trk.snooze_until and trk.snooze_until > now:
            continue
        rem = trk.reminder
        med = rem.schedule.medicine
        items.append({
            "tracking_id": trk.tracking_id,
            "medicine_name": med.medicine_name,
            "dosage": med.dosage,
            "food_instruction": med.food_instruction,
            "scheduled_time": rem.reminder_datetime.strftime("%I:%M %p"),
        })

    return jsonify({"due": items})


@app.route("/api/cron/check-reminders")
def cron_check_reminders():
    """Vercel Cron endpoint: sends due email reminders and marks overdue doses Missed."""
    secret = app.config.get("CRON_SECRET")
    if secret and request.headers.get("Authorization") != f"Bearer {secret}" and request.args.get("secret") != secret:
        return jsonify({"error": "Unauthorized"}), 401

    now = datetime.now()
    window_start = now - timedelta(minutes=15)

    # 1. Send due email notifications
    due_reminders = (
        Reminder.query.join(Tracking)
        .filter(
            Reminder.email_sent.is_(False),
            Reminder.reminder_datetime <= now,
            Reminder.reminder_datetime >= window_start,
            Tracking.medicine_status == "Pending",
        )
        .all()
    )

    emails_sent = 0
    for rem in due_reminders:
        user = db.session.get(User, rem.user_id)
        settings = UserSetting.query.filter_by(user_id=user.user_id).first()
        if user and (not settings or settings.email_notifications):
            med = rem.schedule.medicine
            ok, _ = send_reminder_email(user, med, rem.reminder_datetime)
            rem.email_sent = True
            rem.notification_status = "Sent" if ok else "Failed"
            db.session.add(Notification(
                reminder_id=rem.reminder_id,
                user_id=user.user_id,
                channel="email",
                status="sent" if ok else "failed",
            ))
            if ok:
                emails_sent += 1

    # 2. Auto-mark overdue Pending doses as Missed after grace period (default 60 mins)
    overdue_cutoff = now - timedelta(minutes=60)
    overdue_trackings = (
        Tracking.query.join(Reminder)
        .filter(
            Tracking.medicine_status == "Pending",
            Reminder.reminder_datetime < overdue_cutoff,
        )
        .all()
    )
    for trk in overdue_trackings:
        trk.medicine_status = "Missed"

    db.session.commit()
    return jsonify({"emails_sent": emails_sent, "auto_missed": len(overdue_trackings)})


# -------------------- Admin Module --------------------
@app.route("/admin")
@login_required
@admin_required
def admin_dashboard():
    users = User.query.filter(User.role == "user").order_by(User.created_at.desc()).all()
    total_users = len(users)
    active_schedules = Schedule.query.filter_by(status="Active").count()
    all_trackings = Tracking.query.all()
    _, total_taken, total_missed, total_pending, sys_adherence = calculate_adherence(all_trackings)
    notifications_today = Notification.query.filter(
        Notification.sent_at >= datetime.combine(date.today(), time.min)
    ).count()

    user_rows = []
    for u in users:
        u_meds = Medicine.query.filter_by(user_id=u.user_id, status="Active").count()
        u_trks = Tracking.query.filter_by(user_id=u.user_id).all()
        _, _, _, _, u_pct = calculate_adherence(u_trks)
        user_rows.append({
            "user": u,
            "active_medicines": u_meds,
            "adherence": u_pct,
        })

    return render_template(
        "admin.html",
        total_users=total_users,
        active_schedules=active_schedules,
        sys_adherence=sys_adherence,
        notifications_today=notifications_today,
        total_taken=total_taken,
        total_missed=total_missed,
        total_pending=total_pending,
        user_rows=user_rows,
    )


@app.route("/admin/user/<int:user_id>/toggle", methods=["POST"])
@login_required
@admin_required
def admin_toggle_user(user_id):
    user = User.query.get_or_404(user_id)
    if user.role == "admin":
        abort(403)
    user.is_active_account = not user.is_active_account
    db.session.commit()
    flash(f"User {user.name} status updated.", "info")
    return redirect(url_for("admin_dashboard"))


if __name__ == "__main__":
    app.run(debug=True)
