from unittest.mock import patch

from botocore.exceptions import ClientError
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, override_settings

from .services.course_media import REQUEST_SCOPE, valid_requested_video_key
from .services.video_multipart import (
    GIB,
    MAX_OBJECT_SIZE,
    MAX_PARTS,
    MIB,
    begin_multipart,
    cancel_multipart,
    complete_multipart,
    multipart_plan,
    sign_multipart_parts,
)


@override_settings(ACADEMY_MEDIA_BUCKET="synthetic-private-bucket", ACADEMY_MEDIA_REGION="eu-north-1")
class PrivateVideoMultipartTests(SimpleTestCase):
    def setUp(self):
        self.client = self.enterContext(patch("content.services.video_multipart.s3_client")).return_value
        self.client.create_multipart_upload.return_value = {"UploadId": "synthetic-storage-upload"}
        self.client.generate_presigned_url.return_value = "https://storage.example.test/synthetic"
        self.asset = "995504e6-ff43-43a2-8066-7b139912f048"
        self.actor = {"user_id": 7, "asset_id": self.asset, "scope": REQUEST_SCOPE}
        self.size = 65 * MIB

    def begin(self):
        return begin_multipart(**self.actor, filename="synthetic.mp4", title="Fixture", size=self.size)

    def manifest(self):
        return [
            {"PartNumber": 1, "Size": 32 * MIB, "ETag": '"first"'},
            {"PartNumber": 2, "Size": 32 * MIB, "ETag": '"second"'},
            {"PartNumber": 3, "Size": MIB, "ETag": '"last"'},
        ]

    def prime_completion(self):
        spec = self.client.create_multipart_upload.call_args.kwargs
        first, second, last = self.manifest()
        self.client.get_paginator.return_value.paginate.return_value = [
            {"Parts": [first, second]}, {"Parts": [last]},
        ]
        self.client.head_object.return_value = {
            "ContentLength": self.size, "ContentType": "video/mp4", "ServerSideEncryption": "AES256",
            "Metadata": spec["Metadata"],
        }
        return spec

    def test_size_math_reaches_s3_limit_without_large_transfer(self):
        self.assertEqual(multipart_plan(MAX_OBJECT_SIZE), (5 * GIB, MAX_PARTS))
        self.assertEqual(multipart_plan(32 * MIB + 1), (32 * MIB, 2))
        self.assertEqual(multipart_plan(1), (32 * MIB, 1))
        with self.assertRaises(ValidationError):
            multipart_plan(MAX_OBJECT_SIZE + 1)
        with self.assertRaises(ValidationError):
            multipart_plan(True)

    def test_parts_are_private_owner_and_exact_length_bound(self):
        plan = self.begin()
        init = self.client.create_multipart_upload.call_args.kwargs
        self.assertTrue(valid_requested_video_key(self.asset, init["Key"]))
        self.assertEqual(init["ServerSideEncryption"], "AES256")
        self.assertNotIn("ACL", init)
        self.assertEqual(plan["part_count"], 3)
        for actor in ({**self.actor, "user_id": 8}, {**self.actor, "scope": "tutor"}):
            with self.assertRaises(ValidationError):
                sign_multipart_parts(plan["ticket"], numbers=[1], **actor)
        with self.assertRaises(ValidationError):
            sign_multipart_parts(plan["ticket"], numbers=[4], **self.actor)
        with self.assertRaises(ValidationError):
            sign_multipart_parts(plan["ticket"], numbers=[1, 1], **self.actor)
        self.client.generate_presigned_url.assert_not_called()

        signed = sign_multipart_parts(plan["ticket"], numbers=[3], **self.actor)
        self.assertEqual(signed[0]["part_number"], 3)
        call = self.client.generate_presigned_url.call_args
        self.assertEqual(call.args, ("upload_part",))
        self.assertEqual(call.kwargs["Params"]["ContentLength"], MIB)
        self.assertEqual(call.kwargs["ExpiresIn"], 900)

    def test_completion_uses_paged_provider_manifest_without_browser_etags(self):
        ticket = self.begin()["ticket"]
        spec = self.prime_completion()
        result = complete_multipart(ticket, **self.actor)
        self.assertEqual(result["key"], spec["Key"])
        self.assertTrue(result["video_ticket"])
        call = self.client.complete_multipart_upload.call_args.kwargs
        self.assertEqual(call["IfNoneMatch"], "*")
        self.assertEqual([x["PartNumber"] for x in call["MultipartUpload"]["Parts"]], [1, 2, 3])

    def test_invalid_length_or_manifest_does_not_complete(self):
        ticket = self.begin()["ticket"]
        self.prime_completion()
        with self.assertRaises(ValidationError):
            complete_multipart(ticket, parts=[{"part_number": 3, "etag": '"fake"'}], **self.actor)
        broken = self.manifest()
        broken[-1]["Size"] = MIB + 1
        self.client.get_paginator.return_value.paginate.return_value = [{"Parts": broken}]
        with self.assertRaises(ValidationError):
            complete_multipart(ticket, **self.actor)
        self.client.complete_multipart_upload.assert_not_called()

    def test_recover_lost_completion_only_for_the_exact_tagged_object(self):
        ticket = self.begin()["ticket"]
        self.prime_completion()
        self.client.get_paginator.return_value.paginate.side_effect = ClientError(
            {"Error": {"Code": "NoSuchUpload"}}, "ListParts",
        )
        self.assertEqual(complete_multipart(ticket, **self.actor)["size"], self.size)
        self.client.head_object.return_value["Metadata"] = {}
        with self.assertRaises(ValidationError):
            complete_multipart(ticket, **self.actor)

    def test_cancel_is_owner_bound_and_does_not_delete_completed_objects(self):
        ticket = self.begin()["ticket"]
        with self.assertRaises(ValidationError):
            cancel_multipart(ticket, **{**self.actor, "user_id": 55})
        self.client.abort_multipart_upload.assert_not_called()
        cancel_multipart(ticket, **self.actor)
        self.client.abort_multipart_upload.assert_called_once()
        self.client.delete_object.assert_not_called()
        self.client.abort_multipart_upload.side_effect = ClientError(
            {"Error": {"Code": "NoSuchUpload"}}, "AbortMultipartUpload",
        )
        cancel_multipart(ticket, **self.actor)
