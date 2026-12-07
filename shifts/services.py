from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from accounts.models import AuditLog, Notification, audit_log
from accounts.models import (
    AllocationRecommendation, AllocationRun, EventApplication, VolunteerAvailability,
    ScheduleAssignment, VolunteerProfile, User,
)
from events.permissions import can_manage_event
from .models import Shift, Signup


class RegistrationError(Exception):
    pass


@transaction.atomic
def register_for_shift(user, shift_id):
    shift = Shift.objects.select_for_update().select_related("event").get(pk=shift_id)
    if shift.status == Shift.Status.CANCELLED:
        audit_log(user, "signup_rejected", "Shift", shift.pk, result=AuditLog.Result.FAILURE, reason="Shift cancelled")
        raise RegistrationError("This shift is cancelled.")

    existing = Signup.objects.filter(volunteer=user, shift=shift).first()
    if existing:
        if existing.status == Signup.Status.CONFIRMED:
            audit_log(user, "signup_rejected", "Shift", shift.pk, result=AuditLog.Result.FAILURE, reason="Duplicate signup")
            raise RegistrationError("You are already registered for this shift.")
    overlapping = Signup.objects.select_for_update().filter(
        volunteer=user,
        status=Signup.Status.CONFIRMED,
    ).exclude(shift=shift).filter(
        Q(shift__start_at__lt=shift.end_at) & Q(shift__end_at__gt=shift.start_at)
    ).exists()
    if overlapping:
        audit_log(user, "signup_rejected", "Shift", shift.pk, result=AuditLog.Result.FAILURE, reason="Overlapping shift")
        raise RegistrationError("This shift overlaps another confirmed registration.")

    confirmed_count = shift.signups.filter(status=Signup.Status.CONFIRMED).count()
    if confirmed_count >= shift.capacity:
        audit_log(user, "signup_rejected", "Shift", shift.pk, result=AuditLog.Result.FAILURE, reason="Shift full")
        raise RegistrationError("This shift is full.")

    if existing:
        existing.status = Signup.Status.CONFIRMED
        existing.cancelled_at = None
        existing.save(update_fields=["status", "cancelled_at"])
        signup = existing
    else:
        signup = Signup.objects.create(volunteer=user, shift=shift)

    confirmed_count = shift.signups.filter(status=Signup.Status.CONFIRMED).count()
    if confirmed_count >= shift.capacity:
        shift.status = Shift.Status.FULL
        shift.save(update_fields=["status", "updated_at"])
    audit_log(user, "signup", "Shift", shift.pk, new={"signup_id": signup.pk})
    Notification.objects.get_or_create(
        user=user,
        title="Shift registration confirmed",
        shift=shift,
        notification_type="signup",
        defaults={
            "message": f"You are registered for {shift.title}.",
            "event": shift.event,
        },
    )
    return signup


@transaction.atomic
def cancel_signup(user, signup_id):
    signup = Signup.objects.select_for_update().select_related("shift").get(pk=signup_id, volunteer=user)
    if signup.status == Signup.Status.CANCELLED:
        raise RegistrationError("This registration is already cancelled.")
    previous = {"status": signup.status}
    signup.status = Signup.Status.CANCELLED
    signup.cancelled_at = timezone.now()
    signup.save(update_fields=["status", "cancelled_at"])
    shift = Shift.objects.select_for_update().get(pk=signup.shift_id)
    if shift.status != Shift.Status.CANCELLED:
        shift.status = Shift.Status.FULL if shift.registration_count >= shift.capacity else Shift.Status.OPEN
        shift.save(update_fields=["status", "updated_at"])
    audit_log(user, "signup_cancellation", "Signup", signup.pk, previous,
              {"status": Signup.Status.CANCELLED})
    Notification.objects.create(
        user=user,
        title="Shift registration cancelled",
        shift=shift,
        notification_type="cancellation",
        message=f"Your registration for {shift.title} was cancelled.",
        event=shift.event,
    )
    return signup


