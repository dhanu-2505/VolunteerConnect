import json
import calendar
import secrets
from datetime import datetime
from datetime import timedelta
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q, Sum, F
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import (
    AuditLog, Notification, audit_log, AllocationRun, AllocationRecommendation,
    ReplacementRequest, ShiftSwapRequest, ApprovalRecord, ScheduleAssignment,
    EventApplication,
)
from accounts.models import User
from accounts.analytics import date_bucket, format_date_bucket
from announcements.models import Announcement
from attendance.models import Attendance
from events.models import Event, Zone, ZoneLeadAssignment
from events.permissions import can_manage_event, has_coordinator_assignments, managed_events_for
from .models import Shift, Signup
from .forms import ShiftForm
from .models import Shift
from .services import (
    RegistrationError, cancel_signup, register_for_shift, generate_allocation,
    assignment_eligibility_error,
)


def _assigned_zone_filter(user, prefix=""):
    condition = Q(pk__in=[])
    assignments = ZoneLeadAssignment.objects.filter(lead=user, is_active=True).values_list(
        "event_id", "zone_id"
    )
    for event_id, zone_id in assignments:
        condition |= Q(**{
            f"{prefix}event_id": event_id,
            f"{prefix}zone_id": zone_id,
        })
    return condition


@login_required
def shift_calendar(request):
    if (
        request.user.role == User.Role.ORGANIZER
        and not request.user.organizer_approved
        and not has_coordinator_assignments(request.user)
    ):
        return redirect("dashboard")
    if request.user.role not in {
        User.Role.VOLUNTEER, User.Role.ORGANIZER, User.Role.ADMINISTRATOR, User.Role.ZONE_LEAD
    }:
        return redirect("dashboard")
    shifts = Shift.objects.filter(status__in=[Shift.Status.OPEN, Shift.Status.FULL]).select_related(
        "event", "zone"
    ).order_by("start_at")
    if request.user.is_administrator():
        pass
    elif request.user.is_organizer() or has_coordinator_assignments(request.user):
        shifts = shifts.filter(event__in=managed_events_for(request.user))
    elif request.user.is_zone_lead():
        shifts = shifts.filter(_assigned_zone_filter(request.user), event__published=True)
    elif request.user.role == User.Role.VOLUNTEER:
        shifts = shifts.filter(
            event__published=True,
            event__lifecycle_status__in=[Event.Status.PUBLISHED, Event.Status.ACTIVE],
        )
    else:
        shifts = shifts.none()
    if request.GET.get("zone"):
        shifts = shifts.filter(zone_id=request.GET["zone"])
    query = request.GET.get("q", "").strip()
    if query:
        shifts = shifts.filter(Q(title__icontains=query) | Q(event__title__icontains=query) | Q(zone__name__icontains=query))
    month_value = request.GET.get("month")
    try:
        month_start = timezone.localtime(timezone.now()).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if month_value:
            month_start = timezone.make_aware(datetime.strptime(month_value + "-01", "%Y-%m-%d"))
    except (ValueError, TypeError):
        month_start = timezone.localtime(timezone.now()).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month_end = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
    month_shifts = shifts.filter(start_at__gte=month_start, start_at__lt=month_end)
    previous_month = (month_start - timedelta(days=1)).replace(day=1)
    next_month = month_end
    registered_shift_ids = []
    if request.user.is_authenticated:
        registered_shift_ids = list(
            Signup.objects.filter(volunteer=request.user, status=Signup.Status.CONFIRMED).values_list("shift_id", flat=True)
        )
    return render(request, "shifts/shift_calendar.html", {
        "shifts": shifts,
        "month_shifts": month_shifts,
        "month_start": month_start,
        "today_month": timezone.localtime(timezone.now()).strftime("%Y-%m"),
        "today_day": timezone.localtime(timezone.now()).day,
        "previous_month": timezone.localtime(previous_month).strftime("%Y-%m"),
        "next_month": timezone.localtime(next_month).strftime("%Y-%m"),
        "month_days": range(1, calendar.monthrange(month_start.year, month_start.month)[1] + 1),
        "month_calendar": calendar.monthcalendar(month_start.year, month_start.month),
        "zones": Zone.objects.filter(shifts__in=shifts).distinct(),
        "registered_shift_ids": registered_shift_ids,
    })


@login_required
@require_POST
def signup(request, pk):
    if request.user.role != User.Role.VOLUNTEER:
        messages.error(request, "Only volunteers can register for shifts.")
        return redirect("dashboard")
    try:
        shift = Shift.objects.select_related("event").get(pk=pk)
        if not shift.event.published or shift.event.lifecycle_status not in {
            Event.Status.PUBLISHED, Event.Status.ACTIVE, Event.Status.DRAFT
        }:
            raise RegistrationError("This event is not open for volunteer registration.")
        if shift.event.allocation_runs.filter(status="approved").exists():
            raise RegistrationError("This schedule has been finalized. Contact the organizer for assignment changes.")
        register_for_shift(request.user, pk)
        messages.success(request, "Shift registration confirmed.")
    except Shift.DoesNotExist:
        messages.error(request, "Shift not found.")
    except RegistrationError as exc:
        messages.error(request, str(exc))
    return redirect("volunteer_dashboard")


