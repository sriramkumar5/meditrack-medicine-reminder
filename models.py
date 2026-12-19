from datetime import datetime
from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

db = SQLAlchemy()


class User(UserMixin, db.Model):
    __tablename__ = "users"

    user_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    phone = db.Column(db.String(30), nullable=True)
    role = db.Column(db.String(20), default="user", nullable=False)  # 'user' or 'admin'
    is_active_account = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    medicines = db.relationship("Medicine", backref="user", lazy=True, cascade="all, delete-orphan")
    settings = db.relationship("UserSetting", backref="user", uselist=False, cascade="all, delete-orphan")

    def get_id(self):
        return str(self.user_id)

    @property
    def is_active(self):
        return self.is_active_account

    def set_password(self, password: str):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)


class Medicine(db.Model):
    __tablename__ = "medicines"

    medicine_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.user_id"), nullable=False, index=True)
    medicine_name = db.Column(db.String(150), nullable=False)
    dosage = db.Column(db.String(80), nullable=False)
    medicine_type = db.Column(db.String(50), nullable=False, default="Tablet")
    food_instruction = db.Column(db.String(60), nullable=False, default="After Food")
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=False)
    instructions = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(20), default="Active", nullable=False)  # Active / Completed
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    schedules = db.relationship("Schedule", backref="medicine", lazy=True, cascade="all, delete-orphan")


class Schedule(db.Model):
    __tablename__ = "schedules"

    schedule_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    medicine_id = db.Column(db.Integer, db.ForeignKey("medicines.medicine_id"), nullable=False, index=True)
    reminder_time = db.Column(db.Time, nullable=False)
    frequency = db.Column(db.String(50), default="Daily", nullable=False)
    repeat_days = db.Column(db.String(100), default="Mon,Tue,Wed,Thu,Fri,Sat,Sun", nullable=False)
    status = db.Column(db.String(20), default="Active", nullable=False)

    reminders = db.relationship("Reminder", backref="schedule", lazy=True, cascade="all, delete-orphan")


class Reminder(db.Model):
    __tablename__ = "reminders"

    reminder_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    schedule_id = db.Column(db.Integer, db.ForeignKey("schedules.schedule_id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.user_id"), nullable=False, index=True)
    reminder_datetime = db.Column(db.DateTime, nullable=False, index=True)
    notification_status = db.Column(db.String(30), default="Scheduled", nullable=False)
    email_sent = db.Column(db.Boolean, default=False, nullable=False)

    tracking = db.relationship("Tracking", backref="reminder", uselist=False, cascade="all, delete-orphan")
    notifications = db.relationship("Notification", backref="reminder", lazy=True, cascade="all, delete-orphan")


class Tracking(db.Model):
    __tablename__ = "tracking"

    tracking_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    reminder_id = db.Column(db.Integer, db.ForeignKey("reminders.reminder_id"), nullable=False, unique=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.user_id"), nullable=False, index=True)
    medicine_status = db.Column(db.String(20), default="Pending", nullable=False)  # Pending, Taken, Snoozed, Missed
    taken_at = db.Column(db.DateTime, nullable=True)
    snooze_until = db.Column(db.DateTime, nullable=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class Notification(db.Model):
    __tablename__ = "notifications"

    notification_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    reminder_id = db.Column(db.Integer, db.ForeignKey("reminders.reminder_id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.user_id"), nullable=False)
    channel = db.Column(db.String(30), nullable=False)  # 'browser', 'email', 'in_app'
    status = db.Column(db.String(30), nullable=False)  # 'sent', 'failed'
    sent_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class UserSetting(db.Model):
    __tablename__ = "user_settings"

    setting_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.user_id"), nullable=False, unique=True)
    email_notifications = db.Column(db.Boolean, default=True, nullable=False)
    browser_notifications = db.Column(db.Boolean, default=True, nullable=False)
    sound_alarm = db.Column(db.Boolean, default=True, nullable=False)
    snooze_minutes = db.Column(db.Integer, default=10, nullable=False)
    grace_period_minutes = db.Column(db.Integer, default=60, nullable=False)
