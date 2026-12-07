from django.core.exceptions import ValidationError
from django.db import transaction

from accounts.models import AuditLog, Notification, User, audit_log
from .models import Event, EventApproval, EventProposal, EventStaffAssignment


class EventGovernanceError(Exception):
    pass


def _require_administrator(user):
    if not getattr(user, "is_authenticated", False) or not user.is_active or not user.is_administrator():
        raise EventGovernanceError("Only an active administrator can perform this action.")


def _record(proposal, actor, stage, decision, comments="", event=None):
    return EventApproval.objects.create(
        proposal=proposal,
        event=event,
        approver=actor,
        stage=stage,
        decision=decision,
        comments=comments,
    )


def _notify(user, title, message, event=None):
    Notification.objects.create(
        user=user,
        title=title,
        message=message,
        notification_type="event_proposal",
        event=event,
    )


@transaction.atomic
def submit_event_proposal(requester, cleaned_data):
    if not getattr(requester, "is_authenticated", False) or not requester.is_active:
        raise EventGovernanceError("Sign in with an active account to submit an event proposal.")
    proposal_fields = (
        "title", "description", "department", "proposed_start_date",
        "proposed_end_date", "preferred_venue", "expected_participants",
        "volunteer_requirements", "resources", "supporting_document",
    )
    proposal = EventProposal(
        requester=requester,
        **{
            field: cleaned_data[field]
            for field in proposal_fields
            if field in cleaned_data
        },
    )
    proposal.full_clean()
    proposal.save()
    Notification.objects.bulk_create([
        Notification(
            user=administrator,
            title="New event proposal",
            message=f"{proposal.title} was submitted for administrator review.",
            notification_type="event_proposal",
        )
        for administrator in User.objects.filter(
            role=User.Role.ADMINISTRATOR, is_active=True
        ).exclude(pk=requester.pk)
    ])
    audit_log(
        requester, "event_proposal_submitted", "EventProposal",
        proposal.pk, new={"title": proposal.title},
    )
    return proposal


@transaction.atomic
def assign_event_coordinator(administrator, proposal_id, coordinator_id, comments=""):
    _require_administrator(administrator)
    proposal = EventProposal.objects.select_for_update().select_related("requester").get(pk=proposal_id)
    if proposal.requester_id == int(coordinator_id):
        raise EventGovernanceError("The requester cannot coordinate their own proposal.")
    coordinator = User.objects.filter(pk=coordinator_id, is_active=True).first()
    if coordinator is None:
        raise EventGovernanceError("Select an active coordinator account.")

    if proposal.status == EventProposal.Status.APPROVED:
        try:
            event = proposal.operational_event
        except Event.DoesNotExist as exc:
            raise EventGovernanceError("The approved proposal has no operational event.") from exc
        EventStaffAssignment.objects.filter(
            event=event,
            staff_role=EventStaffAssignment.Role.COORDINATOR,
            active=True,
        ).update(active=False)
        EventStaffAssignment.objects.update_or_create(
            event=event,
            user=coordinator,
            staff_role=EventStaffAssignment.Role.COORDINATOR,
            defaults={"assigned_by": administrator, "active": True},
        )
        proposal.coordinator = coordinator
        proposal.save(update_fields=["coordinator", "updated_at"])
    else:
        if proposal.status not in {
            EventProposal.Status.SUBMITTED,
            EventProposal.Status.COORDINATOR_ASSIGNED,
        }:
            raise EventGovernanceError("This proposal is not awaiting coordinator assignment.")
        proposal.coordinator = coordinator
        proposal.status = EventProposal.Status.COORDINATOR_ASSIGNED
        proposal.save(update_fields=["coordinator", "status", "updated_at"])
        event = None

    _record(
        proposal, administrator, EventApproval.Stage.ADMIN_REVIEW,
        EventApproval.Decision.ASSIGNED, comments, event=event,
    )
    _notify(
        coordinator, "Event coordinator assignment",
        f"You have been assigned to review “{proposal.title}”.", event=event,
    )
    if proposal.requester_id != coordinator.pk:
        _notify(
            proposal.requester, "Proposal coordinator assigned",
            f"An event coordinator has been assigned to “{proposal.title}”.", event=event,
        )
    audit_log(
        administrator, "event_coordinator_assigned", "EventProposal", proposal.pk,
        new={"coordinator_id": coordinator.pk, "event_id": event.pk if event else None},
    )
    return proposal