@login_required
@require_POST
def cancel(request, pk):
    try:
        cancel_signup(request.user, pk)
        messages.success(request, "Registration cancelled.")
    except RegistrationError as exc:
        messages.error(request, str(exc))
    except Exception:
        messages.error(request, "Registration cancellation failed.")
    return redirect("volunteer_dashboard")


@login_required
@require_POST
def request_replacement(request, signup_id):
    signup = get_object_or_404(Signup.objects.select_related("shift", "shift__event", "shift__zone"), pk=signup_id)
    allowed = (
        signup.volunteer_id == request.user.pk
        or request.user.is_administrator()
        or can_manage_event(request.user, signup.shift.event)
        or (
            request.user.is_zone_lead()
            and ZoneLeadAssignment.objects.filter(
                lead=request.user, event=signup.shift.event,
                zone=signup.shift.zone, is_active=True,
            ).exists()
        )
    )
    if not allowed:
        audit_log(request.user, "permission_denied", "ReplacementRequest", signup.pk,
                  result=AuditLog.Result.DENIED)
        return redirect("dashboard")
    if signup.status != Signup.Status.CONFIRMED:
        messages.error(request, "Only a confirmed registration can request a replacement.")
        return redirect("attendance")
    reason = request.POST.get("reason", "").strip()
    replacement = ReplacementRequest.objects.create(
        signup=signup, requested_by=request.user, reason=reason
    )
    audit_log(request.user, "replacement_requested", "ReplacementRequest", replacement.pk,
              new={"shift_id": signup.shift_id, "reason": reason})
    messages.success(request, "Replacement request submitted for organizer review.")
    return redirect("attendance")


@login_required
@require_POST
def approve_replacement(request, replacement_id):
    replacement = get_object_or_404(ReplacementRequest.objects.select_related(
        "signup", "signup__shift", "signup__shift__event"
    ), pk=replacement_id)
    if not (
        request.user.is_administrator()
        or can_manage_event(request.user, replacement.signup.shift.event)
    ):
        return redirect("dashboard")
    selected_user_id = request.POST.get("replacement")
    if not selected_user_id:
        messages.error(request, "Select a replacement volunteer.")
        return redirect("organizer_dashboard")
    candidate = get_object_or_404(User, pk=selected_user_id, role=User.Role.VOLUNTEER, is_active=True)
    shift = replacement.signup.shift
    eligibility_error = assignment_eligibility_error(candidate, shift)
    if eligibility_error:
        messages.error(request, eligibility_error)
        return redirect("organizer_dashboard")
    if candidate.pk == replacement.signup.volunteer_id:
        messages.error(request, "The absent volunteer cannot replace themselves.")
        return redirect("organizer_dashboard")
    try:
        with transaction.atomic():
            shift = Shift.objects.select_for_update().get(pk=shift.pk)
            replacement.signup.status = Signup.Status.CANCELLED
            replacement.signup.cancelled_at = timezone.now()
            replacement.signup.save(update_fields=["status", "cancelled_at"])
            register_for_shift(candidate, shift.pk)
    except RegistrationError as exc:
        messages.error(request, str(exc))
        return redirect("organizer_dashboard")
    replacement.replacement = candidate
    replacement.status = "approved"
    replacement.reviewed_at = timezone.now()
    replacement.save(update_fields=["replacement", "status", "reviewed_at"])
    Notification.objects.create(
        user=candidate,
        title="Emergency replacement assignment",
        message=f"You have been assigned to {shift.title}.",
        notification_type="replacement",
        event=shift.event,
        shift=shift,
    )
    audit_log(request.user, "replacement_review", "ReplacementRequest", replacement.pk,
              new={"status": replacement.status})
    messages.success(request, "Replacement request reviewed.")
    return redirect("organizer_dashboard")


@login_required
@require_POST
def shift_cancel(request, pk):
    shift = get_object_or_404(Shift, pk=pk)
    if not can_manage_event(request.user, shift.event):
        audit_log(request.user, "permission_denied", "Shift", pk,
                  result=AuditLog.Result.DENIED, reason="Shift cancellation")
        return redirect("dashboard")
    previous = {"status": shift.status}
    shift.status = Shift.Status.CANCELLED
    shift.save(update_fields=["status", "updated_at"])
    audit_log(request.user, "shift_cancel", "Shift", shift.pk, previous,
              {"status": Shift.Status.CANCELLED})
    messages.success(request, "Shift cancelled.")
    return redirect("shift_manage")


@login_required
def shift_manage(request):
    if not request.user.is_administrator() and not managed_events_for(request.user).exists():
        audit_log(request.user, "permission_denied", "Shift", result=AuditLog.Result.DENIED)
        return redirect("dashboard")
    shifts = Shift.objects.select_related("event", "zone")
    if not request.user.is_administrator():
        shifts = shifts.filter(event__in=managed_events_for(request.user))
    return render(request, "shifts/shift_manage.html", {"shifts": shifts.order_by("-start_at")})


@login_required
def shift_create(request):
    if not request.user.is_administrator() and not managed_events_for(request.user).exists():
        return redirect("dashboard")
    if request.method == "POST":
        form = ShiftForm(request.POST, user=request.user)
        if form.is_valid():
            shift = form.save(commit=False)
            if not can_manage_event(request.user, shift.event):
                form.add_error("event", "Select an event you are authorized to manage.")
                return render(request, "shifts/shift_form.html", {"form": form, "title": "Create shift"})
            try:
                shift.full_clean()
            except Exception as exc:
                form.add_error(None, str(exc))
            else:
                if not shift.attendance_token:
                    shift.attendance_token = secrets.token_urlsafe(24)
                shift.save()
                shift.event.zones.add(shift.zone)
                audit_log(request.user, "shift_create", "Shift", shift.pk, new={"title": shift.title})
                messages.success(request, "Shift created.")
                return redirect("shift_manage")
    else:
        form = ShiftForm(user=request.user)
    return render(request, "shifts/shift_form.html", {"form": form, "title": "Create shift"})


