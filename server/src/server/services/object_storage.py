"""Provider-neutral object storage boundary backed by the standard S3 API."""

from dataclasses import dataclass
from typing import Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, BotoCoreError

from server.core.config import settings


class ObjectStorageError(Exception):
    pass


class ObjectNotFoundError(ObjectStorageError):
    pass


class ObjectReadBudgetError(ObjectStorageError):
    pass


@dataclass(frozen=True)
class ObjectMetadata:
    size_bytes: int
    content_type: str


class ObjectStorage(Protocol):
    def put(self, *, key: str, body: bytes, content_type: str) -> None: ...
    def get(self, *, key: str, max_bytes: int) -> bytes: ...
    def create_upload_url(self, *, key: str, content_type: str, size_bytes: int) -> str: ...
    def create_download_url(self, *, key: str) -> str: ...
    def head(self, *, key: str) -> ObjectMetadata: ...
    def delete_object(self, *, key: str) -> None: ...
    def delete_prefix(self, *, prefix: str) -> None: ...


class S3ObjectStorage:
    """Works with AWS S3, Cloudflare R2, and other standard S3-compatible APIs."""

    def __init__(self) -> None:
        settings.require_s3()
        self.bucket = settings.s3_bucket
        self._client = boto3.client(
            "s3",
            region_name=settings.s3_region,
            endpoint_url=settings.s3_endpoint_url,
            aws_access_key_id=settings.s3_access_key_id,
            aws_secret_access_key=settings.s3_secret_access_key,
            config=Config(s3={"addressing_style": settings.s3_addressing_style}, retries={"max_attempts": 3, "mode": "standard"}, connect_timeout=5, read_timeout=30),
        )

    def create_upload_url(self, *, key: str, content_type: str, size_bytes: int) -> str:
        try:
            return self._client.generate_presigned_url(
                "put_object",
                Params={"Bucket": self.bucket, "Key": key, "ContentType": content_type, "ContentLength": size_bytes},
                ExpiresIn=settings.s3_presigned_url_seconds,
                HttpMethod="PUT",
            )
        except (BotoCoreError, ClientError) as error:
            raise ObjectStorageError("Could not create upload URL") from error

    def put(self, *, key: str, body: bytes, content_type: str) -> None:
        try:
            self._client.put_object(Bucket=self.bucket, Key=key, Body=body, ContentType=content_type)
        except (BotoCoreError, ClientError) as error:
            raise ObjectStorageError("Could not store object") from error

    def get(self, *, key: str, max_bytes: int) -> bytes:
        if type(max_bytes) is not int or max_bytes < 1:
            raise ValueError("Object read budget must be positive")
        try:
            response = self._client.get_object(Bucket=self.bucket, Key=key)
            stream = response["Body"]
            try:
                if int(response["ContentLength"]) > max_bytes:
                    raise ObjectReadBudgetError("Object exceeds its read budget")
                payload = stream.read(max_bytes+1)
                if len(payload) > max_bytes:
                    raise ObjectReadBudgetError("Object exceeds its read budget")
                if len(payload) != int(response["ContentLength"]):
                    raise ObjectStorageError("Object read was incomplete")
                return payload
            finally:
                stream.close()
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                raise ObjectNotFoundError from error
            raise ObjectStorageError("Could not read object") from error
        except (BotoCoreError, OSError, KeyError, ValueError) as error:
            raise ObjectStorageError("Could not read object") from error

    def create_download_url(self, *, key: str) -> str:
        try:
            return self._client.generate_presigned_url(
                "get_object", Params={"Bucket": self.bucket, "Key": key},
                ExpiresIn=settings.s3_presigned_url_seconds, HttpMethod="GET",
            )
        except (BotoCoreError, ClientError) as error:
            raise ObjectStorageError("Could not create download URL") from error

    def head(self, *, key: str) -> ObjectMetadata:
        try:
            response = self._client.head_object(Bucket=self.bucket, Key=key)
            return ObjectMetadata(size_bytes=int(response["ContentLength"]), content_type=response.get("ContentType", "").split(";", 1)[0].lower())
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                raise ObjectNotFoundError from error
            raise ObjectStorageError("Could not inspect object") from error
        except BotoCoreError as error:
            raise ObjectStorageError("Could not inspect object") from error

    def delete_object(self, *, key: str) -> None:
        try:
            self._client.delete_object(Bucket=self.bucket, Key=key)
        except (BotoCoreError, ClientError) as error:
            raise ObjectStorageError("Could not delete object") from error

    def delete_prefix(self, *, prefix: str) -> None:
        try:
            paginator = self._client.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
                objects = [{"Key": entry["Key"]} for entry in page.get("Contents", [])]
                for offset in range(0, len(objects), 1000):
                    response = self._client.delete_objects(Bucket=self.bucket, Delete={"Objects": objects[offset:offset + 1000], "Quiet": True})
                    if response.get("Errors"):
                        raise ObjectStorageError("Object store rejected one or more deletes")
        except (BotoCoreError, ClientError) as error:
            raise ObjectStorageError("Could not delete object prefix") from error
