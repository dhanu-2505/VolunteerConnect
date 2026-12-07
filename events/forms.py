from django import forms
from django.db.models import Q
from django.utils import timezone
from accounts.models import User
from .models import Event, EventProposal, Zone
from .permissions import managed_events_for


class EventForm(forms.ModelForm):
    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("category", "registration_open_at", "registration_close_at",
                     "expected_volunteers", "required_skills"):
            self.fields[name].required = False
        if user and not user.is_administrator():
            self.fields["zones"].queryset = Zone.objects.filter(
                Q(events__in=managed_events_for(user)) | Q(events__isnull=True)
            ).distinct()
    class Meta:
        model = Event
        fields = ("title", "description", "category", "banner", "location", "start_at", "end_at",
                  "registration_open_at", "registration_close_at", "expected_volunteers",
                  "required_skills", "zones")
        widgets = {
            "start_at": forms.DateTimeInput(attrs={"type": "datetime-local"}),
            "end_at": forms.DateTimeInput(attrs={"type": "datetime-local"}),
            "registration_open_at": forms.DateTimeInput(attrs={"type": "datetime-local"}),
            "registration_close_at": forms.DateTimeInput(attrs={"type": "datetime-local"}),
        }


class EventProposalForm(forms.ModelForm):
    class Meta:
        model = EventProposal
        fields = (
            "title", "description", "department", "proposed_start_date",
            "proposed_end_date", "preferred_venue", "expected_participants",
            "volunteer_requirements", "resources", "supporting_document",
        )
        widgets = {
            "description": forms.Textarea(attrs={"rows": 4}),
            "proposed_start_date": forms.DateTimeInput(attrs={"type": "datetime-local"}),
            "proposed_end_date": forms.DateTimeInput(attrs={"type": "datetime-local"}),
            "volunteer_requirements": forms.Textarea(attrs={"rows": 3}),
            "resources": forms.Textarea(attrs={"rows": 3}),
        }
        help_texts = {
            "supporting_document": "Optional PDF, DOC, DOCX, PNG or JPEG file, up to 10 MB.",
        }

    def clean(self):
        cleaned_data = super().clean()
        start = cleaned_data.get("proposed_start_date")
        end = cleaned_data.get("proposed_end_date")
        if start and end and end <= start:
            self.add_error("proposed_end_date", "End date must be after start date.")
        if start and start <= timezone.now():
            self.add_error("proposed_start_date", "Proposed events must start in the future.")
        return cleaned_data

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = (
                f'{field.widget.attrs.get("class", "")} form-control'.strip()
            )


class CoordinatorAssignmentForm(forms.Form):
    coordinator = forms.ModelChoiceField(
        queryset=User.objects.none(),
        label="Event coordinator",
        empty_label="Select an active user",
    )
    comments = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "Assignment note"}),
    )

    def __init__(self, *args, proposal=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["coordinator"].widget.attrs["class"] = "form-select"
        self.fields["comments"].widget.attrs["class"] = "form-control"
        users = User.objects.filter(is_active=True)
        if proposal:
            users = users.exclude(pk=proposal.requester_id)
        self.fields["coordinator"].queryset = users.order_by("username")
