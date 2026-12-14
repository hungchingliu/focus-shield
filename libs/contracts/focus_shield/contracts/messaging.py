from __future__ import annotations

import json
import re
from datetime import date
from urllib.parse import unquote_plus

from pydantic import BaseModel, ConfigDict

RAW_S3_KEY_PATTERN = re.compile(
    r"^raw/(?P<source>[^/]+)/dt=(?P<event_date>\d{4}-\d{2}-\d{2})/(?P<batch_id>[^/]+)\.jsonl\.gz$"
)


class S3ObjectRef(BaseModel):
    """Parsed reference to a raw .jsonl.gz batch object in S3."""

    model_config = ConfigDict(frozen=True)

    bucket: str
    key: str
    source: str
    event_date: date
    batch_id: str


def build_raw_s3_key(source: str, event_date: date, batch_id: str) -> str:
    """Build canonical S3 key: raw/<source>/dt=YYYY-MM-DD/<batch_id>.jsonl.gz."""
    return f"raw/{source}/dt={event_date.isoformat()}/{batch_id}.jsonl.gz"


def parse_s3_event_notification(raw_body: str) -> list[S3ObjectRef]:
    """Parse an S3 -> SQS JSON notification payload into S3ObjectRef items.

    Returns an empty list for S3 test handshake notifications (``s3:TestEvent``).
    Raises ``ValueError`` for malformed JSON or unexpected object key patterns.
    """
    try:
        payload = json.loads(raw_body)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in SQS message body: {exc}") from exc

    if not isinstance(payload, dict):
        raise ValueError("SQS message body must be a JSON object")

    if payload.get("Event") == "s3:TestEvent":
        return []

    records = payload.get("Records")
    if not isinstance(records, list):
        raise ValueError("S3 event notification missing 'Records' list")

    refs: list[S3ObjectRef] = []
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Invalid record entry in S3 event notification")
        s3_block = record.get("s3")
        if not isinstance(s3_block, dict):
            raise ValueError("S3 event record missing 's3' block")

        bucket_name = s3_block.get("bucket", {}).get("name")
        raw_key = s3_block.get("object", {}).get("key")
        if not isinstance(bucket_name, str) or not isinstance(raw_key, str):
            raise ValueError("S3 event record missing bucket name or object key")

        decoded_key = unquote_plus(raw_key)
        match = RAW_S3_KEY_PATTERN.match(decoded_key)
        if not match:
            raise ValueError(
                f"S3 object key '{decoded_key}' does not match canonical pattern "
                "raw/<source>/dt=YYYY-MM-DD/<batch_id>.jsonl.gz"
            )

        refs.append(
            S3ObjectRef(
                bucket=bucket_name,
                key=decoded_key,
                source=match.group("source"),
                event_date=date.fromisoformat(match.group("event_date")),
                batch_id=match.group("batch_id"),
            )
        )

    return refs
