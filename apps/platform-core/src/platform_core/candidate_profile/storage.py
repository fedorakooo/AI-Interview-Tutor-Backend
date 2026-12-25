from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any

import aioboto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from platform_core.candidate_profile.errors import CvStorageError
from platform_core.candidate_profile.interfaces import ICvStorage
from platform_core.config import S3Settings


class S3CvStorage(ICvStorage):
    def __init__(self, settings: S3Settings) -> None:
        self._bucket_name = settings.bucket_name
        self._session = aioboto3.Session()
        self._client_options: dict[str, Any] = {
            "aws_access_key_id": settings.access_key,
            "aws_secret_access_key": settings.secret_access_key.get_secret_value(),
            "endpoint_url": settings.endpoint_url,
            "region_name": settings.region_name,
            "config": Config(
                signature_version="s3v4", connect_timeout=5, read_timeout=30, retries={"total_max_attempts": 2}
            ),
        }

    async def put(self, key: str, content: bytes, content_type: str = "application/pdf") -> None:
        async with self._client() as s3:
            await s3.put_object(Bucket=self._bucket_name, Key=key, Body=content, ContentType=content_type)

    async def get(self, key: str) -> bytes | None:
        async with self._client() as s3:
            try:
                found = await s3.get_object(Bucket=self._bucket_name, Key=key)
            except s3.exceptions.NoSuchKey:
                return None
            async with found["Body"] as body:
                content: bytes = await body.read()
            return content

    async def delete(self, key: str) -> None:
        async with self._client() as s3:
            await s3.delete_object(Bucket=self._bucket_name, Key=key)

    async def find_old(self, prefix: str, stored_before: datetime) -> AsyncIterator[list[str]]:
        async with self._client() as s3:
            pages = s3.get_paginator("list_objects_v2").paginate(Bucket=self._bucket_name, Prefix=prefix)
            async for page in pages:
                yield [item["Key"] for item in page.get("Contents", []) if item["LastModified"] < stored_before]

    @asynccontextmanager
    async def _client(self) -> AsyncIterator[Any]:
        try:
            async with self._session.client("s3", **self._client_options) as s3:
                yield s3
        except (BotoCoreError, ClientError, OSError) as error:
            # The error names the key, which holds the id of the user, so only its type goes on.
            raise CvStorageError(type(error).__name__) from None