@login_required
def shift_edit(request, pk):
    shift = get_object_or_404(Shift, pk=pk)
    if not can_manage_event(request.user, shift.event):
        return redirect("dashboard")
    if request.method == "POST":
        form = ShiftForm(request.POST, instance=shift, user=request.user)
        if form.is_valid():
            previous = {"title": shift.title, "capacity": shift.capacity, "status": shift.status}
            shift = form.save(commit=False)
            if not can_manage_event(request.user, shift.event):
                form.add_error("event", "Select an event you are authorized to manage.")
                return render(request, "shifts/shift_form.html", {"form": form, "title": "Edit shift"})
            try:
                shift.full_clean()
            except Exception as exc:
                form.add_error(None, str(exc))
            else:
                if shift.registration_count > shift.capacity:
                    form.add_error("capacity", "Capacity cannot be lower than confirmed registrations.")
                else:
                    shift.save()
                    shift.event.zones.add(shift.zone)
                    if shift.event.lifecycle_status in {Event.Status.PUBLISHED, Event.Status.ACTIVE}:
                        shift.event.lifecycle_status = Event.Status.CONFIGURED
                        shift.event.published = False
                        shift.event.save(update_fields=["lifecycle_status", "published", "updated_at"])
                        shift.event.allocation_runs.filter(status="approved").update(status="superseded")
                    audit_log(request.user, "shift_update", "Shift", shift.pk, previous,
                               {"title": shift.title, "capacity": shift.capacity, "status": shift.status})
                    messages.success(request, "Shift updated.")
                    return redirect("shift_manage")
    else:
        form = ShiftForm(instance=shift, user=request.user)
    return render(request, "shifts/shift_form.html", {"form": form, "title": "Edit shift"})


@login_required
def organizer_dashboard(request):
    if not request.user.is_administrator() and not managed_events_for(request.user).exists():
        return redirect("dashboard")
    now = timezone.now()
    shifts = Shift.objects.filter(status__in=[Shift.Status.OPEN, Shift.Status.FULL]).select_related(
        "event", "zone"
    ).annotate(confirmed_count=Count("signups", filter=Q(signups__status=Signup.Status.CONFIRMED)))
    all_events = (
        Event.objects.filter(archived=False)
        if request.user.is_administrator()
        else managed_events_for(request.user)
    )
    shifts = shifts.filter(event__in=all_events)
    period = request.GET.get("period", "30d")
    start = timezone.now() - timedelta(days=90 if period == "90d" else 30)
    all_signups = Signup.objects.filter(shift__event__in=all_events)
    signups = all_signups.filter(registered_at__gte=start)
    attendance = Attendance.objects.filter(
        signup__shift__event__in=all_events,
        signup__registered_at__gte=start,
    )
    attendance_count = attendance.count()
    attendance_percentage = round(attendance.filter(status__in=["present", "late"]).count() / attendance_count * 100, 1) if attendance_count else 0
    event_participation = [
        {"label": event.title, "value": event.signup_count}
        for event in all_events.annotate(
            signup_count=Count(
                "shifts__signups",
                filter=Q(
                    shifts__signups__status=Signup.Status.CONFIRMED,
                    shifts__signups__registered_at__gte=start,
                ),
            )
        ).order_by("start_at")
    ]
    visible_zones = Zone.objects.filter(events__in=all_events).distinct()
    zone_distribution = [
        {"label": zone.name, "value": zone.signup_count}
        for zone in visible_zones.annotate(
            signup_count=Count(
                "shifts__signups",
                filter=Q(
                    shifts__signups__status=Signup.Status.CONFIRMED,
                    shifts__signups__registered_at__gte=start,
                ),
            )
        ).order_by("name")
    ]
    monthly_registrations = list(signups.annotate(bucket=date_bucket("registered_at", "month")).values("bucket").annotate(value=Count("id")).order_by("bucket"))
    daily_registrations = list(signups.annotate(bucket=date_bucket("registered_at", "day")).values("bucket").annotate(value=Count("id")).order_by("bucket"))
    role_counts = list(
        User.objects.filter(signups__shift__event__in=all_events)
        .values("role").annotate(value=Count("id", distinct=True)).order_by("role")
    )
    attendance_counts = list(attendance.values("status").annotate(value=Count("id")).order_by("status"))
    capacity_rows = Shift.objects.filter(event__in=all_events).annotate(
        confirmed_count=Count("signups", filter=Q(signups__status=Signup.Status.CONFIRMED))
    ).order_by("start_at")[:12]
    chart_data = {
        "labels": [format_date_bucket(row["bucket"], "month") for row in monthly_registrations],
        "registrations": [row["value"] for row in monthly_registrations],
        "trendLabels": [format_date_bucket(row["bucket"], "day") for row in daily_registrations],
        "trendValues": [row["value"] for row in daily_registrations],
        "eventLabels": [row["label"] for row in event_participation],
        "eventValues": [row["value"] for row in event_participation],
        "zoneLabels": [row["label"] for row in zone_distribution],
        "zoneValues": [row["value"] for row in zone_distribution],
        "roleLabels": [row["role"].replace("_", " ").title() for row in role_counts],
        "roleValues": [row["value"] for row in role_counts],
        "attendanceLabels": [row["status"].title() for row in attendance_counts],
        "attendanceValues": [row["value"] for row in attendance_counts],
        "capacityLabels": [shift.title for shift in capacity_rows],
        "capacityValues": [round(shift.confirmed_count / shift.capacity * 100, 1) if shift.capacity else 0 for shift in capacity_rows],
    }
    return render(request, "accounts/organizer_dashboard.html", {
        "upcoming": shifts.filter(start_at__gte=now).order_by("start_at")[:10],
        "announcements": Announcement.objects.filter(event__in=all_events).order_by("-created_at")[:5],
        "total_events": all_events.count(),
        "total_shifts": Shift.objects.filter(event__in=all_events).count(),
        "total_volunteers": User.objects.filter(role=User.Role.VOLUNTEER, signups__shift__event__in=all_events).distinct().count(),
        "confirmed_signups": all_signups.filter(status=Signup.Status.CONFIRMED).count(),
        "available_seats": sum(max(0, shift.capacity - shift.confirmed_count) for shift in shifts),
        "published_events": all_events.filter(published=True).count(),
        "full_shifts": Shift.objects.filter(event__in=all_events, status=Shift.Status.FULL).count(),
        "total_signups": all_signups.count(),
        "period_signups": signups.count(),
        "period": period,
        "attendance_percentage": attendance_percentage,
        "event_participation": event_participation,
        "zone_distribution": zone_distribution,
        "monthly_registrations": [{"label": row["bucket"], "value": row["value"]} for row in monthly_registrations],
        "recent_signups": signups.select_related("volunteer", "shift", "shift__event").order_by("-registered_at")[:10],
        "recent_activity": AuditLog.objects.filter(entity_type__in=["Shift", "Event"]).select_related("user").order_by("-timestamp")[:10] if request.user.is_administrator() else AuditLog.objects.filter(
            Q(entity_type="Event", entity_id__in=all_events.values("pk"))
            | Q(entity_type="Shift", entity_id__in=shifts.values("pk"))
        ).select_related("user").order_by("-timestamp")[:10],
        "pending_replacements": ReplacementRequest.objects.filter(
            status="pending", signup__shift__event__in=all_events
        ).select_related("signup__volunteer", "signup__shift", "signup__shift__event", "requested_by").order_by("-created_at"),
        "replacement_volunteers": User.objects.filter(role=User.Role.VOLUNTEER, is_active=True).order_by("username"),
        "chart_data": chart_data,
    })


