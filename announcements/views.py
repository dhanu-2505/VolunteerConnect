from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import F, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from accounts.models import AuditLog, audit_log
from events.models import Event, Zone, ZoneLeadAssignment
from events.permissions import can_manage_event, events_visible_to, has_coordinator_assignments, managed_events_for
from .models import Announcement


def _lead_events(user):
    return Event.objects.filter(
        zone_lead_assignments__lead=user,
        zone_lead_assignments__is_active=True,
    ).distinct()


def _lead_zones(user):
    return Zone.objects.filter(
        lead_assignments__lead=user,
        lead_assignments__is_active=True,
    ).distinct()


def _lead_can_access_announcement(user, announcement):
    assignments = ZoneLeadAssignment.objects.filter(
        lead=user, event_id=announcement.event_id, is_active=True
    )
    if announcement.event_id is None:
        return False
    if announcement.zone_id:
        return assignments.filter(zone_id=announcement.zone_id).exists()
    return assignments.exists()


def _lead_can_publish(user, event_id, zone_id):
    if not event_id:
        return False
    assignments = ZoneLeadAssignment.objects.filter(
        lead=user, event_id=event_id, is_active=True
    )
    return assignments.filter(zone_id=zone_id).exists() if zone_id else assignments.exists()


def _can_manage_announcement(user, announcement):
    if user.is_administrator():
        return True
    if user.is_zone_lead():
        return _lead_can_access_announcement(user, announcement)
    if announcement.event_id:
        return can_manage_event(user, announcement.event)
    return announcement.author_id == user.pk


@login_required
def announcement_list(request):
    if (
        request.user.role == "organizer" and not request.user.organizer_approved
        and not has_coordinator_assignments(request.user)
    ):
        return redirect("dashboard")
    announcements = Announcement.objects.select_related("event", "zone", "author")
    if request.user.is_administrator():
        pass
    elif request.user.is_organizer() or has_coordinator_assignments(request.user):
        announcements = announcements.filter(event__in=managed_events_for(request.user))
    elif request.user.is_zone_lead():
        announcements = announcements.filter(
            Q(
                event__zone_lead_assignments__lead=request.user,
                event__zone_lead_assignments__is_active=True,
                zone__isnull=True,
            )
            | Q(
                zone__lead_assignments__lead=request.user,
                zone__lead_assignments__is_active=True,
                zone__lead_assignments__event_id=F("event_id"),
            )
        )
    else:
        announcements = announcements.filter(event__in=events_visible_to(request.user))
    return render(request, "announcements/announcement_list.html", {
        "announcements": announcements.distinct()
    })


@login_required
def announcement_create(request):
    if not (
        request.user.is_administrator() or request.user.is_organizer()
        or request.user.is_zone_lead() or has_coordinator_assignments(request.user)
    ):
        audit_log(request.user, "permission_denied", "Announcement", result=AuditLog.Result.DENIED)
        return redirect("dashboard")
    if request.method == "POST":
        if request.user.is_administrator():
            allowed_events = Event.objects.all()
            allowed_zones = Zone.objects.all()
        elif request.user.is_zone_lead():
            allowed_events = _lead_events(request.user)
            allowed_zones = _lead_zones(request.user)
        else:
            allowed_events = managed_events_for(request.user)
            allowed_zones = Zone.objects.filter(events__in=allowed_events)
        event_id = request.POST.get("event") or None
        zone_id = request.POST.get("zone") or None
        if event_id and not allowed_events.filter(pk=event_id).exists():
            messages.error(request, "You cannot publish to that event.")
            return redirect("announcement_list")
        if zone_id and not allowed_zones.filter(pk=zone_id).exists():
            messages.error(request, "You cannot publish to that zone.")
            return redirect("announcement_list")
        if request.user.is_zone_lead() and not _lead_can_publish(request.user, event_id, zone_id):
            messages.error(request, "You can only publish to an event and zone assigned to you.")
            return redirect("announcement_list")
        announcement = Announcement.objects.create(
            title=request.POST["title"],
            body=request.POST["body"],
            event_id=event_id,
            zone_id=zone_id,
            author=request.user,
        )
        audit_log(request.user, "announcement_create", "Announcement", announcement.pk,
                  new={"title": announcement.title})
        messages.success(request, "Announcement published.")
        return redirect("announcement_list")
    if request.user.is_zone_lead():
        zones = _lead_zones(request.user)
        events = _lead_events(request.user)
    elif request.user.is_administrator():
        zones = Zone.objects.all()
        events = Event.objects.all()
    else:
        events = managed_events_for(request.user)
        zones = Zone.objects.filter(events__in=events).distinct()
    return render(request, "announcements/announcement_form.html", {
        "events": events, "zones": zones,
    })


