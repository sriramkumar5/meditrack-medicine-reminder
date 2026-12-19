import io
import smtplib
from datetime import datetime, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from flask import current_app
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from models import Notification, Reminder, Tracking, db

DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def generate_reminders_for_schedule(schedule):
    """Create Reminder and initial Pending Tracking rows for a schedule."""
    medicine = schedule.medicine
    user_id = medicine.user_id
    allowed_days = {d.strip() for d in schedule.repeat_days.split(",") if d.strip()}

    current_date = medicine.start_date
    while current_date <= medicine.end_date:
        day_abbr = DAY_NAMES[current_date.weekday()]
        if day_abbr in allowed_days:
            dt = datetime.combine(current_date, schedule.reminder_time)
            exists = Reminder.query.filter_by(
                schedule_id=schedule.schedule_id,
                reminder_datetime=dt,
            ).first()
            if not exists:
                rem = Reminder(
                    schedule_id=schedule.schedule_id,
                    user_id=user_id,
                    reminder_datetime=dt,
                    notification_status="Scheduled",
                    email_sent=False,
                )
                db.session.add(rem)
                db.session.flush()
                trk = Tracking(
                    reminder_id=rem.reminder_id,
                    user_id=user_id,
                    medicine_status="Pending",
                )
                db.session.add(trk)
        current_date += timedelta(days=1)
    db.session.commit()


def send_reminder_email(user, medicine, reminder_dt):
    """Send a medication reminder email using configured SMTP settings."""
    mail_user = current_app.config.get("MAIL_USERNAME")
    mail_pass = current_app.config.get("MAIL_PASSWORD")
    mail_server = current_app.config.get("MAIL_SERVER")
    mail_port = current_app.config.get("MAIL_PORT")
    sender = current_app.config.get("MAIL_DEFAULT_SENDER") or mail_user

    if not mail_user or not mail_pass:
        return False, "SMTP credentials not configured"

    subject = f"MediTrack Reminder: {medicine.medicine_name} ({medicine.dosage})"
    time_str = reminder_dt.strftime("%I:%M %p, %d %b %Y")
    html_body = f"""
    <div style="font-family: Arial, sans-serif; max-width: 520px; margin: auto; border: 1px solid #e2e8f0; border-radius: 10px; padding: 20px;">
        <h2 style="color: #0d9488; margin-top: 0;">MediTrack Medication Reminder</h2>
        <p>Hello <strong>{user.name}</strong>,</p>
        <p>It is time to take your scheduled medicine:</p>
        <table style="width: 100%; border-collapse: collapse; margin: 16px 0;">
            <tr><td style="padding: 8px; border-bottom: 1px solid #eee;"><strong>Medicine:</strong></td><td style="padding: 8px; border-bottom: 1px solid #eee;">{medicine.medicine_name} ({medicine.medicine_type})</td></tr>
            <tr><td style="padding: 8px; border-bottom: 1px solid #eee;"><strong>Dosage:</strong></td><td style="padding: 8px; border-bottom: 1px solid #eee;">{medicine.dosage}</td></tr>
            <tr><td style="padding: 8px; border-bottom: 1px solid #eee;"><strong>Scheduled Time:</strong></td><td style="padding: 8px; border-bottom: 1px solid #eee;">{time_str}</td></tr>
            <tr><td style="padding: 8px; border-bottom: 1px solid #eee;"><strong>Food Instruction:</strong></td><td style="padding: 8px; border-bottom: 1px solid #eee; color: #0f766e;"><strong>{medicine.food_instruction}</strong></td></tr>
        </table>
        <p style="font-size: 12px; color: #64748b;">Please log in to MediTrack to mark this dose as Taken, Snoozed, or Missed. This is a reminder tool only and does not replace medical advice.</p>
    </div>
    """

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = user.email
    msg.attach(MIMEText(html_body, "html"))

    try:
        with smtplib.SMTP(mail_server, mail_port, timeout=10) as server:
            if current_app.config.get("MAIL_USE_TLS"):
                server.starttls()
            server.login(mail_user, mail_pass)
            server.sendmail(sender, [user.email], msg.as_string())
        return True, "Sent"
    except Exception as exc:
        return False, str(exc)


def calculate_adherence(trackings):
    """Return (total, taken, missed, pending, adherence_pct)."""
    total = len(trackings)
    taken = sum(1 for t in trackings if t.medicine_status == "Taken")
    missed = sum(1 for t in trackings if t.medicine_status == "Missed")
    pending = sum(1 for t in trackings if t.medicine_status in ("Pending", "Snoozed"))
    pct = round((taken / total) * 100, 2) if total > 0 else 0.0
    return total, taken, missed, pending, pct


def build_adherence_pdf(user, records, stats, period_label="All Time"):
    """Generate a PDF adherence report in memory and return BytesIO."""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter, topMargin=40, bottomMargin=40)
    styles = getSampleStyleSheet()
    elements = []

    elements.append(Paragraph("<b>MediTrack - Medication Adherence Report</b>", styles["Title"]))
    elements.append(Spacer(1, 8))
    elements.append(Paragraph(f"<b>Patient:</b> {user.name} ({user.email})", styles["Normal"]))
    elements.append(Paragraph(f"<b>Report Period:</b> {period_label}", styles["Normal"]))
    elements.append(Paragraph(f"<b>Generated On:</b> {datetime.now().strftime('%d %b %Y, %I:%M %p')}", styles["Normal"]))
    elements.append(Spacer(1, 14))

    total, taken, missed, pending, pct = stats
    summary_data = [
        ["Total Scheduled", "Taken Doses", "Missed Doses", "Pending/Snoozed", "Adherence %"],
        [str(total), str(taken), str(missed), str(pending), f"{pct}%"],
    ]
    summary_table = Table(summary_data, colWidths=[105, 95, 95, 110, 95])
    summary_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0d9488")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 8),
        ("BACKGROUND", (0, 1), (-1, 1), colors.HexColor("#f0fdfa")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
    ]))
    elements.append(summary_table)
    elements.append(Spacer(1, 18))

    elements.append(Paragraph("<b>Detailed Medication Log</b>", styles["Heading3"]))
    elements.append(Spacer(1, 6))

    table_data = [["Date & Time", "Medicine", "Dosage", "Food Instruction", "Status"]]
    for trk in records[:100]:
        rem = trk.reminder
        med = rem.schedule.medicine
        table_data.append([
            rem.reminder_datetime.strftime("%d-%m-%Y %I:%M %p"),
            med.medicine_name,
            med.dosage,
            med.food_instruction,
            trk.medicine_status,
        ])

    if len(table_data) == 1:
        table_data.append(["No records found", "-", "-", "-", "-"])

    detail_table = Table(table_data, colWidths=[125, 125, 75, 105, 70])
    detail_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f172a")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("ALIGN", (0, 0), (-1, -1), "LEFT"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
    ]))
    elements.append(detail_table)

    doc.build(elements)
    buffer.seek(0)
    return buffer
