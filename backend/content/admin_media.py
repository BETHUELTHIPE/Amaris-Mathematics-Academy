"""Private direct upload controls for the existing VideoAsset change form."""

import json
from urllib.error import URLError
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import JsonResponse
from django.urls import reverse
from django.utils.html import format_html

from .models import VideoAsset
from .services.course_media import FOLDER_URL, begin_video_upload, enabled_providers, verify_video_upload


def can_upload_media(user, provider, asset):
    if not user or not user.is_active or not user.is_staff:
        return False
    if provider == "vimeo":
        return user.is_superuser
    if provider == "s3":
        permission = "content.change_videoasset" if asset else "content.add_videoasset"
        return user.has_perm(permission)
    return False


class MediaUploadWidget(forms.HiddenInput):
    @property
    def is_hidden(self):
        return False

    def render(self, name, value, attrs=None, renderer=None):
        attrs = {**self.attrs, **(attrs or {})}
        hidden = super().render(name, value, attrs, renderer)
        if attrs.get("data-upload-admin") == "disabled":
            return hidden
        enabled = enabled_providers()
        return format_html(
            '<div data-academy-upload data-asset="{}" data-url="{}" data-s3="{}" data-vimeo="{}">'
            '<label for="academy-video-file">Video file</label> '
            '<input type="file" id="academy-video-file" accept="video/*,.mkv,.mxf,.m4v"> '
            '<button type="button" class="button" data-upload-start>Upload video</button> '
            '<button type="button" class="button" data-upload-cancel hidden>Cancel transfer</button> '
            '<progress data-upload-progress value="0" max="100" hidden></progress> '
            '<p data-upload-status aria-live="polite"></p>'
            '<p class="help">Select S3 or Vimeo under Provider, upload, then save this record. '
            'Large S3 files are sent directly in parts. '
            '<a href="{}" target="_blank" rel="noopener noreferrer">Open the academy Vimeo folder</a>.</p>'
            "{}</div>",
            attrs.get("data-asset", ""),
            reverse("admin:content_videoasset_begin_upload"),
            "yes" if enabled["s3"] and attrs.get("data-allow-s3") == "yes" else "no",
            "yes" if enabled["vimeo"] and attrs.get("data-allow-vimeo") == "yes" else "no",
            FOLDER_URL,
            hidden,
        )


class VideoAssetForm(forms.ModelForm):
    upload_ticket = forms.CharField(label="Direct video upload", required=False, widget=MediaUploadWidget)

    class Meta:
        model = VideoAsset
        fields = "__all__"

    class Media:
        js = ("content/admin-course-media.js",)

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.asset_id = "" if self.instance._state.adding else str(self.instance.pk)
        widget = self.fields["upload_ticket"].widget
        widget.attrs["data-asset"] = self.asset_id
        for provider in ("s3", "vimeo"):
            widget.attrs[f"data-allow-{provider}"] = "yes" if can_upload_media(user, provider, self.asset_id) else "no"
        if not any(widget.attrs[f"data-allow-{provider}"] == "yes" for provider in ("s3", "vimeo")):
            widget.attrs["data-upload-admin"] = "disabled"
        self.original_provider = self.instance.provider if self.asset_id else ""
        if enabled_providers()["s3"] and can_upload_media(user, "s3", self.asset_id):
            # Keep the old file reference intact while new assets use direct AWS uploads.
            self.fields["source_file"].disabled = True

    def clean(self):
        data = super().clean()
        provider = data.get("provider")
        ticket = data.get("upload_ticket")
        if ticket:
            if provider not in ("s3", "vimeo"):
                raise ValidationError("Choose the destination used for this upload.")
            if not can_upload_media(self.user, provider, self.asset_id):
                raise ValidationError("You do not have permission to upload to this destination.")
            reference = verify_video_upload(ticket, user_id=self.user.pk, asset_id=self.asset_id, provider=provider)
            if provider == "s3":
                self.instance.aws_media_key = reference
            else:
                self.instance.vimeo_video_id = reference
        elif provider in ("s3", "vimeo") and provider != self.original_provider and enabled_providers().get(provider):
            raise ValidationError("Upload a video to the selected destination before saving.")
        return data


def begin_admin_upload(request):
    if not request.user.is_active or not request.user.is_staff:
        raise PermissionDenied
    if request.method != "POST":
        return JsonResponse({"error": "Use POST to manage an upload."}, status=405)
    if len(request.body) > 4096:
        return JsonResponse({"error": "Invalid upload details."}, status=400)
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict):
            raise ValueError
        provider, asset = data["provider"], data["asset"]
        action = data.get("action", "start")
        if not isinstance(asset, str) or provider not in ("s3", "vimeo"):
            raise ValueError
        if not can_upload_media(request.user, provider, asset):
            raise PermissionDenied
        if asset and not VideoAsset.objects.filter(pk=UUID(asset)).exists():
            raise ValueError
        identity = {"user_id": request.user.pk, "asset_id": asset, "scope": "admin"}
        if action in ("start", "multipart_start"):
            filename, title = data["filename"], data["title"]
            if not (
                isinstance(title, str)
                and 0 < len(title.strip()) <= 180
                and isinstance(filename, str)
                and 0 < len(filename) <= 255
            ):
                raise ValueError
            params = {"filename": filename, "title": title.strip(), "size": data["size"], **identity}
            if action == "start":
                response = begin_video_upload(provider=provider, **params)
            elif provider == "s3":
                from .services.video_multipart import begin_multipart

                response = begin_multipart(**params)
            else:
                raise ValueError
        else:
            if provider != "s3" or not enabled_providers()["s3"]:
                raise ValueError
            token = data["ticket"]
            if not isinstance(token, str) or not token:
                raise ValueError
            from .services.video_multipart import cancel_multipart, complete_multipart, sign_multipart_parts

            if action == "multipart_sign":
                response = {"parts": sign_multipart_parts(token, numbers=data["numbers"], **identity)}
            elif action == "multipart_complete":
                # S3 ListParts is authoritative; no browser-supplied part inventory is needed.
                reply = complete_multipart(token, **identity)
                response = {"ticket": reply["video_ticket"]}
            elif action == "multipart_cancel":
                cancel_multipart(token, **identity)
                response = {}
            else:
                raise ValueError
    except ValidationError as exc:
        return JsonResponse({"error": exc.messages[0]}, status=400)
    except (KeyError, ValueError, TypeError):
        return JsonResponse({"error": "Invalid upload details."}, status=400)
    except (BotoCoreError, ClientError, URLError, TimeoutError):
        return JsonResponse({"error": "The upload provider is temporarily unavailable."}, status=502)
    return JsonResponse(response)
