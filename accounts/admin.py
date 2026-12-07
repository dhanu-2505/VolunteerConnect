from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import User, AuditLog


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (("VolunteerConnect role", {"fields": ("role", "phone")}),)
    add_fieldsets = UserAdmin.add_fieldsets + (("VolunteerConnect role", {"fields": ("role", "phone")}),)


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("timestamp", "user", "action", "entity_type", "entity_id", "result")
    list_filter = ("result", "action", "entity_type")
    search_fields = ("action", "entity_type", "reason")
    readonly_fields = ("timestamp",)