@login_required
def zone_dashboard(request):
    if not (request.user.is_zone_lead() or request.user.is_administrator()):
        return redirect("dashboard")
    zones = Zone.objects.filter(
        lead_assignments__lead=request.user,
        lead_assignments__is_active=True,
    )
    if request.user.is_administrator():
        zones = Zone.objects.all()
    zone_ids = list(zones.values_list("id", flat=True))
    zones = list(zones.distinct())
    zone_shift_query = Shift.objects.filter(zone_id__in=zone_ids)
    zone_signup_query = Signup.objects.filter(shift__zone_id__in=zone_ids)
    if not request.user.is_administrator():
        zone_shift_query = zone_shift_query.filter(_assigned_zone_filter(request.user))
        zone_signup_query = zone_signup_query.filter(_assigned_zone_filter(request.user, "shift__"))
    zone_shifts = list(
        zone_shift_query
        .select_related("event", "zone")
        .annotate(confirmed_count=Count("signups", filter=Q(signups__status=Signup.Status.CONFIRMED)))
    )
    zone_signups = zone_signup_query
    attendance = Attendance.objects.filter(signup__in=zone_signup_query)
    attendance_count = attendance.count()
    attendance_percentage = round(attendance.filter(status__in=["present", "late"]).count() / attendance_count * 100, 1) if attendance_count else 0
    zone_announcements = Announcement.objects.filter(zone_id__in=zone_ids)
    if not request.user.is_administrator():
        zone_announcements = zone_announcements.filter(
            zone__lead_assignments__lead=request.user,
            zone__lead_assignments__is_active=True,
            zone__lead_assignments__event_id=F("event_id"),
        )
    zone_announcements = zone_announcements.order_by("-created_at")[:10]
    recent_signups = zone_signups.select_related("volunteer", "shift", "shift__event").order_by("-registered_at")[:10]
    zone_rows = []
    for zone in zones:
        assigned_shifts = [shift for shift in zone_shifts if shift.zone_id == zone.pk]
        zone_registered = sum(shift.confirmed_count for shift in assigned_shifts)
        zone_capacity = sum(shift.capacity for shift in assigned_shifts)
        zone.shift_count = len(assigned_shifts)
        zone_rows.append({
            "label": zone.name,
            "shifts": zone.shift_count,
            "capacity": zone_capacity,
            "registered": zone_registered,
            "available": sum(max(0, shift.capacity - shift.confirmed_count) for shift in assigned_shifts),
        })
    return render(request, "accounts/zone_dashboard.html", {
        "zones": zones,
        "shifts": sorted(zone_shifts, key=lambda shift: shift.start_at),
        "zone_signups": zone_signups.count(),
        "confirmed_zone_signups": zone_signups.filter(status="confirmed").count(),
        "available_seats": sum(max(0, shift.capacity - shift.confirmed_count) for shift in zone_shifts),
        "attendance_percentage": attendance_percentage,
        "zone_announcements": zone_announcements,
        "recent_signups": recent_signups,
        "upcoming_schedules": [shift for shift in sorted(zone_shifts, key=lambda shift: shift.start_at) if shift.start_at >= timezone.now()][:10],
        "zone_metrics": zone_rows,
        "chart_data": {
            "zoneLabels": [row["label"] for row in zone_rows],
            "zoneValues": [row["registered"] for row in zone_rows],
            "capacityLabels": [row["label"] for row in zone_rows],
            "capacityValues": [round((row["registered"] / row["capacity"]) * 100, 1) if row["capacity"] else 0 for row in zone_rows],
        },
    })


