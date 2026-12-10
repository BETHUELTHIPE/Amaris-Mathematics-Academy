import sys
from types import ModuleType
from unittest.mock import Mock, patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .admin_media import VideoAssetForm
from .models import VideoAsset


@override_settings(
    ACADEMY_MEDIA_BUCKET="test-media",
    ACADEMY_VIMEO_TOKEN="fake-vimeo-token",
    ACADEMY_VIMEO_EMBED_DOMAINS=("academy.example.com",),
    STORAGES={
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
)
class AdminVideoMultipartTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.admin = User.objects.create_superuser(username="overall-admin")
        cls.no_media_staff = User.objects.create_user(username="non-media-staff", is_staff=True)
        cls.add_staff = User.objects.create_user(username="video-creator", is_staff=True)
        cls.edit_staff = User.objects.create_user(username="video-editor", is_staff=True)
        for actor, codename in ((cls.add_staff, "add_videoasset"), (cls.edit_staff, "change_videoasset")):
            actor.user_permissions.add(Permission.objects.get(content_type__app_label="content", codename=codename))
        cls.old = VideoAsset.objects.create(
            title="Existing", provider="s3", aws_media_key="academy-media/videos/old.mp4"
        )

    def setUp(self):
        self.endpoint = reverse("admin:content_videoasset_begin_upload")
        self.payload = {"provider": "s3", "asset": "", "filename": "algebra.mp4", "title": "Algebra", "size": 104857601}

    def post(self, client=None, **extra):
        return (client or self.client).post(
            self.endpoint, {**self.payload, **extra}, content_type="application/json", secure=True
        )

    def test_upload_roles_and_csrf(self):
        self.client.force_login(self.no_media_staff)
        self.assertEqual(self.post(action="multipart_start").status_code, 403)
        self.client.force_login(self.add_staff)
        self.assertEqual(self.post(asset=str(self.old.pk), action="multipart_start").status_code, 403)
        self.assertEqual(self.post(provider="vimeo").status_code, 403)
        self.assertContains(self.client.get(reverse("admin:content_videoasset_add"), secure=True), 'data-s3="yes"')
        self.assertContains(self.client.get(reverse("admin:content_videoasset_add"), secure=True), 'data-vimeo="no"')
        self.client.force_login(self.edit_staff)
        self.assertEqual(self.post(action="multipart_start").status_code, 403)
        change = self.client.get(reverse("admin:content_videoasset_change", args=[self.old.pk]), secure=True)
        self.assertContains(change, f'data-asset="{self.old.pk}"')
        self.assertContains(change, 'data-s3="yes"')

        secured = Client(enforce_csrf_checks=True)
        secured.force_login(self.admin)
        self.assertEqual(self.post(secured, action="multipart_start").status_code, 403)

    def test_multipart_calls_bind_actor_asset_scope_and_only_return_the_final_ticket(self):
        self.client.force_login(self.edit_staff)
        asset = str(self.old.pk)
        service = ModuleType("content.services.video_multipart")
        service.begin_multipart = Mock(return_value={"ticket": "session", "part_size": 67108864, "part_count": 2})
        service.sign_multipart_parts = Mock(
            return_value=[{"part_number": 2, "url": "https://example.invalid/signed-part"}]
        )
        service.complete_multipart = Mock(return_value={"key": "private-internal", "video_ticket": "save-this"})
        service.cancel_multipart = Mock(return_value=None)
        identity = {"user_id": self.edit_staff.pk, "asset_id": asset, "scope": "admin"}

        with patch.dict(sys.modules, {service.__name__: service}):
            self.assertEqual(self.post(asset=asset, action="multipart_start").json()["ticket"], "session")
            parts = self.post(asset=asset, action="multipart_sign", ticket="session", numbers=[2]).json()
            self.assertEqual(parts["parts"][0]["part_number"], 2)
            complete = self.post(asset=asset, action="multipart_complete", ticket="session")
            self.assertEqual(complete.json(), {"ticket": "save-this"})
            self.assertEqual(self.post(asset=asset, action="multipart_cancel", ticket="session").json(), {})
            self.assertEqual(self.post(asset=asset, action="multipart_sign", ticket="").status_code, 400)
            service.complete_multipart.side_effect = ValidationError("Wrong upload owner.")
            denied = self.post(asset=asset, action="multipart_complete", ticket="someone-elses-ticket")
            self.assertEqual(denied.status_code, 400)

        service.begin_multipart.assert_called_once_with(
            **identity, filename="algebra.mp4", title="Algebra", size=104857601
        )
        service.sign_multipart_parts.assert_called_once_with("session", **identity, numbers=[2])
        service.complete_multipart.assert_any_call("session", **identity)
        service.cancel_multipart.assert_called_once_with("session", **identity)
        self.old.refresh_from_db()
        self.assertEqual(self.old.aws_media_key, "academy-media/videos/old.mp4")

    def test_form_never_accepts_a_key_without_a_verified_upload_ticket(self):
        data = {"title": "Existing", "provider": "s3", "duration_seconds": 0, "upload_ticket": "save-this"}
        with patch("content.admin_media.verify_video_upload") as verify:
            verify.return_value = "academy-media/videos/new.mp4"
            forbidden = VideoAssetForm(data=data, instance=self.old, user=self.add_staff)
            self.assertFalse(forbidden.is_valid())
            verify.assert_not_called()
            allowed = VideoAssetForm(data=data, instance=self.old, user=self.edit_staff)
            self.assertTrue(allowed.is_valid(), allowed.errors)
            verify.assert_called_once_with(
                "save-this", user_id=self.edit_staff.pk, asset_id=str(self.old.pk), provider="s3"
            )
            changed = allowed.save()
        self.assertEqual(changed.aws_media_key, "academy-media/videos/new.mp4")
        self.assertFalse(changed.is_published)
