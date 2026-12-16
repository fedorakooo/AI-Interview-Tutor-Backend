import aioboto3
from botocore.config import Config
from botocore.exceptions import ClientError

from src.application.interfaces import IFileStorage
from src.config import S3Settings
from src.domain.errors import FileMissingError, S3DownloadError

MISSING_CODES = {"404", "NoSuchKey"}


class S3FileStorage(IFileStorage):
    def __init__(self, settings: S3Settings) -> None:
        self._bucket_name = settings.bucket_name
        self._session = aioboto3.Session()
        self._client_options = {
            "aws_access_key_id": settings.access_key,
            "aws_secret_access_key": settings.secret_access_key.get_secret_value(),
            "endpoint_url": settings.endpoint_url,
            "region_name": settings.region_name,
            "config": Config(signature_version="s3v4", connect_timeout=5, read_timeout=30),
        }

    async def read(self, key: str) -> bytes:
        try:
            async with self._session.client("s3", **self._client_options) as s3:
                response = await s3.get_object(Bucket=self._bucket_name, Key=key)
                return await response["Body"].read()
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in MISSING_CODES:
                raise FileMissingError("The file does not exist") from None
            raise S3DownloadError("The file was not downloaded") from error
        except Exception as error:
            raise S3DownloadError("The file was not downloaded") from error
