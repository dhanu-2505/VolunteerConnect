from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from django.db.models import Count, Q
from django.db.models.functions import ExtractWeekDay
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.http import HttpResponse
import csv
from datetime import date, datetime, time, timedelta, timezone as datetime_timezone

from announcements.models import Announcement
from events.models import Event, EventProposal, Zone, ZoneLeadAssignment
from events.permissions import can_manage_event
from shifts.models import Shift, Signup
from attendance.models import Attendance
from .forms import RegistrationForm, VolunteerProfileForm, VolunteerAvailabilityForm, EventApplicationForm
from .models import AuditLog, User, Notification, audit_log
from .models import VolunteerProfile, VolunteerAvailability, EventApplication, AllocationRun, AllocationRecommendation, Incident, ReplacementRequest
from .analytics import date_bucket, format_date_bucket


def home(request):
    return render(request, "home.html", {
        "featured_events": [],
        "total_volunteers": 0,
        "total_events": 0,
        "total_shifts": 0,
        "available_seats": 0,
    })


class SignInView(LoginView):
    template_name = "accounts/login.html"

    def form_valid(self, form):
        user = form.get_user()
        audit_log(user, "login", "User", user.pk)
        return super().form_valid(form)


class SignOutView(LogoutView):
    next_page = "home"


