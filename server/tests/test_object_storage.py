import unittest
from unittest.mock import Mock, patch

from server.core.config import settings
from server.services.object_storage import S3ObjectStorage


class S3ObjectStorageTests(unittest.TestCase):
    def test_presigned_upload_binds_private_key_type_and_size(self) -> None:
        client = Mock()
        client.generate_presigned_url.return_value = "https://storage.example/signed"
        with patch("server.services.object_storage.boto3.client", return_value=client), \
             patch.object(settings, "s3_bucket", "unit-test-bucket"), \
             patch.object(settings, "s3_access_key_id", "key"), \
             patch.object(settings, "s3_secret_access_key", "secret"):
            url = S3ObjectStorage().create_upload_url(key="projects/p/f", content_type="application/pdf", size_bytes=42)
        self.assertEqual(url, "https://storage.example/signed")
        params = client.generate_presigned_url.call_args.kwargs["Params"]
        self.assertEqual(params, {"Bucket": "unit-test-bucket", "Key": "projects/p/f", "ContentType": "application/pdf", "ContentLength": 42})
