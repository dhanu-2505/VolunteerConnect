from django import forms
from django.contrib.auth.forms import UserCreationForm
from .models import User, VolunteerProfile, VolunteerAvailability, EventApplication


class RegistrationForm(UserCreationForm):
    email = forms.EmailField(required=True)

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "email", "first_name", "last_name", "phone", "password1", "password2")


class VolunteerProfileForm(forms.ModelForm):
    class Meta:
        model = VolunteerProfile
        fields = ("full_name", "phone", "skills", "interests", "experience",
                  "preferred_categories", "preferred_zones", "emergency_contact", "profile_image")
        widgets = {
            "skills": forms.Textarea(attrs={"rows": 3}),
            "interests": forms.Textarea(attrs={"rows": 3}),
            "experience": forms.Textarea(attrs={"rows": 3}),
        }


class VolunteerAvailabilityForm(forms.ModelForm):
    class Meta:
        model = VolunteerAvailability
        fields = ("date", "start_time", "end_time", "notes")
        widgets = {
            "date": forms.DateInput(attrs={"type": "date"}),
            "start_time": forms.TimeInput(attrs={"type": "time"}),
            "end_time": forms.TimeInput(attrs={"type": "time"}),
        }


class EventApplicationForm(forms.ModelForm):
    def __init__(self, *args, event=None, **kwargs):
        super().__init__(*args, **kwargs)
        if event is not None:
            self.fields["preferred_zones"].queryset = event.zones.all()

    class Meta:
        model = EventApplication
        fields = ("preferred_zones", "preferred_shift_times")
