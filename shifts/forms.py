from django import forms
from django.db.models import Q
from .models import Shift
from events.models import Event, Zone
from events.permissions import managed_events_for


class ShiftForm(forms.ModelForm):
    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user and not user.is_administrator():
            self.fields["event"].queryset = managed_events_for(user)
            self.fields["zone"].queryset = Zone.objects.filter(
                Q(events__in=managed_events_for(user)) | Q(events__isnull=True)
            ).distinct()

    class Meta:
        model = Shift
        fields = ("event", "zone", "title", "start_at", "end_at", "capacity", "required_skills", "status")
        widgets = {
            "start_at": forms.DateTimeInput(attrs={"type": "datetime-local"}),
            "end_at": forms.DateTimeInput(attrs={"type": "datetime-local"}),
        }
