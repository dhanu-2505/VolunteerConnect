from django.test import TestCase
from django.test import TransactionTestCase
from concurrent.futures import ThreadPoolExecutor
from django.db import close_old_connections
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from datetime import timedelta

from accounts.models import (
    AuditLog, Notification, EventApplication, User as UserModel, VolunteerAvailability,
    ApprovalRecord, AllocationRun,
)
from announcements.models import Announcement
from attendance.models import Attendance
from events.models import (
    Event, EventApproval, EventProposal, EventStaffAssignment, Zone,
    ZoneLeadAssignment,
)
from events.services import (
    EventGovernanceError, administrator_final_decision,
    assign_event_coordinator, coordinator_review_proposal,
)
from events.permissions import can_manage_event
from shifts.models import Shift, Signup
from shifts.services import RegistrationError, register_for_shift, cancel_signup, generate_allocation


class VolunteerConnectTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("volunteer1", "v1@example.test", "pass12345")
        self.other = get_user_model().objects.create_user("volunteer2", "v2@example.test", "pass12345")
        self.organizer = get_user_model().objects.create_user(
            "organizer1", "o1@example.test", "pass12345", role="organizer"
        )
        self.zone = Zone.objects.create(name="Main Zone")
        now = timezone.now() + timedelta(days=1)
        self.event = Event.objects.create(
            title="Community Event", location="Hall", start_at=now,
            end_at=now + timedelta(hours=8), published=True, created_by=self.organizer,
        )
        self.shift = Shift.objects.create(
            event=self.event, zone=self.zone, title="Morning",
            start_at=now, end_at=now + timedelta(hours=2), capacity=2,
        )

    def test_homepage_renders_hero_illustration(self):
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="hero-image"')
        self.assertContains(response, 'alt="Illustration of volunteers coming together to support their community"')

    def test_01_registration(self):
        response = self.client.post(reverse("register"), {
            "username": "newvolunteer", "email": "new@example.test",
            "first_name": "New", "last_name": "Volunteer",
            "phone": "", "password1": "SafePass!234", "password2": "SafePass!234",
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(get_user_model().objects.filter(username="newvolunteer").exists())

    def test_02_login_logout(self):
        self.assertTrue(self.client.login(username="volunteer1", password="pass12345"))
        self.assertEqual(self.client.post(reverse("logout")).status_code, 302)

    def test_03_role_redirect_protection(self):
        self.client.force_login(self.organizer)
        self.assertEqual(self.client.get(reverse("admin_dashboard")).status_code, 302)

    def test_04_event_create(self):
        self.client.force_login(self.organizer)
        start = timezone.now() + timedelta(days=3)
        response = self.client.post(reverse("event_create"), {
            "title": "Test Event", "description": "Synthetic", "location": "Lab",
            "start_at": start.strftime("%Y-%m-%dT%H:%M"),
            "end_at": (start + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M"),
            "published": "on",
        })
        self.assertEqual(response.status_code, 302)

    def test_05_shift_create(self):
        self.client.force_login(self.organizer)
        start_text = timezone.localtime(self.shift.start_at).strftime("%Y-%m-%dT%H:%M")
        end_text = timezone.localtime(self.shift.end_at).strftime("%Y-%m-%dT%H:%M")
        response = self.client.post(reverse("shift_create"), {
            "event": self.event.pk, "zone": self.zone.pk, "title": "Shift",
            "start_at": start_text,
            "end_at": end_text,
            "capacity": 3, "status": "open",
        })
        self.assertEqual(response.status_code, 302)

    def test_06_successful_signup(self):
        register_for_shift(self.user, self.shift.pk)
        self.assertTrue(Signup.objects.filter(volunteer=self.user, shift=self.shift, status="confirmed").exists())

    def test_07_duplicate_signup_rejected(self):
        register_for_shift(self.user, self.shift.pk)
        with self.assertRaises(RegistrationError):
            register_for_shift(self.user, self.shift.pk)

    def test_08_overlap_rejected(self):
        register_for_shift(self.user, self.shift.pk)
        later_shift = Shift.objects.create(
            event=self.event, zone=self.zone, title="Overlap",
            start_at=self.shift.start_at + timedelta(minutes=30),
            end_at=self.shift.end_at + timedelta(minutes=30), capacity=2,
        )
        with self.assertRaises(RegistrationError):
            register_for_shift(self.user, later_shift.pk)

    def test_09_full_capacity_rejected(self):
        self.shift.capacity = 1
        self.shift.save()
        register_for_shift(self.user, self.shift.pk)
        with self.assertRaises(RegistrationError):
            register_for_shift(self.other, self.shift.pk)

    def test_10_cancellation_and_restoration(self):
        signup = register_for_shift(self.user, self.shift.pk)
        cancel_signup(self.user, signup.pk)
        signup.refresh_from_db()
        self.assertEqual(signup.status, "cancelled")
        self.assertEqual(self.shift.available_seats, 2)

    def test_11_unauthorized_action_rejected(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("event_manage")).status_code, 302)
        self.assertTrue(AuditLog.objects.filter(action="permission_denied").exists())

    def test_12_attendance_update(self):
        signup = register_for_shift(self.user, self.shift.pk)
        record, _ = Attendance.objects.update_or_create(
            signup=signup, defaults={"status": "present", "marked_by": self.organizer}
        )
        self.assertEqual(record.status, "present")

    def test_13_audit_log_creation(self):
        register_for_shift(self.user, self.shift.pk)
        self.assertTrue(AuditLog.objects.filter(action="signup", entity_type="Shift").exists())

    def test_14_capacity_fixture_matrix(self):
        for capacity in range(1, 8):
            for attempt in range(1, capacity + 2):
                shift = Shift.objects.create(
                    event=self.event, zone=self.zone, title=f"Cap {capacity}-{attempt}",
                    start_at=self.shift.end_at + timedelta(hours=attempt),
                    end_at=self.shift.end_at + timedelta(hours=attempt + 1),
                    capacity=capacity,
                )
                for index in range(attempt):
                    volunteer = get_user_model().objects.create_user(
                        f"fixture_{capacity}_{attempt}_{index}", password="pass12345"
                    )
                    try:
                        register_for_shift(volunteer, shift.pk)
                    except RegistrationError:
                        pass
                self.assertLessEqual(shift.signups.filter(status="confirmed").count(), capacity)

    def test_15_overlap_fixture_matrix(self):
        for offset in range(15):
            shift = Shift.objects.create(
                event=self.event, zone=self.zone, title=f"Overlap {offset}",
                start_at=self.shift.start_at + timedelta(minutes=offset * 10),
                end_at=self.shift.end_at + timedelta(minutes=offset * 10), capacity=10,
            )
            volunteer = get_user_model().objects.create_user(f"overlap_{offset}", password="pass12345")
            register_for_shift(volunteer, shift.pk)
            self.assertFalse(shift.signups.filter(status="confirmed").count() > shift.capacity)

    def test_dashboard_chart_data_is_scoped_to_logged_in_volunteer(self):
        signup = register_for_shift(self.user, self.shift.pk)
        other_shift = Shift.objects.create(
            event=self.event, zone=self.zone, title="Other volunteer shift",
            start_at=self.shift.end_at + timedelta(hours=1),
            end_at=self.shift.end_at + timedelta(hours=3), capacity=2,
        )
        register_for_shift(self.other, other_shift.pk)
        self.client.force_login(self.user)
        response = self.client.get(reverse("volunteer_dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(sum(response.context["chart_data"]["registrations"]), 1)
        self.assertIn(
            signup.registered_at.date().strftime("%Y-%m"),
            response.context["chart_data"]["labels"],
        )
        self.assertIn(
            signup.registered_at.date().isoformat(),
            response.context["chart_data"]["activityLabels"],
        )
        self.assertEqual(
            response.context["weekly_activity"][signup.registered_at.date().weekday()]["value"],
            1,
        )
        self.assertContains(response, "registrationTrendChart")

    def test_application_availability_and_allocation_run_are_persisted(self):
        application = EventApplication.objects.create(
            volunteer=self.user,
            event=self.event,
            status=EventApplication.Status.SUBMITTED,
        )
        availability = VolunteerAvailability.objects.create(
            volunteer=self.user,
            date=timezone.localdate(self.shift.start_at),
            start_time=(timezone.localtime(self.shift.start_at)).time().replace(tzinfo=None),
            end_time=(timezone.localtime(self.shift.end_at)).time().replace(tzinfo=None),
        )
        self.assertTrue(application.pk)
        self.assertTrue(availability.pk)
        run = generate_allocation(self.event, self.organizer)
        self.assertGreaterEqual(run.recommendations.count(), 1)
        self.client.force_login(self.organizer)
        response = self.client.post(reverse("approve_schedule", args=[run.pk]))
        self.assertEqual(response.status_code, 302)
        run.refresh_from_db()
        self.assertEqual(run.status, "pending_admin")
        self.assertFalse(Signup.objects.filter(volunteer=self.user, shift=self.shift).exists())
        self.assertEqual(run.approval_records.filter(approver_role="organizer").count(), 1)
        admin = get_user_model().objects.create_user(
            "schedule_admin", password="pass12345", role="administrator"
        )
        self.client.force_login(admin)
        self.client.post(reverse("final_approve_schedule", args=[run.pk]), {"decision": "approve"})
        run.refresh_from_db()
        self.assertEqual(run.status, "approved")
        self.assertTrue(Signup.objects.filter(volunteer=self.user, shift=self.shift, status="confirmed").exists())
        self.assertEqual(run.approval_records.filter(approver_role="administrator").count(), 1)

    def test_event_directory_is_private_and_event_details_are_scoped(self):
        response = self.client.get(reverse("event_list"))
        self.assertEqual(response.status_code, 302)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("event_list")).status_code, 200)
        private_event = Event.objects.create(
            title="Another Organizer Private Event", location="Private",
            start_at=timezone.now() + timedelta(days=4),
            end_at=timezone.now() + timedelta(days=4, hours=2),
            created_by=self.organizer,
        )
        self.assertEqual(self.client.get(reverse("event_detail", args=[private_event.pk])).status_code, 404)

    def test_schedule_requires_organizer_then_admin_and_can_be_revised(self):
        EventApplication.objects.create(
            volunteer=self.user, event=self.event, status=EventApplication.Status.SUBMITTED
        )
        VolunteerAvailability.objects.create(
            volunteer=self.user,
            date=timezone.localdate(self.shift.start_at),
            start_time=timezone.localtime(self.shift.start_at).time().replace(tzinfo=None),
            end_time=timezone.localtime(self.shift.end_at).time().replace(tzinfo=None),
        )
        first = generate_allocation(self.event, self.organizer)
        self.client.force_login(self.organizer)
        self.client.post(reverse("approve_schedule", args=[first.pk]), {"decision": "reject", "comments": "Revise"})
        first.refresh_from_db()
        self.assertEqual(first.status, "revision_required")
        second = generate_allocation(self.event, self.organizer)
        self.assertEqual(second.version, first.version + 1)
        admin = get_user_model().objects.create_user(
            "early_schedule_admin", password="pass12345", role="administrator"
        )
        self.client.force_login(admin)
        self.client.post(reverse("final_approve_schedule", args=[second.pk]), {"decision": "approve"})
        second.refresh_from_db()
        self.assertNotEqual(second.status, "approved")

    def test_notification_read_is_limited_to_owner(self):
        own = Notification.objects.create(user=self.user, title="Own", message="Own notification")
        other = Notification.objects.create(user=self.other, title="Other", message="Private notification")
        self.client.force_login(self.user)
        self.client.post(reverse("notification_read", args=[other.pk]))
        other.refresh_from_db()
        self.assertFalse(other.is_read)
        self.client.post(reverse("notification_read", args=[own.pk]))
        own.refresh_from_db()
        self.assertTrue(own.is_read)

    def test_admin_analytics_filters_and_returns_database_chart_data(self):
        admin = get_user_model().objects.create_user(
            "analytics_admin", password="pass12345", role="administrator"
        )
        register_for_shift(self.user, self.shift.pk)
        self.client.force_login(admin)
        response = self.client.get(reverse("admin_dashboard"), {
            "period": "custom", "start": "2020-01-01", "end": "2030-01-01",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["period_signups"], 1)
        self.assertIn(self.event.title, response.context["chart_data"]["eventLabels"])
        self.assertIn("roleLabels", response.context["chart_data"])
        self.assertContains(response, "capacityChart")

    def test_zone_lead_access_is_scoped_to_event_zone_assignment(self):
        lead = get_user_model().objects.create_user(
            "assigned_zone_lead", password="pass12345", role="zone_lead"
        )
        self.event.zones.add(self.zone)
        ZoneLeadAssignment.objects.create(event=self.event, zone=self.zone, lead=lead)
        other_event = Event.objects.create(
            title="Unassigned Event", location="Other Hall",
            start_at=timezone.now() + timedelta(days=3),
            end_at=timezone.now() + timedelta(days=3, hours=4),
            created_by=self.organizer, published=True,
        )
        other_event.zones.add(self.zone)
        other_shift = Shift.objects.create(
            event=other_event, zone=self.zone, title="Unassigned Shift",
            start_at=other_event.start_at, end_at=other_event.start_at + timedelta(hours=2),
            capacity=2,
        )
        own_signup = Signup.objects.create(volunteer=self.user, shift=self.shift)
        other_signup = Signup.objects.create(volunteer=self.other, shift=other_shift)
        own_announcement = Announcement.objects.create(
            title="Assigned-zone update", body="For this assigned event.",
            event=self.event, zone=self.zone, author=self.organizer,
        )
        other_announcement = Announcement.objects.create(
            title="Other-event update", body="Not assigned to this lead.",
            event=other_event, zone=self.zone, author=self.organizer,
        )

        self.client.force_login(lead)
        calendar_response = self.client.get(reverse("shift_calendar"))
        self.assertEqual(calendar_response.status_code, 200)
        self.assertEqual(
            list(calendar_response.context["shifts"].values_list("pk", flat=True)),
            [self.shift.pk],
        )
        attendance_response = self.client.get(reverse("attendance_manage"))
        self.assertEqual(attendance_response.status_code, 200)
        self.assertEqual(
            list(attendance_response.context["signups"].values_list("pk", flat=True)),
            [own_signup.pk],
        )
        zone_response = self.client.get(reverse("zone_dashboard"))
        self.assertEqual(zone_response.status_code, 200)
        self.assertContains(zone_response, 'data-live="true"')
        self.assertEqual(
            [shift.pk for shift in zone_response.context["shifts"]],
            [self.shift.pk],
        )
        announcement_response = self.client.get(reverse("announcement_list"))
        self.assertEqual(announcement_response.status_code, 200)
        self.assertEqual(
            list(announcement_response.context["announcements"].values_list("pk", flat=True)),
            [own_announcement.pk],
        )
        live_response = self.client.get(reverse("live_dashboard"))
        self.assertEqual(live_response.status_code, 200)
        self.assertEqual(
            [row["id"] for row in live_response.json()["upcoming_shifts"]],
            [self.shift.pk],
        )
        self.assertNotEqual(own_signup.shift_id, other_signup.shift_id)
        self.assertNotEqual(own_announcement.pk, other_announcement.pk)


class EventProposalGovernanceTests(TestCase):
    def setUp(self):
        self.User = get_user_model()
        self.requester = self.User.objects.create_user(
            "proposal_requester", password="pass12345", role=UserModel.Role.VOLUNTEER
        )
        self.coordinator = self.User.objects.create_user(
            "proposal_coordinator", password="pass12345", role=UserModel.Role.VOLUNTEER
        )
        self.other_coordinator = self.User.objects.create_user(
            "proposal_other_coordinator", password="pass12345", role=UserModel.Role.VOLUNTEER
        )
        self.administrator = self.User.objects.create_user(
            "proposal_admin", password="pass12345", role=UserModel.Role.ADMINISTRATOR
        )

    def proposal_data(self, title="Community clean-up"):
        start = timezone.localtime(timezone.now() + timedelta(days=10))
        end = start + timedelta(hours=4)
        return {
            "title": title,
            "description": "A neighborhood clean-up and resource drive.",
            "department": "Community Services",
            "proposed_start_date": start.strftime("%Y-%m-%dT%H:%M"),
            "proposed_end_date": end.strftime("%Y-%m-%dT%H:%M"),
            "preferred_venue": "Riverside Park",
            "expected_participants": "80",
            "volunteer_requirements": "First aid and setup volunteers",
            "resources": "Gloves, bags, and water",
        }

    def create_proposal(self, requester=None, status=EventProposal.Status.SUBMITTED):
        requester = requester or self.requester
        start = timezone.now() + timedelta(days=10)
        return EventProposal.objects.create(
            requester=requester,
            title="Community clean-up",
            description="A neighborhood clean-up and resource drive.",
            department="Community Services",
            proposed_start_date=start,
            proposed_end_date=start + timedelta(hours=4),
            preferred_venue="Riverside Park",
            expected_participants=80,
            volunteer_requirements="First aid and setup volunteers",
            resources="Gloves, bags, and water",
            status=status,
        )

    def test_every_active_role_can_submit_and_anonymous_cannot(self):
        roles = [
            UserModel.Role.VOLUNTEER, UserModel.Role.ORGANIZER,
            UserModel.Role.ZONE_LEAD, UserModel.Role.ADMINISTRATOR,
        ]
        for index, role in enumerate(roles):
            user = self.User.objects.create_user(
                f"proposal_role_{index}", password="pass12345", role=role,
                organizer_approved=False,
            )
            self.client.force_login(user)
            response = self.client.post(
                reverse("proposal_create"),
                self.proposal_data(f"Proposal for {role}"),
            )
            self.assertEqual(response.status_code, 302)
            self.assertTrue(EventProposal.objects.filter(requester=user).exists())
        self.client.logout()
        response = self.client.post(reverse("proposal_create"), self.proposal_data())
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_requester_can_only_view_their_own_proposals(self):
        own = self.create_proposal()
        other = self.create_proposal(
            requester=self.other_coordinator,
        )
        self.client.force_login(self.requester)
        self.assertEqual(self.client.get(reverse("proposal_detail", args=[own.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("proposal_detail", args=[other.pk])).status_code, 302)
        self.assertContains(self.client.get(reverse("my_proposals")), own.title)
        self.assertNotContains(self.client.get(reverse("my_proposals")), "Proposal for someone else")

    def test_assignment_review_and_final_approval_create_private_event(self):
        proposal = self.create_proposal()
        assign_event_coordinator(
            self.administrator, proposal.pk, self.coordinator.pk, "Assigned by admin"
        )
        proposal.refresh_from_db()
        self.assertEqual(proposal.status, EventProposal.Status.COORDINATOR_ASSIGNED)
        with self.assertRaises(EventGovernanceError):
            coordinator_review_proposal(self.other_coordinator, proposal.pk, "recommend")
        coordinator_review_proposal(self.coordinator, proposal.pk, "recommend")
        proposal.refresh_from_db()
        self.assertEqual(proposal.status, EventProposal.Status.RECOMMENDED)
        event = administrator_final_decision(
            self.administrator, proposal.pk, "approve"
        )
        self.assertIsNotNone(event)
        self.assertFalse(event.published)
        self.assertTrue(event.is_private)
        self.assertEqual(event.requester_id, self.requester.pk)
        self.assertEqual(event.approved_by_id, self.administrator.pk)
        self.assertEqual(event.lifecycle_status, Event.Status.CONFIGURED)
        self.assertTrue(EventStaffAssignment.objects.filter(
            event=event, user=self.coordinator, active=True,
        ).exists())
        self.assertTrue(can_manage_event(self.coordinator, event))
        self.client.force_login(self.coordinator)
        self.assertEqual(
            self.client.get(reverse("event_detail", args=[event.pk])).status_code,
            200,
        )
        self.client.force_login(self.other_coordinator)
        self.assertEqual(
            self.client.get(reverse("event_detail", args=[event.pk])).status_code,
            404,
        )
        self.assertEqual(
            EventApproval.objects.filter(proposal=proposal).order_by("pk").last().decision,
            EventApproval.Decision.APPROVED,
        )

    def test_only_administrator_can_assign_coordinator(self):
        proposal = self.create_proposal()
        with self.assertRaises(EventGovernanceError):
            assign_event_coordinator(
                self.requester, proposal.pk, self.coordinator.pk
            )
        proposal.refresh_from_db()
        self.assertIsNone(proposal.coordinator_id)

    def test_administrator_cannot_finally_approve_before_coordinator_recommendation(self):
        proposal = self.create_proposal()
        with self.assertRaises(EventGovernanceError):
            administrator_final_decision(self.administrator, proposal.pk, "approve")
        self.assertFalse(Event.objects.filter(proposal=proposal).exists())

    def test_rejection_requires_and_retains_reason(self):
        proposal = self.create_proposal()
        assign_event_coordinator(self.administrator, proposal.pk, self.coordinator.pk)
        coordinator_review_proposal(self.coordinator, proposal.pk, "recommend")
        with self.assertRaises(EventGovernanceError):
            administrator_final_decision(self.administrator, proposal.pk, "reject", "")
        administrator_final_decision(
            self.administrator, proposal.pk, "reject", "Venue is unavailable."
        )
        approval = EventApproval.objects.get(
            proposal=proposal, stage=EventApproval.Stage.FINAL_ADMIN
        )
        self.assertEqual(approval.comments, "Venue is unavailable.")
        proposal.refresh_from_db()
        self.assertEqual(proposal.status, EventProposal.Status.REJECTED)

    def test_event_create_route_cannot_bypass_proposal_workflow(self):
        organizer = self.User.objects.create_user(
            "proposal_unapproved_organizer", password="pass12345",
            role=UserModel.Role.ORGANIZER, organizer_approved=False,
        )
        self.client.force_login(organizer)
        before = Event.objects.count()
        response = self.client.post(reverse("event_create"), {
            "title": "Direct event", "location": "Venue",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("proposal_create"))
        self.assertEqual(Event.objects.count(), before)
        self.assertEqual(self.client.get(reverse("proposal_create")).status_code, 200)


class ProfileNavigationTests(TestCase):
    def setUp(self):
        self.User = get_user_model()
        self.volunteer = self.User.objects.create_user(
            "nav_volunteer", password="pass12345", role=UserModel.Role.VOLUNTEER
        )
        self.organizer = self.User.objects.create_user(
            "nav_organizer", password="pass12345", role=UserModel.Role.ORGANIZER
        )
        self.zone_lead = self.User.objects.create_user(
            "nav_zone_lead", password="pass12345", role=UserModel.Role.ZONE_LEAD
        )
        self.administrator = self.User.objects.create_user(
            "nav_admin", password="pass12345", role=UserModel.Role.ADMINISTRATOR
        )

    def get_profile_markup(self, user):
        self.client.force_login(user)
        response = self.client.get(reverse("profile"))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def assert_main_nav_has_no_proposal_links(self, markup):
        nav = markup.partition('<nav class="navlinks" id="primary-navigation">')[2].partition("</nav>")[0]
        main_nav = nav.partition('<div class="profile-menu">')[0].lower()
        self.assertNotIn("propose event", main_nav)
        self.assertNotIn("my proposals", main_nav)
        self.assertNotIn('href="/events/"', main_nav)
        self.assertIn('href="/shifts/"', main_nav)
        self.assertIn('href="/announcements/"', main_nav)
        self.assertIn('href="/dashboard/"', main_nav)

    def test_volunteer_menu_and_main_navigation(self):
        markup = self.get_profile_markup(self.volunteer)
        self.assert_main_nav_has_no_proposal_links(markup)
        for label in (
            "My Profile", "Propose Event", "My Proposals", "My Applications",
            "My Shifts", "Account Settings", "Logout",
        ):
            self.assertIn(label, markup)
        self.assertNotIn("User Management", markup)
        self.assertIn(reverse("profile") + "#applications", markup)
        self.assertIn(reverse("attendance"), markup)
        for path in (
            reverse("profile"),
            reverse("proposal_create"),
            reverse("my_proposals"),
            reverse("attendance"),
        ):
            self.assertEqual(self.client.get(path).status_code, 200, path)
        self.assertEqual(self.client.post(reverse("logout")).status_code, 302)

    def test_organizer_menu_uses_existing_operations_routes(self):
        markup = self.get_profile_markup(self.organizer)
        event_start = timezone.now() + timedelta(days=5)
        Event.objects.create(
            title="Organizer menu event",
            location="Community hall",
            start_at=event_start,
            end_at=event_start + timedelta(hours=3),
            created_by=self.organizer,
        )
        self.assert_main_nav_has_no_proposal_links(markup)
        for label in (
            "My Profile", "Propose Event", "My Proposals",
            "Manage Assigned Events", "Team Management",
            "Account Settings", "Logout",
        ):
            self.assertIn(label, markup)
        self.assertIn(reverse("event_manage"), markup)
        self.assertIn(reverse("attendance_manage"), markup)
        self.assertNotIn("Event Approvals", markup)
        self.assertEqual(self.client.get(reverse("event_manage")).status_code, 200)
        self.assertEqual(self.client.get(reverse("attendance_manage")).status_code, 200)

    def test_zone_lead_menu_stays_scoped_to_zone_lead_pages(self):
        markup = self.get_profile_markup(self.zone_lead)
        self.assert_main_nav_has_no_proposal_links(markup)
        self.assertIn("Assigned Zones", markup)
        self.assertIn(reverse("zone_dashboard"), markup)
        self.assertIn(reverse("attendance_manage"), markup)
        self.assertNotIn("User Management", markup)
        self.assertNotIn("Manage Assigned Events", markup)
        self.assertEqual(self.client.get(reverse("zone_dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("attendance_manage")).status_code, 200)

    def test_administrator_menu_links_all_governance_queues(self):
        markup = self.get_profile_markup(self.administrator)
        self.assert_main_nav_has_no_proposal_links(markup)
        for label in (
            "Admin Profile", "Event Proposals", "Assign Event Coordinator",
            "Event Approvals", "Schedule Approvals", "User Management",
            "Analytics and Reports", "Account Settings", "Logout",
        ):
            self.assertIn(label, markup)
        self.assertIn(reverse("administrator_proposal_queue"), markup)
        self.assertIn(reverse("administrator_proposal_queue") + "?filter=assignment", markup)
        self.assertIn(reverse("administrator_proposal_queue") + "?filter=approval", markup)
        self.assertIn(reverse("admin_dashboard") + "#schedule-approvals", markup)
        self.assertIn(reverse("user_management"), markup)
        for path in (
            reverse("profile"),
            reverse("administrator_proposal_queue"),
            reverse("administrator_proposal_queue") + "?filter=assignment",
            reverse("administrator_proposal_queue") + "?filter=approval",
            reverse("admin_dashboard"),
            reverse("user_management"),
        ):
            self.assertEqual(self.client.get(path).status_code, 200, path)
        self.assertEqual(
            self.client.get(reverse("administrator_proposal_queue") + "?filter=assignment").status_code,
            200,
        )
        self.assertEqual(
            self.client.get(reverse("administrator_proposal_queue") + "?filter=approval").status_code,
            200,
        )

    def test_assigned_event_coordinator_gets_scoped_operations_menu(self):
        event_start = timezone.now() + timedelta(days=5)
        event = Event.objects.create(
            title="Coordinator-scoped event",
            location="Community hall",
            start_at=event_start,
            end_at=event_start + timedelta(hours=3),
            created_by=self.administrator,
        )
        EventStaffAssignment.objects.create(
            event=event,
            user=self.volunteer,
            staff_role=EventStaffAssignment.Role.COORDINATOR,
            assigned_by=self.administrator,
        )
        markup = self.get_profile_markup(self.volunteer)
        self.assertIn("Manage Assigned Events", markup)
        self.assertIn(reverse("event_manage"), markup)
        self.assertIn("Event Coordinator", markup)


class ConcurrentCapacityTest(TransactionTestCase):
    reset_sequences = True

    def test_last_seat_has_zero_violations(self):
        organizer = get_user_model().objects.create_user("concurrent_org", password="pass12345", role="organizer")
        zone = Zone.objects.create(name="Concurrent Zone")
        now = timezone.now() + timedelta(days=2)
        event = Event.objects.create(
            title="Concurrent Event", location="Test Lab", start_at=now,
            end_at=now + timedelta(hours=4), created_by=organizer, published=True,
        )
        shift = Shift.objects.create(
            event=event, zone=zone, title="Last Seat",
            start_at=now, end_at=now + timedelta(hours=2), capacity=1,
        )
        users = [
            get_user_model().objects.create_user(f"concurrent_{index}", password="pass12345")
            for index in range(2)
        ]

        def attempt(user):
            close_old_connections()
            try:
                register_for_shift(user, shift.pk)
                return "success"
            except RegistrationError:
                return "rejected"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(attempt, users))

        self.assertEqual(results.count("success"), 1)
        self.assertEqual(results.count("rejected"), 1)
        self.assertEqual(
            shift.signups.filter(status=Signup.Status.CONFIRMED).count(),
            1,
        )