@transaction.atomic
def administrator_review_proposal(administrator, proposal_id, decision, comments):
    _require_administrator(administrator)
    proposal = EventProposal.objects.select_for_update().select_related("requester").get(pk=proposal_id)
    if proposal.requester_id == administrator.pk:
        raise EventGovernanceError("An administrator cannot approve or reject their own proposal.")
    if proposal.status not in {
        EventProposal.Status.SUBMITTED,
        EventProposal.Status.COORDINATOR_ASSIGNED,
    }:
        raise EventGovernanceError("This proposal is not awaiting administrator intake review.")
    if decision not in {"request_changes", "reject"}:
        raise EventGovernanceError("Choose a valid administrator review decision.")
    if not comments.strip():
        raise EventGovernanceError("A reason is required for this decision.")

    if decision == "reject":
        proposal.status = EventProposal.Status.REJECTED
        approval_decision = EventApproval.Decision.REJECTED
        title = "Event proposal rejected"
        message = f"Your proposal “{proposal.title}” was rejected. Reason: {comments.strip()}"
        action = "event_proposal_rejected"
    else:
        proposal.status = EventProposal.Status.REQUESTER_CHANGES
        approval_decision = EventApproval.Decision.CHANGES_REQUESTED
        title = "More information requested"
        message = f"Please update your proposal “{proposal.title}”. Request: {comments.strip()}"
        action = "event_proposal_changes_requested"
    proposal.save(update_fields=["status", "updated_at"])
    _record(
        proposal, administrator, EventApproval.Stage.ADMIN_REVIEW,
        approval_decision, comments.strip(),
    )
    _notify(proposal.requester, title, message)
    audit_log(administrator, action, "EventProposal", proposal.pk, new={"reason": comments.strip()})
    return proposal


@transaction.atomic
def coordinator_review_proposal(coordinator, proposal_id, decision, comments=""):
    proposal = EventProposal.objects.select_for_update().select_related(
        "requester", "coordinator"
    ).get(pk=proposal_id)
    if not getattr(coordinator, "is_authenticated", False) or not coordinator.is_active:
        raise EventGovernanceError("An active, assigned coordinator is required.")
    if proposal.coordinator_id != coordinator.pk:
        raise EventGovernanceError("You are not assigned to this proposal.")
    if proposal.requester_id == coordinator.pk:
        raise EventGovernanceError("The requester cannot review their own proposal.")
    if proposal.status != EventProposal.Status.COORDINATOR_ASSIGNED:
        raise EventGovernanceError("This proposal is not awaiting coordinator review.")
    if decision not in {"request_changes", "recommend"}:
        raise EventGovernanceError("Choose a valid coordinator recommendation.")
    if decision == "request_changes" and not comments.strip():
        raise EventGovernanceError("Explain what the requester needs to change.")

    if decision == "recommend":
        proposal.status = EventProposal.Status.RECOMMENDED
        approval_decision = EventApproval.Decision.RECOMMENDED
        title = "Proposal recommendation submitted"
        message = f"The coordinator recommended “{proposal.title}” for approval."
        action = "event_proposal_recommended"
        _notify_administrators = True
    else:
        proposal.status = EventProposal.Status.COORDINATOR_CHANGES
        approval_decision = EventApproval.Decision.CHANGES_REQUESTED
        title = "Proposal updates requested"
        message = f"Please update “{proposal.title}”. Request: {comments.strip()}"
        action = "event_proposal_changes_requested_by_coordinator"
        _notify_administrators = False

    proposal.save(update_fields=["status", "updated_at"])
    _record(
        proposal, coordinator, EventApproval.Stage.COORDINATOR_REVIEW,
        approval_decision, comments.strip(),
    )
    _notify(proposal.requester, title, message)
    if _notify_administrators:
        Notification.objects.bulk_create([
            Notification(
                user=administrator,
                title="Event proposal ready for final approval",
                message=f"{proposal.title} has a coordinator recommendation.",
                notification_type="event_proposal",
            )
            for administrator in User.objects.filter(
                role=User.Role.ADMINISTRATOR, is_active=True
            ).exclude(pk=proposal.requester_id)
        ])
    audit_log(
        coordinator, action, "EventProposal", proposal.pk,
        new={"decision": decision, "comments": comments.strip()},
    )
    return proposal


