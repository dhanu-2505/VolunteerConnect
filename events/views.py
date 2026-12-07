from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from pathlib import Path

from accounts.models import AuditLog, Notification, User, audit_log
from .forms import CoordinatorAssignmentForm, EventForm, EventProposalForm
from .models import Event, EventProposal, EventStaffAssignment, Zone, ZoneLeadAssignment
from .permissions import can_manage_event, events_visible_to, managed_events_for
from .services import (
    EventGovernanceError, administrator_final_decision,
    administrator_review_proposal, assign_event_coordinator,
    coordinator_review_proposal, submit_event_proposal,
    update_and_resubmit_proposal,
)
from shifts.models import Shift, Signup


def _event_queryset_for(user):
    return events_visible_to(user)


def _can_manage_event(user, event):
    return can_manage_event(user, event)


@login_required
def event_list(request):
    if request.user.role not in {
        User.Role.VOLUNTEER, User.Role.ORGANIZER, User.Role.ADMINISTRATOR, User.Role.ZONE_LEAD
    }:
        return redirect("dashboard")
    events = _event_queryset_for(request.user).filter(start_at__gte=timezone.now()).prefetch_related(
        "zones", "shifts__signups"
    )
    query = request.GET.get("q", "").strip()
    zone_id = request.GET.get("zone")
    if query:
        events = events.filter(Q(title__icontains=query) | Q(location__icontains=query))
    if zone_id:
        events = events.filter(zones__id=zone_id)
    events = list(events.distinct())
    for event in events:
        event_shifts = list(event.shifts.all())
        event.capacity_total = sum(shift.capacity for shift in event_shifts)
        event.confirmed_total = sum(
            1 for shift in event_shifts
            for signup in shift.signups.all()
            if signup.status == Signup.Status.CONFIRMED
        )
        event.available_total = sum(
            max(0, shift.capacity - sum(
                signup.status == Signup.Status.CONFIRMED for signup in shift.signups.all()
            ))
            for shift in event_shifts if shift.status != Shift.Status.CANCELLED
        )
        event.registration_percentage = round(
            event.confirmed_total / event.capacity_total * 100
        ) if event.capacity_total else 0
    zones = Zone.objects.filter(events__in=events).distinct()
    return render(request, "events/event_list.html", {
        "events": events, "zones": zones, "query": query,
    })


@login_required
def event_detail(request, pk):
    event = get_object_or_404(_event_queryset_for(request.user), pk=pk)
    return render(request, "events/event_detail.html", {"event": event})


@login_required
def event_manage(request):
    if not request.user.is_administrator() and not managed_events_for(request.user).exists():
        audit_log(request.user, "permission_denied", "Event", result=AuditLog.Result.DENIED)
        return redirect("dashboard")
    events = (
        Event.objects.filter(archived=False)
        if request.user.is_administrator()
        else managed_events_for(request.user)
    ).order_by("-start_at")
    events = list(events.prefetch_related("zones"))
    for event in events:
        event.configured_zones = []
        for zone in event.zones.all():
            zone.assigned_leads = list(
                ZoneLeadAssignment.objects.filter(
                    event=event, zone=zone, is_active=True
                ).select_related("lead")
            )
            event.configured_zones.append(zone)
    return render(request, "events/event_manage.html", {
        "events": events,
        "zone_leads": User.objects.filter(role=User.Role.ZONE_LEAD, is_active=True),
    })


@login_required
def event_create(request):
    messages.info(request, "Submit an event proposal for administrator review.")
    return redirect("proposal_create")


@login_required
def event_edit(request, pk):
    event = get_object_or_404(Event, pk=pk)
    if not _can_manage_event(request.user, event):
        return redirect("dashboard")
    previous = {"title": event.title, "published": event.published}
    if request.method == "POST":
        form = EventForm(request.POST, instance=event, user=request.user)
        if form.is_valid():
            event = form.save(commit=False)
            event.published = False
            event.lifecycle_status = Event.Status.CONFIGURED
            try:
                event.full_clean()
            except Exception as exc:
                form.add_error(None, str(exc))
                return render(request, "events/event_form.html", {"form": form, "title": "Edit event"})
            event.save()
            form.save_m2m()
            event.allocation_runs.filter(status="approved").update(status="superseded")
            audit_log(request.user, "event_update", "Event", event.pk, previous,
                       {"title": event.title, "published": event.published})
            messages.success(request, "Event updated.")
            return redirect("event_manage")
    else:
        form = EventForm(instance=event, user=request.user)
    return render(request, "events/event_form.html", {"form": form, "title": "Edit event"})


@login_required
@require_POST
def event_archive(request, pk):
    event = get_object_or_404(Event, pk=pk)
    if not _can_manage_event(request.user, event):
        return redirect("dashboard")
    event.archived = True
    event.published = False
    event.lifecycle_status = Event.Status.CANCELLED
    event.save(update_fields=["archived", "published", "lifecycle_status", "updated_at"])
    audit_log(request.user, "event_archive", "Event", event.pk)
    messages.success(request, "Event archived.")
    return redirect("event_manage")


