from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from datetime import timedelta
from events.models import Event, Zone


class Shift(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        FULL = "full", "Full"
        CANCELLED = "cancelled", "Cancelled"

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="shifts")
    zone = models.ForeignKey(Zone, on_delete=models.PROTECT, related_name="shifts")
    title = models.CharField(max_length=200)
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()
    capacity = models.PositiveIntegerField()
    required_skills = models.TextField(blank=True)
    schedule_version = models.PositiveIntegerField(default=1)
    attendance_token = models.CharField(max_length=64, unique=True, blank=True, null=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["start_at"]
        constraints = [
            models.CheckConstraint(check=Q(capacity__gt=0), name="shift_capacity_positive"),
        ]

    def clean(self):
        if self.end_at <= self.start_at:
            raise ValidationError({"end_at": "Shift end time must be after start time."})
        if self.start_at + timedelta(minutes=1) < self.event.start_at or self.end_at > self.event.end_at:
            raise ValidationError("Shift times must be within the event.")

    @property
    def registration_count(self):
        return self.signups.filter(status=Signup.Status.CONFIRMED).count()

    @property
    def available_seats(self):
        if self.status == self.Status.CANCELLED:
            return 0
        return max(0, self.capacity - self.registration_count)

    def __str__(self):
        return f"{self.title} - {self.event.title}"


class Signup(models.Model):
    class Status(models.TextChoices):
        CONFIRMED = "confirmed", "Confirmed"
        CANCELLED = "cancelled", "Cancelled"

    volunteer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="signups")
    shift = models.ForeignKey(Shift, on_delete=models.CASCADE, related_name="signups")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.CONFIRMED)
    registered_at = models.DateTimeField(auto_now_add=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["volunteer", "shift"], name="unique_volunteer_shift"),
        ]
        indexes = [models.Index(fields=["status", "shift"])]


class Task(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="tasks")
    zone = models.ForeignKey(Zone, null=True, blank=True, on_delete=models.SET_NULL, related_name="tasks")
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="assigned_tasks")
    due_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, default="open")


class Resource(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="resources")
    name = models.CharField(max_length=200)
    quantity = models.PositiveIntegerField(default=0)
    condition = models.CharField(max_length=100, blank=True)
    cost = models.DecimalField(max_digits=12, decimal_places=2, default=0)
