from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.db import models
from django.utils import timezone


def validate_proposal_document_size(upload):
    if upload.size > 10 * 1024 * 1024:
        raise ValidationError("Supporting documents must be 10 MB or smaller.")


class Zone(models.Model):
    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    zone_leads = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="assigned_zones")
    volunteer_requirement = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=20, default="active")

    def __str__(self):
        return self.name


class EventProposal(models.Model):
    class Status(models.TextChoices):
        SUBMITTED = "submitted", "Submitted"
        COORDINATOR_ASSIGNED = "coordinator_assigned", "Coordinator Assigned"
        REQUESTER_CHANGES = "requester_changes", "Changes Requested"
        COORDINATOR_CHANGES = "coordinator_changes", "Coordinator Changes Requested"
        RECOMMENDED = "recommended", "Recommended for Approval"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="event_proposals"
    )
    coordinator = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="coordinated_event_proposals",
    )
    title = models.CharField(max_length=200)
    description = models.TextField()
    department = models.CharField(max_length=150)
    proposed_start_date = models.DateTimeField()
    proposed_end_date = models.DateTimeField()
    preferred_venue = models.CharField(max_length=255)
    expected_participants = models.PositiveIntegerField(default=0)
    volunteer_requirements = models.TextField(blank=True)
    resources = models.TextField(blank=True)
    supporting_document = models.FileField(
        upload_to="event_proposals/%Y/%m/",
        blank=True,
        validators=[
            FileExtensionValidator(["pdf", "doc", "docx", "png", "jpg", "jpeg"]),
            validate_proposal_document_size,
        ],
    )
    status = models.CharField(max_length=30, choices=Status.choices, default=Status.SUBMITTED)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["requester", "status"]),
            models.Index(fields=["coordinator", "status"]),
        ]

    def clean(self):
        if self.proposed_start_date and self.proposed_end_date:
            if self.proposed_end_date <= self.proposed_start_date:
                raise ValidationError({"proposed_end_date": "End date must be after start date."})
            if self.proposed_start_date < timezone.now():
                raise ValidationError({"proposed_start_date": "Proposed events must start in the future."})

    def __str__(self):
        return self.title


class Event(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        CONFIGURED = "configured", "Configured"
        AWAITING_APPROVAL = "awaiting_approval", "Awaiting Approval"
        PUBLISHED = "published", "Published"
        ACTIVE = "active", "Active"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=100, blank=True)
    banner = models.ImageField(upload_to="event_banners/", blank=True, null=True)
    location = models.CharField(max_length=255)
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()
    registration_open_at = models.DateTimeField(null=True, blank=True)
    registration_close_at = models.DateTimeField(null=True, blank=True)
    expected_volunteers = models.PositiveIntegerField(default=0)
    required_skills = models.TextField(blank=True)
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="requested_events",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.PROTECT, related_name="approved_events",
    )
    proposal = models.OneToOneField(
        EventProposal, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="operational_event",
    )
    is_private = models.BooleanField(default=True)
    lifecycle_status = models.CharField(max_length=30, choices=Status.choices, default=Status.DRAFT)
    zones = models.ManyToManyField(Zone, blank=True, related_name="events")
    published = models.BooleanField(default=False)
    archived = models.BooleanField(default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_events")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["start_at"]
        indexes = [models.Index(fields=["start_at", "published"]), models.Index(fields=["archived"])]

    def clean(self):
        if self.end_at and self.start_at and self.end_at <= self.start_at:
            raise ValidationError({"end_at": "Event end time must be after start time."})
        if self.start_at and self.start_at < timezone.now() and not self.pk:
            raise ValidationError({"start_at": "New events cannot start in the past."})

    def __str__(self):
        return self.title


class EventStaffAssignment(models.Model):
    class Role(models.TextChoices):
        COORDINATOR = "coordinator", "Event Coordinator"

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="staff_assignments")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="event_staff_assignments"
    )
    staff_role = models.CharField(max_length=30, choices=Role.choices, default=Role.COORDINATOR)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="event_staff_assignments_made"
    )
    assigned_at = models.DateTimeField(auto_now_add=True)
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["event", "user", "staff_role"], name="unique_event_staff_role"
            )
        ]
        indexes = [models.Index(fields=["user", "staff_role", "active"])]


class EventApproval(models.Model):
    class Stage(models.TextChoices):
        ADMIN_REVIEW = "admin_review", "Administrator Review"
        COORDINATOR_REVIEW = "coordinator_review", "Coordinator Review"
        FINAL_ADMIN = "final_admin", "Final Administrator Review"

    class Decision(models.TextChoices):
        ASSIGNED = "assigned", "Coordinator Assigned"
        CHANGES_REQUESTED = "changes_requested", "Changes Requested"
        REJECTED = "rejected", "Rejected"
        RECOMMENDED = "recommended", "Recommended"
        APPROVED = "approved", "Approved"

    proposal = models.ForeignKey(EventProposal, on_delete=models.CASCADE, related_name="approvals")
    event = models.ForeignKey(
        Event, null=True, blank=True, on_delete=models.SET_NULL, related_name="governance_approvals"
    )
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="event_approvals"
    )
    stage = models.CharField(max_length=30, choices=Stage.choices)
    decision = models.CharField(max_length=30, choices=Decision.choices)
    comments = models.TextField(blank=True)
    decided_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["decided_at"]
        indexes = [models.Index(fields=["proposal", "stage", "decided_at"])]


class ZoneLeadAssignment(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="zone_lead_assignments")
    zone = models.ForeignKey(Zone, on_delete=models.CASCADE, related_name="lead_assignments")
    lead = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="zone_lead_assignments")
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="created_zone_lead_assignments",
    )
    assigned_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["event", "zone", "lead"], name="unique_event_zone_lead")
        ]
        indexes = [models.Index(fields=["lead", "is_active", "event"])]

    def clean(self):
        if self.event_id and self.zone_id and not self.event.zones.filter(pk=self.zone_id).exists():
            from django.core.exceptions import ValidationError
            raise ValidationError("Zone lead assignments must use a zone linked to the event.")