@login_required
@require_POST
def event_lifecycle(request, pk):
    event = get_object_or_404(Event, pk=pk)
    if not _can_manage_event(request.user, event):
        return redirect("dashboard")
    target = request.POST.get("status")
    transitions = {
        Event.Status.PUBLISHED: {Event.Status.ACTIVE, Event.Status.CANCELLED},
        Event.Status.ACTIVE: {Event.Status.COMPLETED, Event.Status.CANCELLED},
    }
    if target not in transitions.get(event.lifecycle_status, set()):
        messages.error(request, "That event status transition is not permitted.")
        return redirect("event_manage")
    previous = event.lifecycle_status
    event.lifecycle_status = target
    if target == Event.Status.CANCELLED:
        event.published = False
    event.save(update_fields=["lifecycle_status", "published", "updated_at"])
    audit_log(request.user, "event_status_change", "Event", event.pk,
              previous={"status": previous}, new={"status": target})
    messages.success(request, "Event status updated.")
    return redirect("event_manage")


@login_required
@require_POST
def zone_create(request, event_id):
    event = get_object_or_404(Event, pk=event_id)
    if not _can_manage_event(request.user, event):
        return redirect("dashboard")
    name = request.POST.get("name", "").strip()
    if not name:
        messages.error(request, "Zone name is required.")
        return redirect("event_manage")
    zone = Zone.objects.filter(name=name).first()
    if zone and (
        not event.zones.filter(pk=zone.pk).exists()
        and zone.events.exclude(pk=event.pk).exists()
    ):
        messages.error(request, "That zone is already linked to another event; choose a unique zone name.")
        return redirect("event_manage")
    if zone is None:
        zone = Zone.objects.create(
            name=name,
            description=request.POST.get("description", "").strip(),
            volunteer_requirement=request.POST.get("volunteer_requirement") or 0,
        )
    zone.description = request.POST.get("description", zone.description).strip()
    zone.volunteer_requirement = request.POST.get("volunteer_requirement") or zone.volunteer_requirement
    zone.save(update_fields=["description", "volunteer_requirement"])
    event.zones.add(zone)
    leads = User.objects.filter(
        pk__in=request.POST.getlist("zone_leads"),
        role=User.Role.ZONE_LEAD,
        is_active=True,
    )
    for lead in leads:
        ZoneLeadAssignment.objects.update_or_create(
            event=event, zone=zone, lead=lead,
            defaults={"assigned_by": request.user, "is_active": True},
        )
    ZoneLeadAssignment.objects.filter(event=event, zone=zone).exclude(
        lead__in=leads
    ).update(is_active=False)
    audit_log(request.user, "zone_configure", "Zone", zone.pk,
              new={"event_id": event.pk, "zone_lead_ids": list(leads.values_list("pk", flat=True))})
    messages.success(request, "Event zone configured.")
    return redirect("event_manage")


@login_required
def proposal_create(request):
    if not request.user.is_active:
        return redirect("login")
    if request.method == "POST":
        form = EventProposalForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                submit_event_proposal(request.user, form.cleaned_data)
            except EventGovernanceError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Event proposal submitted for review.")
                return redirect("my_proposals")
    else:
        form = EventProposalForm()
    return render(request, "events/proposal_form.html", {
        "form": form, "title": "Submit event proposal", "proposal": None,
    })


@login_required
def my_proposals(request):
    proposals = EventProposal.objects.filter(requester=request.user).select_related(
        "coordinator", "requester"
    )
    return render(request, "events/proposal_list.html", {
        "proposals": proposals, "title": "My event proposals",
    })


@login_required
def administrator_proposal_queue(request):
    if not request.user.is_administrator():
        audit_log(
            request.user, "permission_denied", "EventProposal",
            result=AuditLog.Result.DENIED,
        )
        return redirect("dashboard")
    proposals = EventProposal.objects.select_related(
        "requester", "coordinator"
    ).prefetch_related("approvals__approver")
    queue_filter = request.GET.get("filter", "")
    title = "Event proposal governance"
    if queue_filter == "assignment":
        proposals = proposals.filter(status__in=[
            EventProposal.Status.SUBMITTED,
            EventProposal.Status.COORDINATOR_ASSIGNED,
        ]).order_by("coordinator_id", "-created_at")
        title = "Assign Event Coordinator"
    elif queue_filter == "approval":
        proposals = proposals.filter(status=EventProposal.Status.RECOMMENDED)
        title = "Event Approvals"
    return render(request, "events/proposal_admin_queue.html", {
        "proposals": proposals, "title": title, "queue_filter": queue_filter,
    })


@login_required
def coordinator_proposal_queue(request):
    proposals = EventProposal.objects.filter(
        coordinator=request.user
    ).exclude(
        status__in=[EventProposal.Status.REJECTED]
    ).select_related("requester", "coordinator")
    if not request.user.is_administrator() and not proposals.exists():
        messages.info(request, "No proposals are assigned to your account.")
    return render(request, "events/proposal_coordinator_queue.html", {
        "proposals": proposals, "title": "Assigned event proposals",
    })


