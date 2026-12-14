from __future__ import annotations

import gzip
import io
from datetime import date
from typing import Protocol

import boto3

from focus_shield.contracts import build_raw_s3_key
from focus_shield_generator.config import GeneratorSettings


class S3ClientProtocol(Protocol):
    def put_object(
        self,
        *,
        Bucket: str,
        Key: str,
        Body: bytes,
        ContentType: str,
        ContentEncoding: str,
    ) -> object: ...


def gzip_jsonl_lines(lines: list[str]) -> bytes:
    """Serialize JSONL lines into gzip-compressed UTF-8 bytes in memory."""
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:
        payload = ("\n".join(lines) + "\n").encode("utf-8")
        gz.write(payload)
    return buf.getvalue()


def create_s3_client(settings: GeneratorSettings) -> S3ClientProtocol:
    return boto3.client(
        "s3",
        region_name=settings.aws_region,
        endpoint_url=settings.aws_endpoint_url,
        aws_access_key_id=settings.aws_access_key_id,
        aws_secret_access_key=settings.aws_secret_access_key,
    )


def upload_batch_to_s3(
    *,
    s3_client: S3ClientProtocol,
    bucket: str,
    source: str,
    event_date: date,
    batch_id: str,
    payload: bytes,
) -> str:
    """Upload gzipped JSONL payload to the canonical raw S3 key and return the key."""
    key = build_raw_s3_key(source=source, event_date=event_date, batch_id=batch_id)
    s3_client.put_object(
        Bucket=bucket,
        Key=key,
        Body=payload,
        ContentType="application/x-ndjson",
        ContentEncoding="gzip",
    )
    return key