@login_required
@require_POST
def generate_schedule(request, event_id):
    event = get_object_or_404(Event, pk=event_id)
    if not can_manage_event(request.user, event):
        return redirect("dashboard")
    try:
        run = generate_allocation(event, request.user)
    except RegistrationError as exc:
        messages.error(request, str(exc))
        return redirect("event_manage")
    event.lifecycle_status = Event.Status.CONFIGURED
    event.published = False
    event.save(update_fields=["lifecycle_status", "published", "updated_at"])
    messages.success(request, "Allocation proposals generated. Review and approve them before publishing.")
    return redirect("allocation_review", run_id=run.pk)


@login_required
def allocation_review(request, run_id):
    run = get_object_or_404(AllocationRun.objects.select_related("event"), pk=run_id)
    if not can_manage_event(request.user, run.event):
        return redirect("dashboard")
    recommendations = run.recommendations.select_related(
        "volunteer", "shift", "shift__zone", "assignment"
    ).order_by("shift__start_at", "-score")
    if request.method == "POST":
        if run.status != "draft":
            messages.error(request, "This schedule version is locked. Generate a new version to make changes.")
            return redirect("allocation_review", run_id=run.pk)
        recommendation_id = request.POST.get("recommendation_id")
        accepted = request.POST.get("decision") == "accept"
        recommendation = recommendations.get(pk=recommendation_id)
        shift = recommendation.shift
        if accepted:
            eligibility_error = assignment_eligibility_error(recommendation.volunteer, shift)
            confirmed_count = shift.signups.filter(status=Signup.Status.CONFIRMED).count()
            overlap = Signup.objects.filter(
                volunteer=recommendation.volunteer,
                status=Signup.Status.CONFIRMED,
            ).filter(
                Q(shift__start_at__lt=shift.end_at) & Q(shift__end_at__gt=shift.start_at)
            ).exists()
            proposal_conflict = ScheduleAssignment.objects.filter(
                run=run,
                volunteer=recommendation.volunteer,
                status=ScheduleAssignment.Status.PROPOSED,
            ).exclude(shift=shift).filter(
                Q(shift__start_at__lt=shift.end_at) & Q(shift__end_at__gt=shift.start_at)
            ).exists()
            seats_used = ScheduleAssignment.objects.filter(
                run=run, shift=shift, status=ScheduleAssignment.Status.PROPOSED
            ).exclude(volunteer=recommendation.volunteer).count()
            if recommendation.rejected_reason:
                messages.error(request, recommendation.rejected_reason)
            elif eligibility_error:
                messages.error(request, eligibility_error)
            elif confirmed_count + seats_used >= shift.capacity:
                messages.error(request, "Shift is at capacity.")
            elif overlap or proposal_conflict:
                messages.error(request, "Assignment rejected because of an overlap.")
            else:
                conflicting_assignments = ScheduleAssignment.objects.filter(
                    run=run,
                    volunteer=recommendation.volunteer,
                    status=ScheduleAssignment.Status.PROPOSED,
                ).filter(
                    Q(shift__start_at__lt=shift.end_at) & Q(shift__end_at__gt=shift.start_at)
                )
                conflicting_recommendations = list(conflicting_assignments.values_list("recommendation_id", flat=True))
                run.recommendations.filter(
                    Q(shift=shift) | Q(pk__in=conflicting_recommendations)
                ).update(accepted=False)
                conflicting_assignments.delete()
                ScheduleAssignment.objects.create(
                    run=run, shift=shift, volunteer=recommendation.volunteer,
                    recommendation=recommendation,
                )
                run.recommendations.filter(shift=shift).update(accepted=False)
                recommendation.accepted = True
                recommendation.save(update_fields=["accepted"])
        else:
            recommendation.accepted = False
            recommendation.save(update_fields=["accepted"])
            ScheduleAssignment.objects.filter(
                run=run, recommendation=recommendation
            ).delete()
        return redirect("allocation_review", run_id=run.pk)
    return render(request, "shifts/allocation_review.html", {
        "run": run,
        "recommendations": recommendations,
        "approvals": run.approval_records.select_related("approver"),
    })


