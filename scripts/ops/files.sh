#!/usr/bin/env bash
# Saves the CV files from the S3 storage to a tar file, or puts them back. It works with every storage that the
# application is configured for, so it also moves the files to another one: save, change S3_*, start, restore.
#
# Usage: scripts/ops/files.sh save <file.tar> | restore <file.tar>
# Platform Core must run, because it has the settings of the storage. The file holds personal data like the CVs do.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
[[ $# -eq 2 && ( "$1" == save || ( "$1" == restore && -f "$2" ) ) ]] ||
  { echo "Usage: $0 save|restore <file.tar>" >&2; exit 2; }
umask 077

program="$(cat <<'PYTHON'
import asyncio, io, sys, tarfile

import aioboto3
from botocore.exceptions import ClientError

from platform_core.config import S3Settings

# A CV has at most 10 MB, so one file at a time fits in the memory.
settings = S3Settings()
bucket = settings.bucket_name


async def save(s3):
    count = 0
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as archive:
        async for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket):
            for item in page.get("Contents", []):
                found = await s3.get_object(Bucket=bucket, Key=item["Key"])
                content = await found["Body"].read()
                entry = tarfile.TarInfo(item["Key"])
                entry.size, entry.mode = len(content), 0o600
                entry.pax_headers = {"content_type": found.get("ContentType", "application/octet-stream")}
                archive.addfile(entry, io.BytesIO(content))
                count += 1
    return count


async def restore(s3):
    try:
        await s3.head_bucket(Bucket=bucket)
    except ClientError:
        await s3.create_bucket(Bucket=bucket)
    count = 0
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
        for entry in archive:
            content = archive.extractfile(entry).read()
            kind = entry.pax_headers.get("content_type", "application/octet-stream")
            await s3.put_object(Bucket=bucket, Key=entry.name, Body=content, ContentType=kind)
            count += 1
    return count


async def main():
    async with aioboto3.Session().client(
        "s3",
        endpoint_url=settings.endpoint_url or None,
        aws_access_key_id=settings.access_key,
        aws_secret_access_key=settings.secret_access_key.get_secret_value(),
        region_name=settings.region_name,
    ) as s3:
        count = await {"save": save, "restore": restore}[sys.argv[1]](s3)
    print(f"{count} files", file=sys.stderr)


asyncio.run(main())
PYTHON
)"

core="$(container platform-core)"
if [[ "$1" == save ]]; then
  docker exec "$core" python -c "$program" save > "$2.part"
  mv "$2.part" "$2"
else
  docker exec --interactive "$core" python -c "$program" restore < "$2"
fi
