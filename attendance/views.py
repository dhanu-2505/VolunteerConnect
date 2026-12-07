from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import redirect, render, get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_POST
from accounts.models import AuditLog, audit_log
from shifts.models import Signup
from shifts.models import Shift
from events.models import ZoneLeadAssignment
from events.permissions import managed_events_for
from .models import Attendance


@login_required
def attendance(request):
    signups = request.user.signups.select_related("shift", "shift__event", "attendance").filter(status="confirmed")
    return render(request, "attendance/attendance.html", {"signups": signups})


@login_required
def attendance_manage(request):
    if not (
        request.user.is_administrator()
        or managed_events_for(request.user).exists()
        or request.user.is_zone_lead()
    ):
        audit_log(request.user, "permission_denied", "Attendance", result=AuditLog.Result.DENIED)
        return redirect("dashboard")
    signups = Signup.objects.select_related(
        "volunteer", "shift", "shift__event", "attendance"
    ).filter(status="confirmed")
    if request.user.is_administrator():
        pass
    elif managed_events_for(request.user).exists():
        signups = signups.filter(shift__event__in=managed_events_for(request.user))
    elif request.user.is_zone_lead():
        assigned_pairs = ZoneLeadAssignment.objects.filter(
            lead=request.user, is_active=True
        ).values_list("event_id", "zone_id")
        allowed_shifts = Q(pk__in=[])
        for event_id, zone_id in assigned_pairs:
            allowed_shifts |= Q(shift__event_id=event_id, shift__zone_id=zone_id)
        signups = signups.filter(allowed_shifts)
    else:
        return redirect("dashboard")
    if request.method == "POST":
        signup_id = request.POST["signup_id"]
        status = request.POST["status"]
        if status not in Attendance.Status.values:
            messages.error(request, "Select a valid attendance status.")
            return redirect("attendance_manage")
        signup = signups.get(pk=signup_id)
        attendance_record, created = Attendance.objects.update_or_create(
            signup=signup,
            defaults={"status": status, "marked_by": request.user},
        )
        audit_log(request.user, "attendance_update", "Attendance", attendance_record.pk,
                  new={"status": status})
        messages.success(request, "Attendance updated.")
    return render(request, "attendance/attendance_manage.html", {"signups": signups})


@login_required
@require_POST
def attendance_scan(request):
    token = request.POST.get("token", "").strip()
    action = request.POST.get("action", "in")
    shift = get_object_or_404(Shift, attendance_token=token)
    signup = shift.signups.filter(
        volunteer=request.user,
        status="confirmed",
    ).first()
    if not signup:
        messages.error(request, "Attendance unavailable: this shift is not confirmed for your account.")
        return redirect("attendance")
    if not (request.user.is_administrator() or request.user.is_organizer() or request.user.is_zone_lead()):
        if action == "out":
            pass
    record, _ = Attendance.objects.get_or_create(
        signup=signup,
        defaults={"marked_by": request.user, "status": Attendance.Status.PRESENT},
    )
    if action == "out":
        record.checked_out_at = timezone.now()
    else:
        record.checked_in_at = timezone.now()
        record.status = Attendance.Status.PRESENT
    record.marked_by = request.user
    record.save()
    audit_log(request.user, "attendance_qr_" + action, "Attendance", record.pk,
              new={"token_valid": True, "action": action})
    messages.success(request, "QR attendance " + ("check-out" if action == "out" else "check-in") + " recorded.")
    return redirect("attendance")