@login_required
@require_POST
def approve_schedule(request, run_id):
    run = get_object_or_404(AllocationRun.objects.select_related("event"), pk=run_id)
    if request.user.is_administrator() or not can_manage_event(request.user, run.event):
        return redirect("dashboard")
    if request.POST.get("decision") == "reject":
        run.status = "revision_required"
        run.save(update_fields=["status"])
        run.approval_records.create(
            approver=request.user,
            approver_role="organizer",
            decision="rejected",
            comments=request.POST.get("comments", ""),
            schedule_version=run.version,
        )
        run.event.lifecycle_status = Event.Status.CONFIGURED
        run.event.published = False
        run.event.save(update_fields=["lifecycle_status", "published", "updated_at"])
        audit_log(request.user, "organizer_schedule_rejected", "AllocationRun", run.pk)
        messages.success(request, "Schedule returned for revision.")
    else:
        if run.status != "draft":
            messages.error(request, "Only draft schedule versions may be submitted.")
            return redirect("allocation_review", run_id=run.pk)
        validation_errors = []
        for assignment in run.assignments.filter(recommendation__accepted=True).select_related(
            "volunteer", "shift"
        ):
            error = assignment_eligibility_error(assignment.volunteer, assignment.shift)
            if error:
                validation_errors.append(f"{assignment.volunteer.username}: {error}")
        if validation_errors:
            messages.error(request, "Schedule needs revision before approval. " + "; ".join(validation_errors[:3]))
            return redirect("allocation_review", run_id=run.pk)
        run.status = "pending_admin"
        run.submitted_at = timezone.now()
        run.organizer_approved_at = timezone.now()
        run.organizer_approved_by = request.user
        run.save(update_fields=["status", "submitted_at", "organizer_approved_at", "organizer_approved_by"])
        run.approval_records.create(
            approver=request.user,
            approver_role="organizer",
            decision="approved",
            comments=request.POST.get("comments", ""),
            schedule_version=run.version,
        )
        run.event.lifecycle_status = Event.Status.AWAITING_APPROVAL
        run.event.save(update_fields=["lifecycle_status", "updated_at"])
        Notification.objects.bulk_create([
            Notification(
                user=administrator,
                title="Schedule requires final approval",
                message=f"{run.event.title} schedule version {run.version} is awaiting administrator approval.",
                notification_type="schedule_approval",
                event=run.event,
            )
            for administrator in User.objects.filter(role=User.Role.ADMINISTRATOR, is_active=True)
        ])
        audit_log(request.user, "organizer_schedule_approved", "AllocationRun", run.pk,
                  new={"version": run.version, "status": run.status})
        messages.success(request, "Organizer approval recorded. Schedule submitted for administrator approval.")
    return redirect("allocation_review", run_id=run.pk)


