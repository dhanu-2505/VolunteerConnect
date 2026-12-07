from django.db.models import Q

from accounts.models import User
from .models import Event, EventStaffAssignment, ZoneLeadAssignment


def managed_events_for(user):
    if not getattr(user, "is_authenticated", False) or not user.is_active:
        return Event.objects.none()
    if user.is_administrator():
        return Event.objects.filter(archived=False)
    conditions = Q(pk__in=[])
    if user.is_organizer():
        conditions |= Q(created_by=user)
    conditions |= Q(
        staff_assignments__user=user,
        staff_assignments__staff_role=EventStaffAssignment.Role.COORDINATOR,
        staff_assignments__active=True,
    )
    return Event.objects.filter(conditions, archived=False).distinct()


def can_manage_event(user, event):
    if not getattr(user, "is_authenticated", False) or not user.is_active:
        return False
    if user.is_administrator():
        return True
    if user.is_organizer() and event.created_by_id == user.pk:
        return True
    return EventStaffAssignment.objects.filter(
        event=event,
        user=user,
        staff_role=EventStaffAssignment.Role.COORDINATOR,
        active=True,
    ).exists()


def events_visible_to(user):
    events = Event.objects.filter(archived=False)
    if not getattr(user, "is_authenticated", False) or not user.is_active:
        return events.none()
    if user.is_administrator():
        return events
    conditions = Q(pk__in=[])
    if user.is_organizer():
        conditions |= Q(created_by=user)
    conditions |= Q(
        staff_assignments__user=user,
        staff_assignments__staff_role=EventStaffAssignment.Role.COORDINATOR,
        staff_assignments__active=True,
    )
    conditions |= Q(
        zone_lead_assignments__lead=user,
        zone_lead_assignments__is_active=True,
    )
    conditions |= Q(requester=user)
    if user.role == User.Role.VOLUNTEER:
        conditions |= Q(
            published=True,
            lifecycle_status__in=[Event.Status.PUBLISHED, Event.Status.ACTIVE],
        )
    return events.filter(conditions).distinct()


def can_view_event(user, event):
    if not getattr(user, "is_authenticated", False) or not user.is_active or event.archived:
        return False
    if user.is_administrator() or can_manage_event(user, event):
        return True
    if event.requester_id == user.pk:
        return True
    if ZoneLeadAssignment.objects.filter(
        event=event, lead=user, is_active=True
    ).exists():
        return True
    if user.role == User.Role.VOLUNTEER:
        return (
            event.published
            and event.lifecycle_status in {Event.Status.PUBLISHED, Event.Status.ACTIVE}
        ) or event.applications.filter(volunteer=user).exists() or event.shifts.filter(
            signups__volunteer=user
        ).exists()
    return False


def has_coordinator_assignments(user):
    return getattr(user, "is_authenticated", False) and EventStaffAssignment.objects.filter(
        user=user,
        staff_role=EventStaffAssignment.Role.COORDINATOR,
        active=True,
        event__archived=False,
    ).exists()
