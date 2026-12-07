from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    class Role(models.TextChoices):
        VOLUNTEER = "volunteer", "Volunteer"
        ORGANIZER = "organizer", "Organizer"
        ZONE_LEAD = "zone_lead", "Zone Lead"
        ADMINISTRATOR = "administrator", "Administrator"

    role = models.CharField(max_length=20, choices=Role.choices, default=Role.VOLUNTEER)
    phone = models.CharField(max_length=20, blank=True)
    organizer_approved = models.BooleanField(default=True)

    def is_administrator(self):
        return self.role == self.Role.ADMINISTRATOR or self.is_superuser

    def is_organizer(self):
        return (
            self.role == self.Role.ORGANIZER and self.organizer_approved
        ) or self.is_administrator()

    def is_zone_lead(self):
        return self.role == self.Role.ZONE_LEAD

    def has_event_coordinator_assignment(self):
        return self.event_staff_assignments.filter(
            staff_role="coordinator",
            active=True,
            event__archived=False,
        ).exists()


class AuditLog(models.Model):
    class Result(models.TextChoices):
        SUCCESS = "success", "Success"
        FAILURE = "failure", "Failure"
        DENIED = "denied", "Permission denied"

    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="audit_logs")
    action = models.CharField(max_length=100)
    entity_type = models.CharField(max_length=100)
    entity_id = models.PositiveBigIntegerField(null=True, blank=True)
    previous_state = models.JSONField(null=True, blank=True)
    new_state = models.JSONField(null=True, blank=True)
    result = models.CharField(max_length=20, choices=Result.choices, default=Result.SUCCESS)
    reason = models.TextField(blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-timestamp"]
        indexes = [models.Index(fields=["entity_type", "entity_id"]), models.Index(fields=["timestamp"])]


def audit_log(user, action, entity_type, entity_id=None, previous=None, new=None,
               result=AuditLog.Result.SUCCESS, reason=""):
    return AuditLog.objects.create(
        user=user if getattr(user, "is_authenticated", False) else None,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        previous_state=previous,
        new_state=new,
        result=result,
        reason=reason,
    )


class Notification(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="notifications")
    title = models.CharField(max_length=200)
    message = models.TextField()
    notification_type = models.CharField(max_length=30, default="announcement")
    event = models.ForeignKey("events.Event", null=True, blank=True, on_delete=models.CASCADE)
    shift = models.ForeignKey("shifts.Shift", null=True, blank=True, on_delete=models.CASCADE)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class VolunteerProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="volunteer_profile")
    full_name = models.CharField(max_length=200, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    skills = models.TextField(blank=True)
    interests = models.TextField(blank=True)
    experience = models.TextField(blank=True)
    preferred_categories = models.CharField(max_length=255, blank=True)
    preferred_zones = models.ManyToManyField("events.Zone", blank=True)
    emergency_contact = models.CharField(max_length=200, blank=True)
    profile_image = models.ImageField(upload_to="profiles/", blank=True, null=True)
    updated_at = models.DateTimeField(auto_now=True)


class VolunteerAvailability(models.Model):
    volunteer = models.ForeignKey(User, on_delete=models.CASCADE, related_name="availability")
    date = models.DateField()
    start_time = models.TimeField()
    end_time = models.TimeField()
    notes = models.CharField(max_length=255, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["volunteer", "date", "start_time", "end_time"], name="unique_volunteer_availability")
        ]
        ordering = ["date", "start_time"]


class EventApplication(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SUBMITTED = "submitted", "Submitted"
        UNDER_REVIEW = "under_review", "Under Review"
        WAITLISTED = "waitlisted", "Waitlisted"
        ALLOCATED = "allocated", "Allocated"
        CONFIRMED = "confirmed", "Confirmed"
        DECLINED = "declined", "Declined"
        CANCELLED = "cancelled", "Cancelled"

    volunteer = models.ForeignKey(User, on_delete=models.CASCADE, related_name="event_applications")
    event = models.ForeignKey("events.Event", on_delete=models.CASCADE, related_name="applications")
    preferred_zones = models.ManyToManyField("events.Zone", blank=True)
    preferred_shift_times = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["volunteer", "event"], name="unique_volunteer_event_application")]


