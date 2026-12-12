from django.contrib import admin

from .models import Report, User


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    """Show account state without exposing members' identity details."""

    list_display = (
        "id",
        "date_joined",
        "email_verified",
        "onboarding_complete",
        "is_available",
        "is_blocked",
        "suspended_until",
    )
    list_filter = (
        "email_verified",
        "onboarding_complete",
        "is_available",
        "is_blocked",
    )
    ordering = ("-date_joined",)
    fields = (
        "id",
        "date_joined",
        "email_verified",
        "onboarding_complete",
        "is_available",
        "is_blocked",
        "suspended_until",
    )
    readonly_fields = ("id", "date_joined")

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .filter(reports_received__isnull=False)
            .distinct()
            .defer(
                "email",
                "email_lookup",
                "display_name",
                "first_name",
                "last_name",
                "mockup_fun_name",
                "anonymous_intro",
                "photo",
            )
        )

    def has_add_permission(self, request):
        # Accounts are created through the verified signup flow.
        return False

    def save_model(self, request, obj, form, change):
        # Persist only the status fields shown in this restricted form. This
        # keeps deferred identity fields out of the admin save path as well.
        changed_fields = set(form.changed_data)
        if changed_fields:
            obj.save(update_fields=changed_fields)


@admin.register(Report)
class ReportAdmin(admin.ModelAdmin):
    """Expose a reported member's identity only inside that report case."""

    list_display = (
        "id",
        "reported_member_name",
        "reported_member_email",
        "severity",
        "status",
        "created_at",
    )
    list_filter = ("severity", "status", "created_at")
    ordering = ("-created_at",)
    fields = (
        "reported_member_name",
        "reported_member_email",
        "reporter_member_id",
        "connection",
        "reason",
        "severity",
        "status",
        "created_at",
    )
    readonly_fields = (
        "reported_member_name",
        "reported_member_email",
        "reporter_member_id",
        "connection",
        "reason",
        "severity",
        "created_at",
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("reported_user")

    @admin.display(description="Reported member", ordering="reported_user_id")
    def reported_member_name(self, obj):
        return obj.reported_user.display_name

    @admin.display(description="Reported email")
    def reported_member_email(self, obj):
        return obj.reported_user.email

    @admin.display(description="Reporter member ID")
    def reporter_member_id(self, obj):
        return f"GIM member #{obj.reporter_id}"

    def has_add_permission(self, request):
        # Reports must be submitted by a member from a real connection.
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.site_header = "GIM Connect moderation"
admin.site.site_title = "GIM Connect moderation"
admin.site.index_title = "Member safety"