def register(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    if request.method == "POST":
        form = RegistrationForm(request.POST)
        if form.is_valid():
            user = form.save(commit=False)
            user.role = User.Role.VOLUNTEER
            user.save()
            audit_log(user, "user_registration", "User", user.pk)
            login(request, user)
            messages.success(request, "Welcome to VolunteerConnect.")
            return redirect("dashboard")
    else:
        form = RegistrationForm()
    return render(request, "accounts/register.html", {"form": form})


@login_required
def profile(request):
    volunteer_profile, _ = VolunteerProfile.objects.get_or_create(user=request.user)
    if request.method == "POST":
        form = VolunteerProfileForm(request.POST, request.FILES, instance=volunteer_profile)
        if form.is_valid():
            form.save()
            name_parts = form.cleaned_data["full_name"].strip().split(maxsplit=1)
            request.user.first_name = name_parts[0] if name_parts else ""
            request.user.last_name = name_parts[1] if len(name_parts) > 1 else ""
            request.user.email = request.POST.get("email", request.user.email)
            request.user.phone = form.cleaned_data["phone"]
            request.user.save(update_fields=["first_name", "last_name", "email", "phone"])
            audit_log(request.user, "profile_update", "User", request.user.pk)
            messages.success(request, "Profile updated.")
            return redirect("profile")
    else:
        form = VolunteerProfileForm(instance=volunteer_profile)
    availability = VolunteerAvailability.objects.filter(volunteer=request.user)
    applications = EventApplication.objects.filter(volunteer=request.user).select_related("event")
    return render(request, "accounts/profile.html", {
        "form": form,
        "availability": availability,
        "applications": applications,
    })


@login_required
@require_POST
def availability_add(request):
    if not request.user.role == User.Role.VOLUNTEER:
        return redirect("dashboard")
    form = VolunteerAvailabilityForm(request.POST)
    if form.is_valid():
        cleaned = form.cleaned_data
        if cleaned["date"] < timezone.localdate():
            messages.error(request, "Availability must be for today or a future date.")
        elif cleaned["end_time"] <= cleaned["start_time"]:
            messages.error(request, "Availability end time must be after the start time.")
        else:
            availability, _ = VolunteerAvailability.objects.update_or_create(
                volunteer=request.user,
                date=cleaned["date"],
                start_time=cleaned["start_time"],
                end_time=cleaned["end_time"],
                defaults={"notes": cleaned["notes"]},
            )
            audit_log(request.user, "availability_update", "VolunteerAvailability", availability.pk)
            messages.success(request, "Availability saved.")
    else:
        messages.error(request, "Please enter valid availability details.")
    return redirect("profile")


@login_required
@require_POST
def availability_delete(request, pk):
    if request.user.role != User.Role.VOLUNTEER:
        return redirect("dashboard")
    availability = get_object_or_404(VolunteerAvailability, pk=pk, volunteer=request.user)
    audit_log(request.user, "availability_delete", "VolunteerAvailability", availability.pk)
    availability.delete()
    messages.success(request, "Availability removed.")
    return redirect("profile")


@login_required
@require_POST
def incident_report(request):
    event_id = request.POST.get("event")
    zone_id = request.POST.get("zone") or None
    event = get_object_or_404(Event, pk=event_id)
    if not (
        request.user.is_administrator()
        or can_manage_event(request.user, event)
    ):
        if not request.user.is_zone_lead() or not zone_id or not ZoneLeadAssignment.objects.filter(
            lead=request.user, zone_id=zone_id, event=event, is_active=True
        ).exists():
            audit_log(request.user, "permission_denied", "Incident", result=AuditLog.Result.DENIED)
            return redirect("dashboard")
    incident = Incident.objects.create(
        event=event,
        zone_id=zone_id,
        reporter=request.user,
        title=request.POST.get("title", "Operational incident").strip(),
        description=request.POST.get("description", "").strip(),
        severity=request.POST.get("severity", "medium"),
    )
    audit_log(request.user, "incident_report", "Incident", incident.pk)
    messages.success(request, "Operational incident reported.")
    return redirect("zone_dashboard")


@login_required
def event_apply(request, event_id):
    if request.user.role != User.Role.VOLUNTEER:
        return redirect("dashboard")
    event = get_object_or_404(
        Event,
        pk=event_id,
        published=True,
        lifecycle_status__in=[Event.Status.PUBLISHED, Event.Status.ACTIVE],
        archived=False,
    )
    now = timezone.now()
    if event.registration_open_at and now < event.registration_open_at:
        messages.error(request, "Applications have not opened for this event.")
        return redirect("event_detail", pk=event.pk)
    if event.registration_close_at and now > event.registration_close_at:
        messages.error(request, "Applications are closed for this event.")
        return redirect("event_detail", pk=event.pk)
    application, _ = EventApplication.objects.get_or_create(volunteer=request.user, event=event)
    if request.method == "POST":
        form = EventApplicationForm(request.POST, instance=application, event=event)
        if form.is_valid():
            application = form.save(commit=False)
            application.status = EventApplication.Status.SUBMITTED
            application.save()
            form.save_m2m()
            audit_log(request.user, "event_application_submitted", "EventApplication", application.pk)
            Notification.objects.create(
                user=request.user,
                title="Event application submitted",
                message=f"Your application for {event.title} is under review.",
                notification_type="application",
                event=event,
            )
            messages.success(request, "Application submitted.")
            return redirect("profile")
    else:
        form = EventApplicationForm(instance=application, event=event)
    return render(request, "events/event_apply.html", {"event": event, "form": form, "application": application})


@login_required
def dashboard(request):
    user = request.user
    if user.role == User.Role.ORGANIZER and not user.organizer_approved and not user.has_event_coordinator_assignment():
        messages.warning(request, "Organizer access is awaiting administrator approval.")
        return redirect("home")
    if user.is_administrator():
        return redirect("admin_dashboard")
    if user.has_event_coordinator_assignment():
        return redirect("organizer_dashboard")
    if user.is_organizer():
        return redirect("organizer_dashboard")
    if user.is_zone_lead():
        return redirect("zone_dashboard")
    return redirect("volunteer_dashboard")


@login_required
def volunteer_dashboard(request):
    if request.user.role not in {User.Role.VOLUNTEER}:
        if request.user.is_administrator():
            return redirect("admin_dashboard")
        return redirect("dashboard")
    signups = request.user.signups.select_related("shift", "shift__event", "shift__zone").order_by("-registered_at")
    now = timezone.now()
    upcoming = signups.filter(status="confirmed", shift__start_at__gte=now)
    announcements = Announcement.objects.filter(event__isnull=False).order_by("-created_at")[:5]
    completed = signups.filter(status="confirmed", shift__end_at__lt=now).count()
    attended_signup_ids = set(Attendance.objects.filter(
        signup__volunteer=request.user,
        status__in=[Attendance.Status.PRESENT, Attendance.Status.LATE],
    ).values_list("signup_id", flat=True))
    attendance_by_signup = {
        row.signup_id: row
        for row in Attendance.objects.filter(signup_id__in=attended_signup_ids)
    }
    volunteer_hours = 0
    for signup in signups.filter(status="confirmed"):
        record = attendance_by_signup.get(signup.pk)
        if record:
            if record.checked_in_at and record.checked_out_at:
                volunteer_hours += max(
                    0, (record.checked_out_at - record.checked_in_at).total_seconds() / 3600
                )
            else:
                volunteer_hours += max(
                    0, (signup.shift.end_at - signup.shift.start_at).total_seconds() / 3600
                )
    confirmed = signups.filter(status="confirmed").count()
    leaderboard = (
        User.objects.filter(signups__status="confirmed")
        .annotate(participations=Count("signups", filter=Q(signups__status="confirmed")))
        .order_by("-participations", "username")[:5]
    )
    recommendations = (
        Shift.objects.filter(status=Shift.Status.OPEN, start_at__gte=now)
        .exclude(signups__volunteer=request.user, signups__status="confirmed")
        .select_related("event", "zone")
        .order_by("start_at")[:5]
    )
    attendance_records = Attendance.objects.filter(signup__in=signups)
    attendance_marked = attendance_records.count()
    attendance_present = attendance_records.filter(status__in=["present", "late"]).count()
    attendance_percentage = round((attendance_present / attendance_marked * 100), 1) if attendance_marked else 0
    notifications = request.user.notifications.all()[:10]
    upcoming_events = Event.objects.filter(
        published=True, archived=False, start_at__gte=now,
        shifts__signups__volunteer=request.user,
        shifts__signups__status="confirmed",
    ).distinct().order_by("start_at")[:5]
    recent_activity = AuditLog.objects.filter(user=request.user).select_related("user").order_by("-timestamp")[:10]
    personal_months = list(
        signups.filter(status=Signup.Status.CONFIRMED)
        .annotate(bucket=date_bucket("registered_at", "month"))
        .values("bucket").annotate(value=Count("id")).order_by("bucket")
    )
    activity_days = list(
        signups.filter(registered_at__gte=now - timedelta(days=27))
        .annotate(bucket=date_bucket("registered_at", "day"))
        .values("bucket").annotate(value=Count("id")).order_by("bucket")
    )
    weekday_rows = signups.filter(registered_at__gte=now - timedelta(days=27)).annotate(
        weekday=ExtractWeekDay("registered_at", tzinfo=datetime_timezone.utc)
    ).values("weekday").annotate(value=Count("id"))
    weekday_counts = {(int(row["weekday"]) + 5) % 7: row["value"] for row in weekday_rows}
    weekday_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    weekday_max = max(weekday_counts.values(), default=0)
    weekly_activity = [
        {
            "label": name,
            "value": weekday_counts.get(index, 0),
            "intensity": round(weekday_counts.get(index, 0) / weekday_max, 2) if weekday_max else 0,
        }
        for index, name in enumerate(weekday_names)
    ]
    personal_attendance = list(
        attendance_records.values("status").annotate(value=Count("id")).order_by("status")
    )
    chart_data = {
        "labels": [format_date_bucket(row["bucket"], "month") for row in personal_months],
        "registrations": [row["value"] for row in personal_months],
        "activityLabels": [format_date_bucket(row["bucket"], "day") for row in activity_days],
        "activityValues": [row["value"] for row in activity_days],
        "weekdayLabels": [row["label"] for row in weekly_activity],
        "weekdayValues": [row["value"] for row in weekly_activity],
        "attendanceLabels": [row["status"].title() for row in personal_attendance],
        "attendanceValues": [row["value"] for row in personal_attendance],
    }
    return render(request, "accounts/volunteer_dashboard.html", {
        "signups": signups, "upcoming": upcoming, "announcements": announcements,
        "completed": completed, "volunteer_hours": round(volunteer_hours, 1), "confirmed": confirmed,
        "leaderboard": leaderboard, "recommendations": recommendations,
        "attendance_percentage": attendance_percentage,
        "milestone_progress": min(round(completed * 100 / 3), 100),
        "notifications": notifications,
        "notification_unread": request.user.notifications.filter(is_read=False).count(),
        "upcoming_events": upcoming_events,
        "recent_activity": recent_activity,
        "chart_data": chart_data,
        "weekly_activity": weekly_activity,
    })


@login_required
def admin_dashboard(request):
    if not request.user.is_administrator():
        audit_log(request.user, "permission_denied", "Dashboard", result=AuditLog.Result.DENIED, reason="Administrator dashboard")
        return redirect("dashboard")
    now = timezone.now()
    period = request.GET.get("period", "30d")
    period_days = {"today": 1, "7d": 7, "30d": 30, "90d": 90}
    if period == "today":
        local_today = timezone.localtime(now).date()
        start_date = timezone.make_aware(datetime.combine(local_today, time.min))
    else:
        start_date = now - timedelta(days=period_days.get(period, 30))
    if period == "custom":
        try:
            start_day = date.fromisoformat(request.GET["start"])
            end_day = date.fromisoformat(request.GET["end"])
            if end_day < start_day:
                raise ValueError("The end date must not precede the start date.")
            start_date = timezone.make_aware(datetime.combine(start_day, time.min))
            end_date = timezone.make_aware(datetime.combine(end_day + timedelta(days=1), time.min))
        except (KeyError, ValueError, TypeError):
            period = "30d"
            start_date = now - timedelta(days=30)
            end_date = now
    else:
        end_date = now
    signups = Signup.objects.filter(registered_at__gte=start_date, registered_at__lt=end_date)
    all_signups = Signup.objects.all()
    attendance = Attendance.objects.filter(signup__registered_at__gte=start_date, signup__registered_at__lt=end_date)
    attendance_present = attendance.filter(status__in=["present", "late"]).count()
    attendance_percentage = round(attendance_present / attendance.count() * 100, 1) if attendance.count() else 0
    event_rows = Event.objects.filter(archived=False).annotate(
        signup_count=Count("shifts__signups", filter=Q(shifts__signups__status="confirmed", shifts__signups__registered_at__gte=start_date, shifts__signups__registered_at__lt=end_date))
    ).order_by("start_at")
    event_participation = [{"label": event.title, "value": event.signup_count} for event in event_rows]
    zone_rows = Zone.objects.annotate(
        signup_count=Count("shifts__signups", filter=Q(shifts__signups__status="confirmed", shifts__signups__registered_at__gte=start_date, shifts__signups__registered_at__lt=end_date)),
        shift_count=Count("shifts", distinct=True),
    ).order_by("name")
    zone_distribution = [{"label": zone.name, "value": zone.signup_count} for zone in zone_rows]
    monthly_registrations = list(
        signups.annotate(bucket=date_bucket("registered_at", "month")).values("bucket").annotate(value=Count("id")).order_by("bucket")
    )
    role_distribution = list(User.objects.values("role").annotate(value=Count("id")).order_by("role"))
    attendance_distribution = list(attendance.values("status").annotate(value=Count("id")).order_by("status"))
    capacity_rows = Shift.objects.annotate(
        confirmed_count=Count("signups", filter=Q(signups__status=Signup.Status.CONFIRMED))
    ).order_by("start_at")[:12]
    user_growth = list(
        User.objects.filter(date_joined__gte=start_date, date_joined__lt=end_date)
        .annotate(bucket=date_bucket("date_joined", "day")).values("bucket").annotate(value=Count("id")).order_by("bucket")
    )
    registration_trend = list(
        signups.annotate(bucket=date_bucket("registered_at", "day")).values("bucket").annotate(value=Count("id")).order_by("bucket")
    )
    chart_data = {
        "labels": [format_date_bucket(row["bucket"], "month") for row in monthly_registrations],
        "registrations": [row["value"] for row in monthly_registrations],
        "eventLabels": [row["label"] for row in event_participation],
        "eventValues": [row["value"] for row in event_participation],
        "zoneLabels": [row["label"] for row in zone_distribution],
        "zoneValues": [row["value"] for row in zone_distribution],
        "roleLabels": [row["role"].replace("_", " ").title() for row in role_distribution],
        "roleValues": [row["value"] for row in role_distribution],
        "attendanceLabels": [row["status"].title() for row in attendance_distribution],
        "attendanceValues": [row["value"] for row in attendance_distribution],
        "capacityLabels": [shift.title for shift in capacity_rows],
        "capacityValues": [round(shift.confirmed_count / shift.capacity * 100, 1) if shift.capacity else 0 for shift in capacity_rows],
        "userGrowthLabels": [format_date_bucket(row["bucket"], "day") for row in user_growth],
        "userGrowthValues": [row["value"] for row in user_growth],
        "trendLabels": [format_date_bucket(row["bucket"], "day") for row in registration_trend],
        "trendValues": [row["value"] for row in registration_trend],
    }
    return render(request, "accounts/admin_dashboard.html", {
        "total_users": User.objects.count(),
        "volunteer_count": User.objects.filter(role=User.Role.VOLUNTEER).count(),
        "organizer_count": User.objects.filter(role=User.Role.ORGANIZER).count(),
        "zone_lead_count": User.objects.filter(role=User.Role.ZONE_LEAD).count(),
        "administrator_count": User.objects.filter(role=User.Role.ADMINISTRATOR).count(),
        "total_events": Event.objects.count(),
        "proposal_review_count": EventProposal.objects.filter(status__in=[
            EventProposal.Status.SUBMITTED,
            EventProposal.Status.COORDINATOR_ASSIGNED,
            EventProposal.Status.RECOMMENDED,
        ]).count(),
        "total_shifts": Shift.objects.count(),
        "total_signups": all_signups.count(),
        "period_signups": signups.count(),
        "confirmed_signups": signups.filter(status="confirmed").count(),
        "attendance_percentage": attendance_percentage,
        "active_shifts": Shift.objects.exclude(status=Shift.Status.CANCELLED).count(),
        "full_shifts": Shift.objects.filter(status=Shift.Status.FULL).count(),
        "period": period,
        "start_date": start_date,
        "end_date": end_date,
        "filter_start_date": start_date.date(),
        "filter_end_date": (end_date - timedelta(seconds=1)).date(),
        "event_participation": event_participation,
        "zone_distribution": zone_distribution,
        "monthly_registrations": [{"label": row["bucket"], "value": row["value"]} for row in monthly_registrations],
        "chart_data": chart_data,
        "audits": AuditLog.objects.select_related("user")[:20],
        "pending_schedules": AllocationRun.objects.filter(status="pending_admin").select_related("event", "organizer_approved_by").order_by("submitted_at"),
        "pending_replacements": ReplacementRequest.objects.filter(status="pending").select_related("signup__volunteer", "signup__shift", "signup__shift__event").order_by("-created_at"),
        "replacement_volunteers": User.objects.filter(role=User.Role.VOLUNTEER, is_active=True).order_by("username"),
        "roles": User.objects.values("role").annotate(count=Count("id")),
    })


@login_required
def user_management(request):
    if not request.user.is_administrator():
        audit_log(request.user, "permission_denied", "User", result=AuditLog.Result.DENIED)
        return redirect("dashboard")
    if request.method == "POST":
        if "create_user" in request.POST:
            username = request.POST.get("username", "").strip()
            email = request.POST.get("email", "").strip()
            role = request.POST.get("role")
            password = request.POST.get("password", "")
            if username and role in dict(User.Role.choices) and password:
                if not User.objects.filter(username=username).exists():
                    user = User.objects.create_user(
                        username=username, email=email, password=password, role=role,
                        organizer_approved=(role != User.Role.ORGANIZER),
                    )
                    audit_log(request.user, "user_create", "User", user.pk, new={"role": role})
                    messages.success(request, "User account created.")
                else:
                    messages.error(request, "That username already exists.")
            return redirect("user_management")
        if "toggle_active" in request.POST:
            user = User.objects.get(pk=request.POST["toggle_active"])
            if user.pk == request.user.pk:
                messages.error(request, "You cannot suspend your own account.")
            else:
                user.is_active = not user.is_active
                user.save(update_fields=["is_active"])
                audit_log(request.user, "user_status_update", "User", user.pk,
                          previous={"is_active": not user.is_active}, new={"is_active": user.is_active})
                messages.success(request, "User status updated.")
            return redirect("user_management")
        if "approve_organizer" in request.POST:
            user = get_object_or_404(User, pk=request.POST["approve_organizer"], role=User.Role.ORGANIZER)
            user.organizer_approved = True
            user.save(update_fields=["organizer_approved"])
            audit_log(request.user, "organizer_approved", "User", user.pk)
            messages.success(request, "Organizer approved.")
            return redirect("user_management")
        user_id = request.POST["user_id"]
        role = request.POST["role"]
        user = User.objects.get(pk=user_id)
        previous = {"role": user.role}
        user.role = role
        if role == User.Role.ORGANIZER and previous["role"] != User.Role.ORGANIZER:
            user.organizer_approved = False
        user.save(update_fields=["role", "organizer_approved"])
        audit_log(request.user, "user_role_update", "User", user.pk, previous,
                  {"role": role, "organizer_approved": user.organizer_approved})
        messages.success(request, "User role updated.")
    return render(request, "accounts/user_management.html", {"users": User.objects.all().order_by("username")})


@login_required
def audit_history(request):
    if not request.user.is_administrator():
        audit_log(request.user, "permission_denied", "AuditLog", result=AuditLog.Result.DENIED)
        return redirect("dashboard")
    return render(request, "accounts/audit_history.html", {
        "audits": AuditLog.objects.select_related("user").all()[:200],
    })


@login_required
def export_users_csv(request):
    if not request.user.is_administrator():
        audit_log(request.user, "permission_denied", "CSVExport", result=AuditLog.Result.DENIED)
        return redirect("dashboard")
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="volunteerconnect-users.csv"'
    writer = csv.writer(response)
    writer.writerow(["username", "email", "first_name", "last_name", "role", "phone", "date_joined"])
    for user in User.objects.all().order_by("username"):
        writer.writerow([user.username, user.email, user.first_name, user.last_name, user.role, user.phone, user.date_joined.isoformat()])
    audit_log(request.user, "csv_export", "User", new={"format": "csv"})
    return response


@login_required
@require_POST
def mark_notification_read(request, pk):
    notification = Notification.objects.filter(pk=pk, user=request.user).first()
    if notification:
        notification.is_read = True
        notification.save(update_fields=["is_read"])
    return redirect(request.META.get("HTTP_REFERER", "dashboard"))
