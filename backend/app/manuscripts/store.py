"""
Private per-user manuscript history (Mongo collection `manuscripts`).

Every query is filtered by owner, so one user can never read, list or
delete another user's record. Ids are random 128-bit hex strings, so they
can't be guessed either. Only extracted text is stored, never the original
file.
"""
from __future__ import annotations

import secrets
from datetime import datetime, timezone

from pymongo import DESCENDING

from app.db import get_mongo_db

COLLECTION = "manuscripts"
MAX_PER_USER = 100


def _col():
    return get_mongo_db()[COLLECTION]


def ensure_indexes() -> None:
    _col().create_index([("owner", 1), ("created_at", DESCENDING)], name="owner_created")


def new_id() -> str:
    return secrets.token_hex(16)


def count(owner: str) -> int:
    return _col().count_documents({"owner": owner})


def create(owner: str, doc: dict) -> str:
    mid = new_id()
    _col().insert_one({**doc, "_id": mid, "owner": owner, "created_at": datetime.now(timezone.utc)})
    return mid


def get(owner: str, mid: str) -> dict | None:
    return _col().find_one({"_id": mid, "owner": owner})


_SUMMARY_FIELDS = {"title": 1, "created_at": 1, "source.kind": 1, "report.analysed_at": 1, "report.keywords.term": 1}


def list_for(owner: str, limit: int, offset: int) -> tuple[list[dict], int]:
    cur = _col().find({"owner": owner}, _SUMMARY_FIELDS).sort("created_at", DESCENDING).skip(offset).limit(limit)
    return list(cur), count(owner)


def replace_report(owner: str, mid: str, report: dict) -> bool:
    return _col().update_one({"_id": mid, "owner": owner}, {"$set": {"report": report}}).matched_count == 1


def delete(owner: str, mid: str) -> bool:
    return _col().delete_one({"_id": mid, "owner": owner}).deleted_count == 1
