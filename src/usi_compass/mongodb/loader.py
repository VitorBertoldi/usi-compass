"""Load `data/load/mongodb/*.jsonl` into MongoDB.

Each line of a file becomes one document in the collection with the same name. Documents are matched on
their `id` field (`unit:…`, `person:…` / `oa:…`, `pub:…`, `inst:…`), so rerunning the loader updates them in
place instead of creating duplicates. Documents that are no longer in a file are removed.

Connection settings come from the environment (or `.env`):
    MONGODB_URI  default mongodb://localhost:27017
    MONGODB_DB   default usi_compass

Usage:
    docker compose up -d mongo
    uv run python -m usi_compass.mongodb.loader
"""

import json
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from pymongo import ASCENDING, MongoClient, ReplaceOne
from pymongo.database import Database

PROJECT_ROOT = Path(__file__).resolve().parents[3]
MONGODB_DIR = PROJECT_ROOT / "data" / "load" / "mongodb"

COLLECTIONS = ["departments", "researchers", "articles", "partner_institutions"]

# Secondary indexes for the fields queries filter or join on. `id` gets a unique index in every collection.
INDEXES: dict[str, list[str]] = {
    "departments": ["parent_id", "type"],
    "researchers": ["is_usi", "institute_ids", "article_ids", "full_name"],
    "articles": [
        "year",
        "authors.researcher_id",
        "institute_ids",
        "partner_ids",
        "partner_countries",
        "topics.id",
    ],
    "partner_institutions": ["country", "is_international"],
}

BATCH_SIZE = 1000

Doc = dict[str, Any]


def read_jsonl(path: Path) -> list[Doc]:
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


def load_collection(db: Database, name: str) -> dict[str, int]:
    docs = read_jsonl(MONGODB_DIR / f"{name}.jsonl")
    ids = [doc["id"] for doc in docs]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{name}: duplicate ids in the input file")

    collection = db[name]
    collection.create_index([("id", ASCENDING)], unique=True)

    inserted = replaced = 0
    for start in range(0, len(docs), BATCH_SIZE):
        batch = docs[start : start + BATCH_SIZE]
        result = collection.bulk_write(
            [ReplaceOne({"id": doc["id"]}, doc, upsert=True) for doc in batch], ordered=False
        )
        inserted += result.upserted_count
        replaced += result.matched_count

    removed = collection.delete_many({"id": {"$nin": ids}}).deleted_count

    for field in INDEXES.get(name, []):
        collection.create_index([(field, ASCENDING)])

    return {
        "read": len(docs),
        "inserted": inserted,
        "replaced": replaced,
        "removed": removed,
        "total": collection.count_documents({}),
    }


def main() -> None:
    load_dotenv(PROJECT_ROOT / ".env")
    uri = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
    db_name = os.getenv("MONGODB_DB", "usi_compass")

    with MongoClient(uri, serverSelectionTimeoutMS=5000) as client:
        client.admin.command("ping")
        db = client[db_name]
        print(f"Loading into {uri} / {db_name}")
        for name in COLLECTIONS:
            stats = load_collection(db, name)
            print(f"  {name:<22} " + "  ".join(f"{key}={value}" for key, value in stats.items()))


if __name__ == "__main__":
    main()