@login_required
def announcement_edit(request, pk):
    announcement = get_object_or_404(Announcement, pk=pk)
    if not (
        request.user.is_administrator() or request.user.is_organizer()
        or request.user.is_zone_lead() or has_coordinator_assignments(request.user)
    ):
        audit_log(request.user, "permission_denied", "Announcement", pk,
                  result=AuditLog.Result.DENIED)
        return redirect("dashboard")
    if not _can_manage_announcement(request.user, announcement):
        return redirect("dashboard")
    if request.method == "POST":
        allowed_events = Event.objects.all() if request.user.is_administrator() else (
            _lead_events(request.user) if request.user.is_zone_lead()
            else managed_events_for(request.user)
        )
        allowed_zones = Zone.objects.all() if request.user.is_administrator() else (
            _lead_zones(request.user) if request.user.is_zone_lead()
            else Zone.objects.filter(events__in=managed_events_for(request.user))
        )
        event_id = request.POST.get("event") or None
        zone_id = request.POST.get("zone") or None
        if event_id and not allowed_events.filter(pk=event_id).exists():
            return redirect("dashboard")
        if zone_id and not allowed_zones.filter(pk=zone_id).exists():
            return redirect("dashboard")
        if request.user.is_zone_lead() and not _lead_can_publish(request.user, event_id, zone_id):
            return redirect("dashboard")
        previous = {"title": announcement.title, "body": announcement.body}
        announcement.title = request.POST["title"]
        announcement.body = request.POST["body"]
        announcement.event_id = event_id
        announcement.zone_id = zone_id
        announcement.save(update_fields=["title", "body", "event", "zone", "updated_at"])
        audit_log(request.user, "announcement_update", "Announcement", announcement.pk,
                  previous, {"title": announcement.title, "body": announcement.body})
        messages.success(request, "Announcement updated.")
        return redirect("announcement_list")
    if request.user.is_zone_lead():
        zones = _lead_zones(request.user)
        events = _lead_events(request.user)
    elif request.user.is_administrator():
        zones = Zone.objects.all()
        events = Event.objects.all()
    else:
        events = managed_events_for(request.user)
        zones = Zone.objects.filter(events__in=events).distinct()
    return render(request, "announcements/announcement_form.html", {
        "events": events, "zones": zones, "announcement": announcement,
    })


@login_required
@require_POST
def announcement_delete(request, pk):
    announcement = get_object_or_404(Announcement, pk=pk)
    if not (
        request.user.is_administrator() or request.user.is_organizer()
        or request.user.is_zone_lead() or has_coordinator_assignments(request.user)
    ):
        audit_log(request.user, "permission_denied", "Announcement", pk,
                  result=AuditLog.Result.DENIED)
        return redirect("dashboard")
    if not _can_manage_announcement(request.user, announcement):
        return redirect("dashboard")
    announcement.delete()
    audit_log(request.user, "announcement_delete", "Announcement", pk)
    messages.success(request, "Announcement deleted.")
    return redirect("announcement_list")
