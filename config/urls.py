from django.contrib import admin
from django.urls import path
from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.conf.urls.static import static
from accounts import views as accounts_views
from events import views as event_views
from shifts import views as shift_views
from attendance import views as attendance_views
from announcements import views as announcement_views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", accounts_views.home, name="home"),
    path("register/", accounts_views.register, name="register"),
    path("login/", accounts_views.SignInView.as_view(), name="login"),
    path("logout/", accounts_views.SignOutView.as_view(), name="logout"),
    path("profile/", accounts_views.profile, name="profile"),
    path("profile/availability/", accounts_views.availability_add, name="availability_add"),
    path("profile/availability/<int:pk>/delete/", accounts_views.availability_delete, name="availability_delete"),
    path("incidents/report/", accounts_views.incident_report, name="incident_report"),
    path("dashboard/", accounts_views.dashboard, name="dashboard"),
    path("dashboard/volunteer/", accounts_views.volunteer_dashboard, name="volunteer_dashboard"),
    path("dashboard/organizer/", shift_views.organizer_dashboard, name="organizer_dashboard"),
    path("dashboard/zone/", shift_views.zone_dashboard, name="zone_dashboard"),
    path("dashboard/admin/", accounts_views.admin_dashboard, name="admin_dashboard"),
    path("dashboard/admin/users/", accounts_views.user_management, name="user_management"),
    path("dashboard/admin/audit/", accounts_views.audit_history, name="audit_history"),
    path("dashboard/admin/export/users/", accounts_views.export_users_csv, name="export_users_csv"),
    path("notifications/<int:pk>/read/", accounts_views.mark_notification_read, name="notification_read"),
    path("api/live-dashboard/", shift_views.live_dashboard, name="live_dashboard"),

    path("proposals/new/", event_views.proposal_create, name="proposal_create"),
    path("proposals/mine/", event_views.my_proposals, name="my_proposals"),
    path("proposals/admin/", event_views.administrator_proposal_queue, name="administrator_proposal_queue"),
    path("proposals/assigned/", event_views.coordinator_proposal_queue, name="coordinator_proposal_queue"),
    path("proposals/<int:pk>/", event_views.proposal_detail, name="proposal_detail"),
    path("proposals/<int:pk>/edit/", event_views.proposal_edit, name="proposal_edit"),
    path("proposals/<int:pk>/document/", event_views.proposal_document, name="proposal_document"),
    path("proposals/<int:pk>/assign-coordinator/", event_views.proposal_assign_coordinator, name="proposal_assign_coordinator"),
    path("proposals/<int:pk>/administrator-decision/", event_views.proposal_admin_decision, name="proposal_admin_decision"),
    path("proposals/<int:pk>/coordinator-decision/", event_views.proposal_coordinator_decision, name="proposal_coordinator_decision"),

    path("events/", event_views.event_list, name="event_list"),
    path("events/<int:pk>/", event_views.event_detail, name="event_detail"),
    path("events/<int:event_id>/apply/", accounts_views.event_apply, name="event_apply"),
    path("manage/events/", event_views.event_manage, name="event_manage"),
    path("manage/events/create/", event_views.event_create, name="event_create"),
    path("manage/events/<int:pk>/edit/", event_views.event_edit, name="event_edit"),
    path("manage/events/<int:pk>/archive/", event_views.event_archive, name="event_archive"),
    path("manage/events/<int:pk>/status/", event_views.event_lifecycle, name="event_lifecycle"),
    path("manage/events/<int:event_id>/zones/create/", event_views.zone_create, name="zone_create"),

    path("shifts/", shift_views.shift_calendar, name="shift_calendar"),
    path("shifts/<int:pk>/signup/", shift_views.signup, name="shift_signup"),
    path("registrations/<int:pk>/cancel/", shift_views.cancel, name="signup_cancel"),
    path("registrations/<int:signup_id>/replacement/", shift_views.request_replacement, name="replacement_request"),
    path("manage/replacements/<int:replacement_id>/review/", shift_views.approve_replacement, name="replacement_review"),
    path("manage/shifts/", shift_views.shift_manage, name="shift_manage"),
    path("manage/shifts/create/", shift_views.shift_create, name="shift_create"),
    path("manage/shifts/<int:pk>/edit/", shift_views.shift_edit, name="shift_edit"),
    path("manage/shifts/<int:pk>/cancel/", shift_views.shift_cancel, name="shift_cancel"),
    path("manage/events/<int:event_id>/allocate/", shift_views.generate_schedule, name="generate_schedule"),
    path("manage/allocations/<int:run_id>/", shift_views.allocation_review, name="allocation_review"),
    path("manage/allocations/<int:run_id>/approve/", shift_views.approve_schedule, name="approve_schedule"),
    path("manage/allocations/<int:run_id>/final-approval/", shift_views.final_approve_schedule, name="final_approve_schedule"),

    path("attendance/", attendance_views.attendance, name="attendance"),
    path("attendance/scan/", attendance_views.attendance_scan, name="attendance_scan"),
    path("manage/attendance/", attendance_views.attendance_manage, name="attendance_manage"),

    path("announcements/", announcement_views.announcement_list, name="announcement_list"),
    path("manage/announcements/create/", announcement_views.announcement_create, name="announcement_create"),
    path("manage/announcements/<int:pk>/edit/", announcement_views.announcement_edit, name="announcement_edit"),
    path("manage/announcements/<int:pk>/delete/", announcement_views.announcement_delete, name="announcement_delete"),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