@transaction.atomic
def update_and_resubmit_proposal(requester, proposal_id, cleaned_data):
    proposal = EventProposal.objects.select_for_update().get(pk=proposal_id)
    if not getattr(requester, "is_authenticated", False) or not requester.is_active:
        raise EventGovernanceError("Sign in with an active account to update this proposal.")
    if proposal.requester_id != requester.pk:
        raise EventGovernanceError("You can only update your own proposals.")
    if proposal.status not in {
        EventProposal.Status.REQUESTER_CHANGES,
        EventProposal.Status.COORDINATOR_CHANGES,
    }:
        raise EventGovernanceError("This proposal is not awaiting requester changes.")

    for field in (
        "title", "description", "department", "proposed_start_date",
        "proposed_end_date", "preferred_venue", "expected_participants",
        "volunteer_requirements", "resources", "supporting_document",
    ):
        if field in cleaned_data:
            setattr(proposal, field, cleaned_data[field])
    proposal.status = (
        EventProposal.Status.COORDINATOR_ASSIGNED
        if proposal.coordinator_id else EventProposal.Status.SUBMITTED
    )
    proposal.full_clean()
    proposal.save()
    _notify_administrators = proposal.coordinator_id is None
    if proposal.coordinator_id:
        _notify(
            proposal.coordinator, "Updated event proposal",
            f"The requester updated “{proposal.title}”. It is ready for your review.",
        )
    elif _notify_administrators:
        Notification.objects.bulk_create([
            Notification(
                user=administrator,
                title="Event proposal resubmitted",
                message=f"{proposal.title} is ready for intake review.",
                notification_type="event_proposal",
            )
            for administrator in User.objects.filter(
                role=User.Role.ADMINISTRATOR, is_active=True
            ).exclude(pk=requester.pk)
        ])
    audit_log(requester, "event_proposal_resubmitted", "EventProposal", proposal.pk)
    return proposal


@transaction.atomic
def administrator_final_decision(administrator, proposal_id, decision, comments=""):
    _require_administrator(administrator)
    proposal = EventProposal.objects.select_for_update().select_related(
        "requester", "coordinator"
    ).get(pk=proposal_id)
    if proposal.requester_id == administrator.pk:
        raise EventGovernanceError("An administrator cannot approve or reject their own proposal.")
    if proposal.status != EventProposal.Status.RECOMMENDED:
        raise EventGovernanceError("A coordinator recommendation is required before final approval.")
    if decision not in {"approve", "request_changes", "reject"}:
        raise EventGovernanceError("Choose a valid final decision.")
    if decision in {"request_changes", "reject"} and not comments.strip():
        raise EventGovernanceError("A reason is required for this decision.")

    if decision == "approve":
        if proposal.coordinator_id is None:
            raise EventGovernanceError("Assign an event coordinator before final approval.")
        if not proposal.coordinator.is_active:
            raise EventGovernanceError("Assign an active event coordinator before final approval.")
        event = Event(
            title=proposal.title,
            description=proposal.description,
            category=proposal.department,
            location=proposal.preferred_venue,
            start_at=proposal.proposed_start_date,
            end_at=proposal.proposed_end_date,
            required_skills=proposal.volunteer_requirements,
            requester=proposal.requester,
            approved_by=administrator,
            proposal=proposal,
            lifecycle_status=Event.Status.CONFIGURED,
            published=False,
            is_private=True,
            created_by=administrator,
        )
        try:
            event.full_clean()
        except ValidationError as exc:
            raise EventGovernanceError(str(exc)) from exc
        event.save()
        EventStaffAssignment.objects.create(
            event=event,
            user=proposal.coordinator,
            staff_role=EventStaffAssignment.Role.COORDINATOR,
            assigned_by=administrator,
        )
        proposal.status = EventProposal.Status.APPROVED
        approval_decision = EventApproval.Decision.APPROVED
        title = "Event proposal approved"
        message = f"Your proposal “{proposal.title}” has been approved."
        action = "event_proposal_approved"
    elif decision == "reject":
        event = None
        proposal.status = EventProposal.Status.REJECTED
        approval_decision = EventApproval.Decision.REJECTED
        title = "Event proposal rejected"
        message = f"Your proposal “{proposal.title}” was rejected. Reason: {comments.strip()}"
        action = "event_proposal_rejected"
    else:
        event = None
        proposal.status = EventProposal.Status.REQUESTER_CHANGES
        approval_decision = EventApproval.Decision.CHANGES_REQUESTED
        title = "Proposal updates requested"
        message = f"Please update “{proposal.title}”. Request: {comments.strip()}"
        action = "event_proposal_final_changes_requested"
    proposal.save(update_fields=["status", "updated_at"])
    _record(
        proposal, administrator, EventApproval.Stage.FINAL_ADMIN,
        approval_decision, comments.strip(), event=event,
    )
    _notify(proposal.requester, title, message, event=event)
    if proposal.coordinator_id:
        _notify(
            proposal.coordinator, title,
            f"{proposal.title}: {message}", event=event,
        )
    audit_log(
        administrator, action, "EventProposal", proposal.pk,
        new={"decision": decision, "event_id": event.pk if event else None},
    )
    return event