@transaction.atomic
def generate_allocation(event, organizer):
    if not can_manage_event(organizer, event):
        raise RegistrationError("Only the event organizer, assigned coordinator, or an administrator can generate allocations.")
    run = AllocationRun.objects.create(
        event=event,
        created_by=organizer,
        version=(event.allocation_runs.order_by("-version").values_list("version", flat=True).first() or 0) + 1,
    )
    shifts = list(event.shifts.exclude(status=Shift.Status.CANCELLED).select_related("zone").order_by("start_at"))
    applications = EventApplication.objects.filter(
        event=event,
        status__in=[
            EventApplication.Status.SUBMITTED,
            EventApplication.Status.UNDER_REVIEW,
            EventApplication.Status.CONFIRMED,
        ],
        volunteer__is_active=True,
    ).select_related("volunteer", "volunteer__volunteer_profile").prefetch_related("preferred_zones")
    candidates = {}
    for application in applications:
        candidates[application.volunteer.pk] = application

    volunteer_users = [app.volunteer for app in applications]
    replaceable_signup_ids = set(
        Signup.objects.filter(
            shift__event=event,
            status=Signup.Status.CONFIRMED,
            shift__schedule_assignments__run__status="superseded",
            shift__schedule_assignments__status=ScheduleAssignment.Status.APPROVED,
        ).values_list("pk", flat=True)
    )
    existing_assignments = list(
        Signup.objects.filter(volunteer__in=volunteer_users, status=Signup.Status.CONFIRMED)
        .exclude(pk__in=replaceable_signup_ids)
        .select_related("shift")
    )
    scheduled = {
        volunteer.pk: [(signup.shift.start_at, signup.shift.end_at) for signup in existing_assignments
                       if signup.volunteer_id == volunteer.pk]
        for volunteer in volunteer_users
    }
    workload = {
        volunteer.pk: sum(1 for signup in existing_assignments if signup.volunteer_id == volunteer.pk)
        for volunteer in volunteer_users
    }
    profile_cache = {
        volunteer.pk: getattr(volunteer, "volunteer_profile", None)
        for volunteer in volunteer_users
    }

    for shift in shifts:
        confirmed_count = shift.signups.filter(status=Signup.Status.CONFIRMED).count()
        confirmed_count -= shift.signups.filter(pk__in=replaceable_signup_ids).count()
        remaining = max(0, shift.capacity - confirmed_count)
        ranked = []
        for volunteer in volunteer_users:
            application = candidates[volunteer.pk]
            reasons = []
            score = 60
            rejection = ""
            if any(start < shift.end_at and end > shift.start_at for start, end in scheduled[volunteer.pk]):
                rejection = "Overlapping confirmed or proposed assignment"
            existing_signup = Signup.objects.filter(
                volunteer=volunteer, shift=shift, status=Signup.Status.CONFIRMED
            ).first()
            if existing_signup and existing_signup.pk not in replaceable_signup_ids:
                rejection = "Already confirmed for this shift"
            availability = VolunteerAvailability.objects.filter(
                volunteer=volunteer,
                date=timezone.localtime(shift.start_at).date(),
                start_time__lte=timezone.localtime(shift.start_at).time(),
                end_time__gte=timezone.localtime(shift.end_at).time(),
            ).exists()
            if not availability:
                rejection = rejection or "No availability for the full shift"
            profile = profile_cache[volunteer.pk]
            required = {item.strip().lower() for item in shift.required_skills.split(",") if item.strip()}
            skills = {item.strip().lower() for item in (profile.skills if profile else "").split(",") if item.strip()}
            missing = required - skills
            if missing:
                rejection = rejection or ("Missing required skills: " + ", ".join(sorted(missing)))
            elif required:
                score += 25
                reasons.append("Required skills match")
            if application.preferred_zones.filter(pk=shift.zone_id).exists():
                score += 15
                reasons.append("Preferred zone match")
            if profile and profile.preferred_categories and shift.event.category.lower() in profile.preferred_categories.lower():
                score += 10
                reasons.append("Preferred event category match")
            score -= workload[volunteer.pk] * 5
            if workload[volunteer.pk]:
                reasons.append("Workload balancing applied")
            score = max(0, min(100, score))
            ranked.append((volunteer, score, "; ".join(reasons) if reasons else "Eligible based on availability and workload", rejection))

        ranked.sort(key=lambda item: (bool(item[3]), -item[1], workload[item[0].pk], item[0].username))
        for volunteer, score, explanation, rejection in ranked:
            if not rejection and remaining <= 0:
                rejection = "No matching capacity"
            recommendation = AllocationRecommendation.objects.create(
                run=run,
                volunteer=volunteer,
                shift=shift,
                score=score,
                explanation=explanation,
                rejected_reason=rejection,
                accepted=False,
            )
            if remaining > 0 and not rejection:
                recommendation.accepted = True
                recommendation.save(update_fields=["accepted"])
                ScheduleAssignment.objects.create(
                    run=run,
                    shift=shift,
                    volunteer=volunteer,
                    recommendation=recommendation,
                )
                scheduled[volunteer.pk].append((shift.start_at, shift.end_at))
                workload[volunteer.pk] += 1
                remaining -= 1

    audit_log(organizer, "allocation_run", "AllocationRun", run.pk,
              new={"event_id": event.pk, "shift_count": len(shifts)})
    return run


def assignment_eligibility_error(volunteer, shift):
    if not volunteer.is_active or volunteer.role != User.Role.VOLUNTEER:
        return "Volunteer account is not eligible."
    profile = getattr(volunteer, "volunteer_profile", None)
    required = {item.strip().lower() for item in shift.required_skills.split(",") if item.strip()}
    skills = {item.strip().lower() for item in (profile.skills if profile else "").split(",") if item.strip()}
    missing = required - skills
    if missing:
        return "Missing required skills: " + ", ".join(sorted(missing))
    start = timezone.localtime(shift.start_at)
    end = timezone.localtime(shift.end_at)
    if not VolunteerAvailability.objects.filter(
        volunteer=volunteer,
        date=start.date(),
        start_time__lte=start.time(),
        end_time__gte=end.time(),
    ).exists():
        return "Availability no longer covers the full shift."
    return ""
