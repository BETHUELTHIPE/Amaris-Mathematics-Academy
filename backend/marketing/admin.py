from django.contrib import admin, messages
from django.db import transaction
from django.utils import timezone
from django.utils.html import format_html, format_html_join

from .drafts import generate
from .models import CampaignBrief


@admin.register(CampaignBrief)
class CampaignBriefAdmin(admin.ModelAdmin):
    list_display = ("title", "campaign_date", "audience", "grade", "video_cycle", "review_status")
    list_filter = ("audience", "video_cycle")
    search_fields = ("title", "programme", "grade")
    actions = ("mark_reviewed",)
    readonly_fields = ("checklist", "announcement", "sms_message", "video_storyboard", "reviewed_at", "updated_at")
    fieldsets = (
        (
            "Campaign brief",
            {
                "fields": (
                    "title",
                    "campaign_date",
                    "programme",
                    "lesson_details",
                    "lesson_schedule",
                    "price_or_offer",
                    "registration_url",
                    "audience",
                    "grade",
                    "video_cycle",
                    "short_sms_pitch",
                    "allow_staging_schedule",
                    "reuse_until",
                ),
                "description": "Private review only. Fill in verified facts. "
                "Save and continue editing to preview drafts.",
            },
        ),
        (
            "Drafts and review",
            {
                "fields": (
                    "checklist",
                    "announcement",
                    "sms_message",
                    "video_storyboard",
                    "reviewed_at",
                    "updated_at",
                ),
                "description": "This screen does not send or publish. Review the drafts before using the "
                "Mark selected briefs reviewed action in the campaign list.",
            },
        ),
    )

    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_staff and request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return self.has_module_permission(request)

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_delete_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def save_model(self, request, obj, form, change):
        if form.changed_data:
            obj.reviewed_at = None
        super().save_model(request, obj, form, change)

    @admin.display(description="Review")
    def review_status(self, obj):
        if obj.reviewed_at:
            return "Reviewed"
        return "Ready to review" if generate(obj).reviewable else "Needs details or edits"

    @admin.display(description="Review checklist")
    def checklist(self, obj):
        if not obj or not obj.pk:
            return "Save this brief to see the drafts and checklist."
        draft = generate(obj)
        missing = ", ".join(draft.missing)
        details = [
            (
                f"Please confirm: {missing}."
                if missing
                else "All brief fields are filled. Verify claims, dates and prices against the brief."
            ),
            *draft.issues,
            "SMS opt-out included. No personal information requested outside the Register page.",
            "Storyboard shows no people; obtain written consent before showing anyone identifiable.",
            f"Next brief: {draft.next_brief_date or '[PLACEHOLDER]'} (planning only).",
        ]
        return format_html("<ul>{}</ul>", format_html_join("", "<li>{}</li>", ((line,) for line in details)))

    @admin.display(description="Announcement draft")
    def announcement(self, obj):
        return self._preview(obj, "announcement", 120)

    @admin.display(description="SMS/WhatsApp draft")
    def sms_message(self, obj):
        return self._preview(obj, "sms", 160)

    def _preview(self, obj, field, limit):
        if not obj or not obj.pk:
            return "Save first."
        draft = generate(obj)
        count, unit = (draft.word_count, "words") if field == "announcement" else (draft.sms_length, "characters")
        return format_html(
            '<p>{}/{} {}</p><pre style="white-space:pre-wrap;overflow-wrap:anywhere">{}</pre>',
            count,
            limit,
            unit,
            getattr(draft, field),
        )

    @admin.display(description="Video storyboard (9:16)")
    def video_storyboard(self, obj):
        if not obj or not obj.pk:
            return "Save first."
        scenes = generate(obj).storyboard
        if not scenes:
            return "No storyboard for this cycle."
        return format_html(
            '<div style="overflow:auto"><table><thead><tr><th>Time</th><th>On-screen visual</th>'
            "<th>Voiceover</th><th>On-screen text / captions</th></tr></thead><tbody>{}</tbody></table></div>",
            format_html_join("", "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>", scenes),
        )

    @admin.action(permissions=["change"], description="Mark selected briefs reviewed (private only)")
    def mark_reviewed(self, request, queryset):
        count = skipped = 0
        with transaction.atomic():
            for brief in queryset.select_for_update():
                if brief.reviewed_at:
                    continue
                if not generate(brief).reviewable:
                    skipped += 1
                    continue
                brief.reviewed_at = timezone.now()
                brief.save(update_fields=["reviewed_at"])
                count += 1
        if count:
            self.message_user(request, f"{count} draft(s) marked reviewed. Nothing was sent or published by this action.")
        if skipped:
            self.message_user(request, f"{skipped} draft(s) still need details or edits.", messages.WARNING)