@login_required
@require_POST
def final_approve_schedule(request, run_id):
    from django.db import transaction

    if not request.user.is_administrator():
        return redirect("dashboard")
    run = get_object_or_404(AllocationRun.objects.select_related("event"), pk=run_id)
    if run.status != "pending_admin" or not run.organizer_approved_at:
        messages.error(request, "This schedule has not received organizer approval.")
        return redirect("allocation_review", run_id=run.pk)
    if request.POST.get("decision") == "reject":
        run.status = "revision_required"
        run.save(update_fields=["status"])
        run.approval_records.create(
            approver=request.user,
            approver_role="administrator",
            decision="rejected",
            comments=request.POST.get("comments", ""),
            schedule_version=run.version,
        )
        run.event.lifecycle_status = Event.Status.CONFIGURED
        run.event.published = False
        run.event.save(update_fields=["lifecycle_status", "published", "updated_at"])
        audit_log(request.user, "administrator_schedule_rejected", "AllocationRun", run.pk,
                  new={"version": run.version})
        messages.success(request, "Schedule returned to the organizer for revision.")
        return redirect("allocation_review", run_id=run.pk)

    try:
        with transaction.atomic():
            run = AllocationRun.objects.select_for_update().select_related("event").get(pk=run_id)
            assignments = list(
                run.assignments.select_for_update().select_related("shift", "volunteer").order_by("shift__start_at")
            )
            accepted_keys = {
                (assignment.shift_id, assignment.volunteer_id)
                for assignment in assignments
                if assignment.recommendation.accepted is True
            }
            previous_assignments = ScheduleAssignment.objects.select_for_update().filter(
                run__event=run.event,
                run__status="superseded",
                status=ScheduleAssignment.Status.APPROVED,
            ).select_related("shift", "volunteer")
            for previous in previous_assignments:
                if (previous.shift_id, previous.volunteer_id) in accepted_keys:
                    continue
                signup = Signup.objects.filter(
                    shift_id=previous.shift_id,
                    volunteer_id=previous.volunteer_id,
                    status=Signup.Status.CONFIRMED,
                ).first()
                if signup:
                    signup.status = Signup.Status.CANCELLED
                    signup.cancelled_at = timezone.now()
                    signup.save(update_fields=["status", "cancelled_at"])
                    Notification.objects.create(
                        user=previous.volunteer,
                        title="Schedule assignment changed",
                        message=f"Your previous assignment for {previous.shift.title} was changed in the approved schedule.",
                        notification_type="schedule_update",
                        event=run.event,
                        shift=previous.shift,
                    )
                previous.status = ScheduleAssignment.Status.REJECTED
                previous.save(update_fields=["status"])
            for shift in run.event.shifts.exclude(status=Shift.Status.CANCELLED):
                shift.status = (
                    Shift.Status.FULL
                    if shift.registration_count >= shift.capacity
                    else Shift.Status.OPEN
                )
                shift.save(update_fields=["status", "updated_at"])
            for assignment in assignments:
                if assignment.recommendation.accepted is not True:
                    continue
                eligibility_error = assignment_eligibility_error(assignment.volunteer, assignment.shift)
                if eligibility_error:
                    raise RegistrationError(eligibility_error)
                existing_signup = Signup.objects.filter(
                    volunteer=assignment.volunteer,
                    shift=assignment.shift,
                    status=Signup.Status.CONFIRMED,
                ).exists()
                if not existing_signup:
                    register_for_shift(assignment.volunteer, assignment.shift_id)
                assignment.status = ScheduleAssignment.Status.APPROVED
                assignment.save(update_fields=["status"])
            run.status = "approved"
            run.approved_at = timezone.now()
            run.approved_by = request.user
            run.save(update_fields=["status", "approved_at", "approved_by"])
            run.approval_records.create(
                approver=request.user,
                approver_role="administrator",
                decision="approved",
                comments=request.POST.get("comments", ""),
                schedule_version=run.version,
            )
            run.event.lifecycle_status = Event.Status.PUBLISHED
            run.event.published = True
            run.event.save(update_fields=["lifecycle_status", "published", "updated_at"])
            selected_volunteer_ids = {
                assignment.volunteer_id
                for assignment in assignments
                if assignment.status == ScheduleAssignment.Status.APPROVED
            }
            applications = EventApplication.objects.filter(
                event=run.event,
                status__in=[
                    EventApplication.Status.SUBMITTED,
                    EventApplication.Status.UNDER_REVIEW,
                    EventApplication.Status.CONFIRMED,
                ],
            )
            application_rows = list(applications.select_related("volunteer"))
            applications.exclude(volunteer_id__in=selected_volunteer_ids).update(
                status=EventApplication.Status.WAITLISTED
            )
            applications.filter(volunteer_id__in=selected_volunteer_ids).update(
                status=EventApplication.Status.CONFIRMED
            )
            for application in application_rows:
                decision = (
                    "confirmed"
                    if application.volunteer_id in selected_volunteer_ids
                    else "waitlisted"
                )
                Notification.objects.create(
                    user=application.volunteer,
                    title="Event application decision",
                    message=f"Your application for {run.event.title} is {decision}.",
                    notification_type="application_decision",
                    event=run.event,
                )
            for assignment in assignments:
                if assignment.status == ScheduleAssignment.Status.APPROVED:
                    Notification.objects.create(
                        user=assignment.volunteer,
                        title="Schedule approved",
                        message=f"You have been assigned to {assignment.shift.title} for {run.event.title}.",
                        notification_type="allocation",
                        event=run.event,
                        shift=assignment.shift,
                    )
            audit_log(request.user, "administrator_schedule_approved", "AllocationRun", run.pk,
                      new={"version": run.version, "assignments": len(assignments)})
    except RegistrationError as exc:
        messages.error(request, f"Schedule validation failed; no assignments were published: {exc}")
        return redirect("allocation_review", run_id=run.pk)
    messages.success(request, "Final schedule approved and assignments published.")
    return redirect("allocation_review", run_id=run.pk)


