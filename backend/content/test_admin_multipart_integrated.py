"""Integration of the actual admin form and shared multipart service; AWS API mocked."""

from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase, override_settings
from django.urls import reverse

from .admin_media import VideoAssetForm
from .models import VideoAsset
from .services.video_multipart import MIB


@override_settings(ACADEMY_MEDIA_BUCKET="mock-private-media")
class AdminMultipartIntegrationTests(TestCase):
    def test_admin_workflow_uses_authoritative_parts_and_saves_the_existing_verified_ticket(self):
        editor = get_user_model().objects.create_user(username="authorized-video-writer", is_staff=True)
        editor.user_permissions.add(Permission.objects.get(
            content_type__app_label="content", codename="add_videoasset"
        ))
        self.client.force_login(editor)
        endpoint = reverse("admin:content_videoasset_begin_upload")
        request = {"provider": "s3", "asset": ""}
        size = 132 * MIB + 23

        def action(name, **fields):
            return self.client.post(
                endpoint, {**request, "action": name, **fields}, content_type="application/json", secure=True
            )

        s3 = Mock()
        s3.create_multipart_upload.return_value = {"UploadId": "private-aws-session"}
        s3.generate_presigned_url.return_value = "https://example.invalid/private-signed-part"
        with (
            patch("content.services.video_multipart.s3_client", return_value=s3),
            patch("content.services.course_media.s3_client", return_value=s3),
        ):
            started = action("multipart_start", filename="lesson.mp4", size=size, title="Multipart algebra")
            self.assertEqual(started.status_code, 200)
            descriptor = started.json()
            total = descriptor["part_count"]
            part_size = descriptor["part_size"]
            self.assertGreater(total, 1)
            cfg = s3.create_multipart_upload.call_args.kwargs
            self.assertEqual(cfg["ServerSideEncryption"], "AES256")
            self.assertTrue(cfg["Key"].startswith("academy-media/videos/"))
            signed = action("multipart_sign", ticket=descriptor["ticket"], numbers=[1])
            self.assertEqual(signed.status_code, 200)
            self.assertEqual(s3.generate_presigned_url.call_args.kwargs["Params"]["ContentLength"], part_size)
            records = [
                {"PartNumber": n, "Size": min(part_size, size - (n - 1) * part_size), "ETag": f'"etag-{n}"'}
                for n in range(1, total + 1)
            ]
            paginator = s3.get_paginator.return_value
            paginator.paginate.return_value = [{"Parts": records[:-1]}, {"Parts": records[-1:]}]
            s3.head_object.return_value = {
                "ContentLength": size,
                "ContentType": "video/mp4",
                "Metadata": cfg["Metadata"],
                "ServerSideEncryption": "AES256",
            }
            done = action("multipart_complete", ticket=descriptor["ticket"])
            self.assertEqual(done.status_code, 200)
            self.assertEqual(set(done.json()), {"ticket"})
            self.assertFalse(VideoAsset.objects.exists())
            self.assertEqual(
                s3.complete_multipart_upload.call_args.kwargs["MultipartUpload"]["Parts"],
                [{"PartNumber": x["PartNumber"], "ETag": x["ETag"]} for x in records],
            )
            self.assertEqual(s3.complete_multipart_upload.call_args.kwargs["IfNoneMatch"], "*")

            form = VideoAssetForm(
                data={
                    "title": "Multipart algebra",
                    "provider": "s3",
                    "duration_seconds": 0,
                    "upload_ticket": done.json()["ticket"],
                },
                user=editor,
            )
            self.assertTrue(form.is_valid(), form.errors)
            result = form.save()
            self.assertEqual(result.aws_media_key, cfg["Key"])
            self.assertFalse(result.is_published)
