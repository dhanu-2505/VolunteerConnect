from datetime import timedelta, datetime
import secrets

from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from accounts.models import (
    AuditLog, Notification, VolunteerProfile, VolunteerAvailability,
    EventApplication, audit_log,
)
from announcements.models import Announcement
from attendance.models import Attendance
from events.models import Event, Zone, ZoneLeadAssignment
from shifts.models import Shift, Signup
from shifts.services import RegistrationError, register_for_shift


class Command(BaseCommand):
    help = "Populate clearly identified synthetic VolunteerConnect demonstration records."

    @transaction.atomic
    def handle(self, *args, **options):
        User = get_user_model()
        password = "Demo!Pass123"
        now = timezone.now()

        admin, _ = User.objects.get_or_create(username="demo_administrator", defaults={
            "email": "demo.administrator@example.test", "role": User.Role.ADMINISTRATOR,
            "first_name": "Alex", "last_name": "Administrator",
        })
        admin.role = User.Role.ADMINISTRATOR
        admin.email = "demo.administrator@example.test"
        admin.set_password(password)
        admin.save()

        organizers = []
        for index in range(1, 3):
            user, _ = User.objects.get_or_create(username=f"demo_organizer{index:02}", defaults={
                "email": f"demo.organizer{index}@example.test", "role": User.Role.ORGANIZER,
                "first_name": "Morgan" if index == 1 else "Taylor",
                "last_name": f"Organizer{index}",
            })
            user.role = User.Role.ORGANIZER
            user.email = f"demo.organizer{index}@example.test"
            user.set_password(password)
            user.save()
            organizers.append(user)

        zone_leads = []
        for index in range(1, 4):
            user, _ = User.objects.get_or_create(username=f"demo_zonelead{index:02}", defaults={
                "email": f"demo.zonelead{index}@example.test", "role": User.Role.ZONE_LEAD,
                "first_name": ["Jordan", "Sam", "Riley"][index - 1],
                "last_name": f"Lead{index}",
            })
            user.role = User.Role.ZONE_LEAD
            user.email = f"demo.zonelead{index}@example.test"
            user.set_password(password)
            user.save()
            zone_leads.append(user)

        volunteers = []
        for index in range(1, 16):
            user, _ = User.objects.get_or_create(username=f"demo_volunteer{index:02}", defaults={
                "email": f"demo.volunteer{index}@example.test", "role": User.Role.VOLUNTEER,
                "first_name": f"Volunteer", "last_name": f"{index:02}",
            })
            user.role = User.Role.VOLUNTEER
            user.email = f"demo.volunteer{index}@example.test"
            user.set_password(password)
            user.save()
            volunteers.append(user)
            profile, _ = VolunteerProfile.objects.get_or_create(
                user=user,
                defaults={
                    "full_name": f"Volunteer {index:02}",
                    "phone": f"+1-555-010{index:02}",
                    "skills": "registration,communication" if index % 2 else "technical support,first aid",
                    "interests": "community events,education",
                    "experience": "Synthetic demonstration profile",
                    "preferred_categories": "Technology,Health,Community",
                },
            )
            profile.skills = "registration,communication" if index % 2 else "technical support,first aid"
            profile.save(update_fields=["skills"])
            for offset in range(3):
                slot_date = (now + timedelta(days=4 + offset)).date()
                VolunteerAvailability.objects.update_or_create(
                    volunteer=user,
                    date=slot_date,
                    start_time=datetime.strptime("09:00", "%H:%M").time(),
                    end_time=datetime.strptime("18:00", "%H:%M").time(),
                    defaults={"notes": "[Demo] Available for scheduled shifts."},
                )

        zone_specs = [
            ("Registration Desk", "Guest check-in, badges and registration support."),
            ("Technical Support", "AV, coding infrastructure and technical operations."),
            ("Main Auditorium", "Stage, seating and audience coordination."),
            ("Food Distribution", "Meal preparation, packing and distribution."),
            ("Medical Assistance", "First aid and participant wellbeing."),
            ("Event Coordination", "General event scheduling and volunteer coordination."),
        ]
        zones = {}
        for name, description in zone_specs:
            zone, _ = Zone.objects.update_or_create(name=name, defaults={"description": description})
            zones[name] = zone

        for index, lead in enumerate(zone_leads):
            for zone in (list(zones.values())[index], list(zones.values())[(index + 2) % len(zones)]):
                zone.zone_leads.add(lead)

        event_specs = [
            ("[Demo] College Technical Symposium", "A student technology showcase with talks, demos and judging.", "National College Auditorium"),
            ("[Demo] Blood Donation Awareness Camp", "A coordinated awareness and donor-registration campaign.", "Central Community Clinic"),
            ("[Demo] Environmental Clean-Up Drive", "A neighborhood clean-up with waste sorting and recycling.", "Riverside Park"),
            ("[Demo] Community Food Distribution", "Meal packing and doorstep distribution for local families.", "Community Centre"),
            ("[Demo] Coding Workshop", "Hands-on coding mentoring for beginner and intermediate learners.", "Innovation Lab"),
            ("[Demo] Campus Cultural Festival", "A volunteer-supported festival of music, art and culture.", "Campus Open Grounds"),
            ("[Demo] Tree Plantation Campaign", "Native sapling planting and community green-space care.", "Green Valley Site"),
            ("[Demo] Health Awareness Programme", "Health screenings, education booths and guidance.", "City Health Pavilion"),
        ]
        events = []
        for index, (title, description, location) in enumerate(event_specs):
            event_date = now + timedelta(days=7 + index * 3)
            if index in (5, 6):
                event_date = now - timedelta(days=25 - index)
            event, _ = Event.objects.update_or_create(
                title=title,
                defaults={
                    "description": description,
                    "category": ["Technology", "Health", "Environment", "Community",
                                 "Education", "Culture", "Environment", "Health"][index],
                    "location": location,
                    "start_at": event_date,
                    "end_at": event_date + timedelta(hours=6),
                    "published": True,
                    "lifecycle_status": Event.Status.PUBLISHED,
                    "archived": False,
                    "created_by": organizers[index % len(organizers)],
                },
            )
            event_zones = list(zones.values())[index % 3:index % 3 + 3]
            event.zones.set(event_zones)
            for zone in event_zones:
                for lead in zone.zone_leads.all():
                    ZoneLeadAssignment.objects.update_or_create(
                        event=event,
                        zone=zone,
                        lead=lead,
                        defaults={"assigned_by": admin, "is_active": True},
                    )
            events.append(event)

        zone_names = list(zones)
        shift_templates = [
            ("Check-in Team", 8), ("Registration Desk", 10), ("Technical Crew", 6),
            ("Guest Welcome", 12), ("Donation Desk", 8), ("Medical Checkpoint", 6),
            ("Clean-Up Crew", 20), ("Sorting and Recycling", 10), ("Assembly Team", 12),
            ("Meal Packing", 16), ("Route Coordination", 8), ("Distribution Team", 14),
            ("Mentor Desk", 8), ("Workshop Lab", 12), ("Participant Support", 10),
            ("Stage Support", 10), ("Audience Management", 14), ("Planting Crew", 18),
            ("Sapling Care", 10), ("Health Guidance Desk", 8),
        ]
        shifts = []
        for index, (title, capacity) in enumerate(shift_templates):
            event = events[index % len(events)]
            zone = zones[zone_names[index % len(zone_names)]]
            if index < 5:
                start = now - timedelta(days=20 - index * 2)
            else:
                start = now + timedelta(days=3 + index)
            start = start.replace(hour=9 + (index % 4), minute=0, second=0, microsecond=0)
            shift, _ = Shift.objects.update_or_create(
                event=event,
                zone=zone,
                title=title,
                defaults={
                    "start_at": start,
                    "end_at": start + timedelta(hours=3),
                    "capacity": capacity,
                    "required_skills": "registration,communication" if index % 2 == 0 else "technical support",
                    "status": Shift.Status.OPEN,
                },
            )
            if not shift.attendance_token:
                shift.attendance_token = secrets.token_urlsafe(24)
                shift.save(update_fields=["attendance_token"])
            shifts.append(shift)

        for index, volunteer in enumerate(volunteers):
            event = events[index % len(events)]
            application, _ = EventApplication.objects.get_or_create(
                volunteer=volunteer,
                event=event,
                defaults={"status": EventApplication.Status.SUBMITTED,
                          "preferred_shift_times": "[Demo] Morning or afternoon availability."},
            )
            application.preferred_zones.set(list(zones.values())[index % len(zones):index % len(zones) + 1])

        signups_created = 0
        signups_confirmed = 0
        volunteer_intervals = {volunteer.pk: [] for volunteer in volunteers}
        for index in range(35):
            volunteer = volunteers[index % len(volunteers)]
            shift = shifts[(index * 3) % len(shifts)]
            intervals = volunteer_intervals[volunteer.pk]
            overlap = any(a < shift.end_at and b > shift.start_at for a, b in intervals)
            if overlap:
                continue
            try:
                signup = register_for_shift(volunteer, shift.pk)
                intervals.append((shift.start_at, shift.end_at))
                signups_created += 1
                signups_confirmed += 1
            except RegistrationError:
                continue

        attendance_created = 0
        statuses = ["present", "present", "present", "late", "absent", "excused"]
        for index, shift in enumerate(shifts[:5]):
            for signup in shift.signups.filter(status="confirmed"):
                status = statuses[(signup.pk + index) % len(statuses)]
                record, created = Attendance.objects.update_or_create(
                    signup=signup,
                    defaults={"status": status, "marked_by": organizers[index % len(organizers)], "notes": "[Demo] Synthetic attendance record."},
                )
                if created:
                    attendance_created += 1

        announcement_specs = [
            ("[Demo] New event published", "A new volunteer event is now open for registration."),
            ("[Demo] Registration confirmation", "Confirmed volunteers can view their assigned shift schedule."),
            ("[Demo] Shift schedule updated", "Please review your upcoming shift start and end times."),
            ("[Demo] Event reminder", "Arrive 15 minutes early and bring the required volunteer badge."),
            ("[Demo] Registration deadline", "Registration closes shortly before each shift begins."),
            ("[Demo] Attendance update", "Attendance records are available after completed shifts."),
            ("[Demo] Zone briefing", "Zone leads will publish a pre-event briefing in the announcements center."),
            ("[Demo] Safety information", "Follow site safety instructions and report incidents to the zone lead."),
            ("[Demo] Volunteer recognition", "Thank you for contributing to meaningful community impact."),
            ("[Demo] Schedule notice", "Minor schedule changes will appear in the live shift calendar."),
        ]
        announcements_created = 0
        for index, (title, body) in enumerate(announcement_specs):
            announcement, created = Announcement.objects.update_or_create(
                title=title,
                defaults={
                    "body": body,
                    "event": events[index % len(events)] if index < 7 else None,
                    "zone": zones[zone_names[index % len(zone_names)]] if index >= 5 else None,
                    "author": organizers[index % len(organizers)],
                },
            )
            if created:
                announcements_created += 1

        notification_count = 0
        for volunteer in volunteers:
            for signup in volunteer.signups.filter(status="confirmed").select_related("shift", "shift__event")[:2]:
                notification, created = Notification.objects.get_or_create(
                    user=volunteer,
                    title="[Demo] Shift registration confirmed",
                    shift=signup.shift,
                    defaults={
                        "message": f"You are registered for {signup.shift.title}.",
                        "notification_type": "signup",
                        "event": signup.shift.event,
                    },
                )
                if created:
                    notification_count += 1

        audit_seeded = 0
        for action, entity_type, entity_id, reason in [
            ("demo_event_publish", "Event", events[0].pk, "synthetic demonstration dataset"),
            ("demo_shift_create", "Shift", shifts[0].pk, "synthetic demonstration dataset"),
            ("demo_attendance_mark", "Attendance", Attendance.objects.first().pk if Attendance.objects.first() else None, "synthetic demonstration dataset"),
            ("demo_announcement_publish", "Announcement", Announcement.objects.first().pk if Announcement.objects.first() else None, "synthetic demonstration dataset"),
        ]:
            if entity_id and not AuditLog.objects.filter(action=action, entity_type=entity_type, entity_id=entity_id, reason=reason).exists():
                audit_log(admin, action, entity_type, entity_id, new={"demo": True}, reason=reason)
                audit_seeded += 1

        self.stdout.write(self.style.SUCCESS(
            f"Demo users: 1 admin, 2 organizers, 3 zone leads, 15 volunteers | "
            f"Events: {Event.objects.filter(title__startswith='[Demo]').count()} | "
            f"Zones: {Zone.objects.count()} | "
            f"Shifts: {Shift.objects.count()} | "
            f"Signups: {Signup.objects.filter(status='confirmed').count()} | "
            f"Attendance: {Attendance.objects.count()} | "
            f"Announcements: {Announcement.objects.count()} | "
            f"Notifications: {Notification.objects.count()} | "
            f"Audit seed records added: {audit_seeded}"
        ))