@login_required
def proposal_detail(request, pk):
    proposal = get_object_or_404(
        EventProposal.objects.select_related("requester", "coordinator")
        .prefetch_related("approvals__approver", "approvals__event"),
        pk=pk,
    )
    is_administrator = request.user.is_administrator()
    is_requester = proposal.requester_id == request.user.pk
    is_coordinator = proposal.coordinator_id == request.user.pk
    if not (is_administrator or is_requester or is_coordinator):
        audit_log(
            request.user, "permission_denied", "EventProposal", proposal.pk,
            result=AuditLog.Result.DENIED,
        )
        return redirect("dashboard")
    return render(request, "events/proposal_detail.html", {
        "proposal": proposal,
        "assignment_form": CoordinatorAssignmentForm(proposal=proposal),
        "is_administrator": is_administrator,
        "is_requester": is_requester,
        "is_coordinator": is_coordinator,
        "can_assign_coordinator": is_administrator and proposal.status not in {
            EventProposal.Status.REJECTED,
        },
        "can_admin_review": is_administrator and proposal.status in {
            EventProposal.Status.SUBMITTED,
            EventProposal.Status.COORDINATOR_ASSIGNED,
        } and proposal.requester_id != request.user.pk,
        "can_final_approve": is_administrator and proposal.status == EventProposal.Status.RECOMMENDED
        and proposal.requester_id != request.user.pk,
        "can_coordinator_review": is_coordinator
        and proposal.status == EventProposal.Status.COORDINATOR_ASSIGNED
        and proposal.requester_id != request.user.pk,
        "can_edit_proposal": is_requester and proposal.status in {
            EventProposal.Status.REQUESTER_CHANGES,
            EventProposal.Status.COORDINATOR_CHANGES,
        },
    })


@login_required
@require_POST
def proposal_assign_coordinator(request, pk):
    if not request.user.is_administrator():
        audit_log(
            request.user, "permission_denied", "EventProposal", pk,
            result=AuditLog.Result.DENIED,
        )
        return redirect("dashboard")
    proposal = get_object_or_404(EventProposal, pk=pk)
    form = CoordinatorAssignmentForm(request.POST, proposal=proposal)
    if not form.is_valid():
        messages.error(request, "Choose an active coordinator other than the requester.")
        return redirect("proposal_detail", pk=pk)
    try:
        assign_event_coordinator(
            request.user, pk, form.cleaned_data["coordinator"].pk,
            form.cleaned_data["comments"],
        )
    except EventGovernanceError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Coordinator assignment saved.")
    return redirect("proposal_detail", pk=pk)


@login_required
@require_POST
def proposal_admin_decision(request, pk):
    proposal = get_object_or_404(EventProposal, pk=pk)
    decision = request.POST.get("decision", "")
    comments = request.POST.get("comments", "").strip()
    try:
        if proposal.status == EventProposal.Status.RECOMMENDED:
            administrator_final_decision(request.user, pk, decision, comments)
        else:
            administrator_review_proposal(request.user, pk, decision, comments)
    except EventGovernanceError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Administrator decision recorded.")
    return redirect("proposal_detail", pk=pk)


@login_required
@require_POST
def proposal_coordinator_decision(request, pk):
    try:
        coordinator_review_proposal(
            request.user, pk,
            request.POST.get("decision", ""),
            request.POST.get("comments", ""),
        )
    except EventGovernanceError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Coordinator recommendation recorded.")
    return redirect("proposal_detail", pk=pk)


@login_required
def proposal_edit(request, pk):
    proposal = get_object_or_404(EventProposal, pk=pk, requester=request.user)
    if proposal.status not in {
        EventProposal.Status.REQUESTER_CHANGES,
        EventProposal.Status.COORDINATOR_CHANGES,
    }:
        messages.error(request, "This proposal is not awaiting changes.")
        return redirect("proposal_detail", pk=pk)
    if request.method == "POST":
        form = EventProposalForm(request.POST, request.FILES, instance=proposal)
        if form.is_valid():
            try:
                proposal = update_and_resubmit_proposal(
                    request.user, pk, form.cleaned_data
                )
            except EventGovernanceError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Updated proposal resubmitted.")
                return redirect("proposal_detail", pk=proposal.pk)
    else:
        form = EventProposalForm(instance=proposal)
    return render(request, "events/proposal_form.html", {
        "form": form, "title": "Update event proposal", "proposal": proposal,
    })


@login_required
def proposal_document(request, pk):
    proposal = get_object_or_404(EventProposal, pk=pk)
    if not (
        request.user.is_administrator()
        or proposal.requester_id == request.user.pk
        or proposal.coordinator_id == request.user.pk
    ):
        audit_log(
            request.user, "permission_denied", "EventProposal", proposal.pk,
            result=AuditLog.Result.DENIED,
        )
        return redirect("dashboard")
    if not proposal.supporting_document:
        messages.error(request, "No supporting document was attached.")
        return redirect("proposal_detail", pk=pk)
    document = proposal.supporting_document.open("rb")
    return FileResponse(
        document,
        as_attachment=True,
        filename=Path(proposal.supporting_document.name).name,
    )