class AllocationRun(models.Model):
    event = models.ForeignKey("events.Event", on_delete=models.CASCADE, related_name="allocation_runs")
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="allocation_runs")
    status = models.CharField(max_length=20, default="draft")
    version = models.PositiveIntegerField(default=1)
    submitted_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="approved_allocation_runs")
    organizer_approved_at = models.DateTimeField(null=True, blank=True)
    organizer_approved_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="organizer_approved_allocation_runs")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["event", "version"], name="unique_event_schedule_version")
        ]
        ordering = ["-version"]


class AllocationRecommendation(models.Model):
    run = models.ForeignKey(AllocationRun, on_delete=models.CASCADE, related_name="recommendations")
    volunteer = models.ForeignKey(User, on_delete=models.CASCADE, related_name="allocation_recommendations")
    shift = models.ForeignKey("shifts.Shift", on_delete=models.CASCADE, related_name="allocation_recommendations")
    score = models.PositiveIntegerField(default=0)
    explanation = models.TextField(blank=True)
    rejected_reason = models.CharField(max_length=255, blank=True)
    accepted = models.BooleanField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["run", "volunteer", "shift"], name="unique_allocation_recommendation")]


class ScheduleAssignment(models.Model):
    class Status(models.TextChoices):
        PROPOSED = "proposed", "Proposed"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    run = models.ForeignKey(AllocationRun, on_delete=models.CASCADE, related_name="assignments")
    shift = models.ForeignKey("shifts.Shift", on_delete=models.CASCADE, related_name="schedule_assignments")
    volunteer = models.ForeignKey(User, on_delete=models.CASCADE, related_name="schedule_assignments")
    recommendation = models.OneToOneField(AllocationRecommendation, on_delete=models.CASCADE, related_name="assignment")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PROPOSED)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["run", "shift", "volunteer"], name="unique_schedule_assignment")
        ]


class ApprovalRecord(models.Model):
    class Decision(models.TextChoices):
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    class ApproverRole(models.TextChoices):
        ORGANIZER = "organizer", "Organizer"
        ADMINISTRATOR = "administrator", "Administrator"

    run = models.ForeignKey(AllocationRun, on_delete=models.CASCADE, related_name="approval_records")
    approver = models.ForeignKey(User, on_delete=models.PROTECT, related_name="schedule_approvals")
    approver_role = models.CharField(max_length=20, choices=ApproverRole.choices)
    decision = models.CharField(max_length=20, choices=Decision.choices)
    comments = models.TextField(blank=True)
    schedule_version = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [models.Index(fields=["run", "approver_role", "created_at"])]


class ShiftSwapRequest(models.Model):
    requester = models.ForeignKey(User, on_delete=models.CASCADE, related_name="sent_swap_requests")
    receiver = models.ForeignKey(User, on_delete=models.CASCADE, related_name="received_swap_requests")
    requested_signup = models.ForeignKey("shifts.Signup", on_delete=models.CASCADE, related_name="swap_requests")
    offered_signup = models.ForeignKey("shifts.Signup", on_delete=models.CASCADE, related_name="offered_swap_requests")
    status = models.CharField(max_length=20, default="pending")
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)


class ReplacementRequest(models.Model):
    signup = models.ForeignKey("shifts.Signup", on_delete=models.CASCADE, related_name="replacement_requests")
    replacement = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="replacement_requests")
    requested_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="submitted_replacement_requests")
    reason = models.TextField(blank=True)
    status = models.CharField(max_length=20, default="pending")
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)


class Certificate(models.Model):
    volunteer = models.ForeignKey(User, on_delete=models.CASCADE, related_name="certificates")
    event = models.ForeignKey("events.Event", on_delete=models.CASCADE, related_name="certificates")
    issued_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="issued_certificates")
    certificate_number = models.CharField(max_length=100, unique=True)
    issued_at = models.DateTimeField(auto_now_add=True)


class Incident(models.Model):
    event = models.ForeignKey("events.Event", on_delete=models.CASCADE, related_name="incidents")
    zone = models.ForeignKey("events.Zone", null=True, blank=True, on_delete=models.SET_NULL, related_name="incidents")
    reporter = models.ForeignKey(User, on_delete=models.PROTECT, related_name="reported_incidents")
    title = models.CharField(max_length=200)
    description = models.TextField()
    severity = models.CharField(max_length=20, default="medium")
    status = models.CharField(max_length=20, default="open")
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
