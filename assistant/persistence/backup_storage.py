"""Where the nightly dumps are kept: an S3 bucket, reached through the instance's IAM role (FR8, AD-13).

The `backup` command (story 3.2) uploads one dump a night under `backups/`, and `restore_check` (story 3.3) finds the
latest one and downloads it, both through this module. boto3 finds its credentials on its own: on the instance, the
role's, from the instance metadata service (IMDSv2). No AWS key is ever set in `.env`, the settings or the image.
The bucket, its 14-day expiry and the role's permissions are in `deploy/backup-bucket.yml`.
"""

from pathlib import Path
from typing import Protocol

import boto3
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

BACKUP_PREFIX = 'backups/'


class BackupStorage(Protocol):
    def upload(self, path: Path, key: str) -> None:
        """Store the file at `path` under `key`."""

    def latest_key(self, prefix: str = BACKUP_PREFIX) -> str | None:
        """The greatest key under `prefix`, so the newest dump (keys are UTC timestamps); None when there is none."""

    def download(self, key: str, path: Path) -> None:
        """Write the object at `key` to `path`."""


class S3BackupStorage:
    """BackupStorage on one S3 bucket. `client` is for tests; production passes none and gets boto3's."""

    def __init__(self, bucket, region, *, client=None):
        self.bucket = bucket
        self.region = region
        self._client = client if client is not None else boto3.client('s3', region_name=region)

    def upload(self, path, key):
        # SSE-S3 is the bucket's default too; asking for it on every object says so in the code as well
        self._client.upload_file(str(path), self.bucket, key, ExtraArgs={'ServerSideEncryption': 'AES256'})

    def latest_key(self, prefix=BACKUP_PREFIX):
        latest = None
        paginator = self._client.get_paginator('list_objects_v2')
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            for item in page.get('Contents', []):
                if latest is None or item['Key'] > latest:
                    latest = item['Key']
        return latest

    def download(self, key, path):
        self._client.download_file(self.bucket, key, str(path))


def backup_storage_from_settings():
    """The bucket of `BACKUP_BUCKET` in `AWS_REGION`; both must be set."""
    if not settings.BACKUP_BUCKET or not settings.AWS_REGION:
        raise ImproperlyConfigured('Set BACKUP_BUCKET and AWS_REGION to reach the backups')
    return S3BackupStorage(settings.BACKUP_BUCKET, settings.AWS_REGION)
