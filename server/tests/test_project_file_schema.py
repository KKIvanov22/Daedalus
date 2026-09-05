import unittest

from pydantic import ValidationError

from server.schemas.project_file import CreateUploadUrlRequest


class ProjectFileSchemaTests(unittest.TestCase):
    def test_normalizes_content_type_and_filename(self) -> None:
        payload = CreateUploadUrlRequest(filename=" report.pdf ", content_type="Application/PDF; charset=utf-8", size_bytes=1)
        self.assertEqual(payload.filename, "report.pdf")
        self.assertEqual(payload.content_type, "application/pdf")

    def test_rejects_path_like_filename(self) -> None:
        with self.assertRaises(ValidationError):
            CreateUploadUrlRequest(filename="../secret.txt", content_type="text/plain", size_bytes=1)

    def test_rejects_zero_byte_file(self) -> None:
        with self.assertRaises(ValidationError):
            CreateUploadUrlRequest(filename="empty.txt", content_type="text/plain", size_bytes=0)