@login_required
def live_dashboard(request):
    now = timezone.now()
    user = request.user
    shifts = Shift.objects.annotate(
        confirmed_count=Count("signups", filter=Q(signups__status=Signup.Status.CONFIRMED))
    )
    if user.is_administrator():
        pass
    elif user.is_organizer() or has_coordinator_assignments(user):
        shifts = shifts.filter(event__in=managed_events_for(user))
    elif user.is_zone_lead():
        shifts = shifts.filter(_assigned_zone_filter(user))
    elif user.role == User.Role.VOLUNTEER:
        shifts = shifts.filter(
            event__published=True,
            event__lifecycle_status__in=[Event.Status.PUBLISHED, Event.Status.ACTIVE],
        )
    else:
        shifts = shifts.none()
    fully_booked = shifts.filter(status=Shift.Status.FULL).count()
    available_seats = sum(
        max(0, shift.capacity - shift.confirmed_count)
        for shift in shifts.filter(status=Shift.Status.OPEN)
    )
    signups = Signup.objects.filter(status=Signup.Status.CONFIRMED)
    if user.is_zone_lead() and not user.is_administrator():
        signups = signups.filter(_assigned_zone_filter(user, "shift__"))
    elif user.role == User.Role.VOLUNTEER:
        signups = signups.filter(volunteer=user)
    elif user.is_organizer() or has_coordinator_assignments(user):
        signups = signups.filter(shift__event__in=managed_events_for(user))
    recent_signups = signups.select_related("volunteer", "shift").order_by("-registered_at")
    monthly = list(signups.annotate(bucket=date_bucket("registered_at", "month")).values("bucket").annotate(value=Count("id")).order_by("bucket"))
    daily = list(signups.filter(registered_at__gte=now - timedelta(days=27)).annotate(bucket=date_bucket("registered_at", "day")).values("bucket").annotate(value=Count("id")).order_by("bucket"))
    attendance_qs = Attendance.objects.filter(signup__in=signups)
    attendance_rows = list(attendance_qs.values("status").annotate(value=Count("id")).order_by("status"))
    chart_data = {
        "labels": [format_date_bucket(row["bucket"], "month") for row in monthly],
        "registrations": [row["value"] for row in monthly],
        "activityLabels": [format_date_bucket(row["bucket"], "day") for row in daily],
        "activityValues": [row["value"] for row in daily],
        "attendanceLabels": [row["status"].title() for row in attendance_rows],
        "attendanceValues": [row["value"] for row in attendance_rows],
    }
    if user.is_organizer() or user.is_administrator() or has_coordinator_assignments(user):
        event_rows = (
            Event.objects.filter(archived=False)
            if user.is_administrator()
            else managed_events_for(user)
        )
        event_rows = event_rows.annotate(
            signup_count=Count("shifts__signups", filter=Q(shifts__signups__status=Signup.Status.CONFIRMED))
        )
        zone_rows = Zone.objects.filter(events__in=event_rows).distinct().annotate(
            signup_count=Count("shifts__signups", filter=Q(shifts__signups__status=Signup.Status.CONFIRMED))
        )
        role_rows = User.objects.filter(
            signups__shift__event__in=event_rows
        ).values("role").annotate(value=Count("id", distinct=True)).order_by("role")
        capacity_rows = Shift.objects.filter(event__in=event_rows).annotate(
            confirmed_count=Count("signups", filter=Q(signups__status=Signup.Status.CONFIRMED))
        ).order_by("start_at")[:12]
        chart_data.update({
            "eventLabels": [item.title for item in event_rows],
            "eventValues": [item.signup_count for item in event_rows],
            "zoneLabels": [item.name for item in zone_rows],
            "zoneValues": [item.signup_count for item in zone_rows],
            "roleLabels": [row["role"].replace("_", " ").title() for row in role_rows],
            "roleValues": [row["value"] for row in role_rows],
            "capacityLabels": [item.title for item in capacity_rows],
            "capacityValues": [round(item.confirmed_count / item.capacity * 100, 1) if item.capacity else 0 for item in capacity_rows],
        })
    if user.is_zone_lead():
        assigned_zones = Zone.objects.filter(
            lead_assignments__lead=user, lead_assignments__is_active=True
        ).distinct()
        zone_capacity = {}
        zone_shifts = shifts.filter(zone_id__in=assigned_zones.values("pk"))
        for shift in zone_shifts.select_related("zone"):
            metrics = zone_capacity.setdefault(shift.zone.name, {"capacity": 0, "registered": 0})
            metrics["capacity"] += shift.capacity
            metrics["registered"] += shift.confirmed_count
        zone_labels = list(zone_capacity)
        zone_values = [
            zone_capacity[name]["registered"] for name in zone_labels
        ]
        chart_data.update({
            "zoneLabels": zone_labels,
            "zoneValues": zone_values,
            "capacityLabels": list(zone_capacity),
            "capacityValues": [
                round(item["registered"] / item["capacity"] * 100, 1) if item["capacity"] else 0
                for item in zone_capacity.values()
            ],
        })
    shift_availability = [
        {
            "id": shift.pk,
            "capacity": shift.capacity,
            "registered": shift.confirmed_count,
            "available": max(0, shift.capacity - shift.confirmed_count) if shift.status != Shift.Status.CANCELLED else 0,
            "status": shift.status,
        }
        for shift in shifts.select_related("event", "zone")
    ]
    visible_event_ids = shifts.values("event_id").distinct()
    if user.is_administrator():
        total_users = User.objects.count()
        total_volunteers = User.objects.filter(role=User.Role.VOLUNTEER).count()
    elif user.is_organizer() or has_coordinator_assignments(user):
        total_volunteers = User.objects.filter(
            role=User.Role.VOLUNTEER, signups__shift__in=shifts
        ).distinct().count()
        total_users = total_volunteers
    elif user.role == User.Role.VOLUNTEER:
        total_users = 1
        total_volunteers = 1
    else:
        total_volunteers = User.objects.filter(
            role=User.Role.VOLUNTEER, signups__shift__in=shifts
        ).distinct().count()
        total_users = total_volunteers
    announcements = Announcement.objects.all()
    if user.is_administrator():
        pass
    elif user.is_organizer() or has_coordinator_assignments(user):
        announcements = announcements.filter(event__in=managed_events_for(user))
    elif user.is_zone_lead():
        announcements = announcements.filter(
            Q(
                event__zone_lead_assignments__lead=user,
                event__zone_lead_assignments__is_active=True,
                zone__isnull=True,
            )
            | Q(
                zone__lead_assignments__lead=user,
                zone__lead_assignments__is_active=True,
                zone__lead_assignments__event_id=F("event_id"),
            )
        )
    elif user.role == User.Role.VOLUNTEER:
        announcements = announcements.filter(event__published=True)
    else:
        announcements = announcements.none()
    return JsonResponse({
        "total_users": total_users,
        "total_volunteers": total_volunteers,
        "total_events": Event.objects.filter(pk__in=visible_event_ids, archived=False).count(),
        "total_shifts": shifts.count(),
        "available_seats": available_seats,
        "fully_booked_shifts": fully_booked,
        "upcoming_shifts": list(shifts.filter(start_at__gte=now).values(
            "id", "title", "start_at", "capacity", "status"
        )[:10]),
        "recent_registrations": list(recent_signups.values(
            "id", "volunteer__username", "shift__title", "status", "registered_at"
        )[:10]),
        "recent_announcements": list(announcements.values("id", "title", "created_at")[:5]),
        "shift_availability": shift_availability,
        "chart_data": chart_data,
        "timestamp": now.isoformat(),
    })
