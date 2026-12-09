"""Tests for the MongoDB collections and the seven queries.

They run against the real database, so first:
    docker compose up -d mongo
    uv run python -m usi_compass.mongodb.loader
    uv run pytest tests/test_mongodb.py

If MongoDB is not running, every test is skipped instead of failing.
"""

import os
from collections.abc import Iterator

import pytest
from pymongo import MongoClient
from pymongo.database import Database
from pymongo.errors import ServerSelectionTimeoutError

from usi_compass.mongodb import queries
from usi_compass.mongodb.loader import (
    COLLECTIONS,
    MONGODB_DIR,
    load_collection,
    read_jsonl,
)

WIT = "person:83636b7ab2950f852dbd345e9220c266"
ARTICLE = "pub:488"
SOFTWARE_INSTITUTE = "unit:414"


@pytest.fixture(scope="module")
def db() -> Iterator[Database]:
    client: MongoClient = MongoClient(
        os.getenv("MONGODB_URI", "mongodb://localhost:27017"), serverSelectionTimeoutMS=2000
    )
    try:
        client.admin.command("ping")
    except ServerSelectionTimeoutError:
        pytest.skip("MongoDB is not running (docker compose up -d mongo)")
    with client:
        yield queries.get_db(client)


def file_rows(collection: str) -> list[dict]:
    return read_jsonl(MONGODB_DIR / f"{collection}.jsonl")


# ---------------------------------------------------------------- the load matches the files


@pytest.mark.parametrize("collection", COLLECTIONS)
def test_every_line_becomes_one_document(db: Database, collection: str) -> None:
    assert db[collection].count_documents({}) == len(file_rows(collection))
    assert len(db[collection].distinct("id")) == len(file_rows(collection)), "ids must be unique"


def test_reloading_creates_no_duplicates(db: Database) -> None:
    stats = load_collection(db, "departments")
    assert stats["inserted"] == 0
    assert stats["total"] == stats["read"]


# ---------------------------------------------------------------- the queries


def test_m1_returns_the_complete_article(db: Database) -> None:
    article = queries.m1_article(db, ARTICLE)
    expected = next(row for row in file_rows("articles") if row["id"] == ARTICLE)
    assert article == expected, "every field of the article, and nothing else (no _id)"
    assert [a["position"] for a in article["authors"]] == sorted(a["position"] for a in article["authors"])


def test_m1_unknown_article_returns_none(db: Database) -> None:
    assert queries.m1_article(db, "pub:does-not-exist") is None


def test_m2_profile_with_publications(db: Database) -> None:
    profile = queries.m2_researcher_profile(db, WIT)
    assert profile is not None
    assert profile["full_name"] == "Ernst-Jan Camiel Wit"
    assert profile["role"] == "Dean"
    assert profile["affiliations"] == ["Faculty of Informatics", "Institute of Computing (CI)"]
    assert [d["acronym"] for d in profile["departments"]] == ["CI"]
    assert len(profile["publications"]) == profile["article_count"] == 5
    years = [p["year"] for p in profile["publications"]]
    assert years == sorted(years, reverse=True), "newest publications first"


def test_m2_unknown_researcher_returns_none(db: Database) -> None:
    assert queries.m2_researcher_profile(db, "person:does-not-exist") is None


def test_m3_counts_each_article_once_per_department(db: Database) -> None:
    rows = queries.m3_publication_counts(db)
    for department in {row["department_id"] for row in rows}:
        counted = sum(row["articles"] for row in rows if row["department_id"] == department)
        distinct = sum(department in row["institute_ids"] for row in file_rows("articles"))
        assert counted == distinct, department


def test_m4_reports_known_and_missing_citation_counts(db: Database) -> None:
    rows = queries.m4_citation_distribution(db)
    assert all(row["with_citation_count"] + row["missing_citation_count"] == row["articles"] for row in rows)
    assert sum(row["missing_citation_count"] for row in rows) > 0, "missing counts are reported, not dropped"
    assert all(row["uncited"] <= row["with_citation_count"] for row in rows), "missing is not the same as 0"
    for row in rows:
        if row["with_citation_count"] == 0:
            assert row["avg_citations"] is None and row["median_citations"] is None
        else:
            assert row["min_citations"] <= row["median_citations"] <= row["max_citations"]


def test_m5_counts_denominator_unknown_and_coverage(db: Database) -> None:
    rows = queries.m5_external_collaboration(db)
    for row in rows:
        assert row["external"] + row["no_external"] + row["unknown"] == row["articles"]
        assert row["international"] <= row["external"]
        assert row["observed_external_share_pct"] == round(100 * row["external"] / row["articles"], 1)
        classified = row["articles"] - row["unknown"]
        assert row["affiliation_coverage_pct"] == round(100 * classified / row["articles"], 1)
    si_2023 = next(r for r in rows if r["department_id"] == SOFTWARE_INSTITUTE and r["year"] == 2023)
    assert (si_2023["articles"], si_2023["external"], si_2023["observed_external_share_pct"]) == (14, 9, 64.3)


def test_m5_zero_denominator_yields_no_rate(db: Database) -> None:
    rows = list(db.aggregate([
        {"$documents": [{"part": 0, "whole": 0}, {"part": 1, "whole": 3}]},
        {"$project": {"_id": 0, "rate": queries.percent("$part", "$whole")}},
    ]))
    assert rows == [{"rate": None}, {"rate": 33.3}]


def test_m6_counts_distinct_usi_researchers(db: Database) -> None:
    rows = queries.m6_partner_ranking(db, limit=20)
    assert rows[0]["name"] == "Politecnico di Milano"
    keys = [(-r["usi_researchers"], -r["articles"], r["partner_id"]) for r in rows]
    assert keys == sorted(keys), "ranked by researchers, then articles, then partner id"

    top = rows[0]["partner_id"]
    researchers = {
        author["researcher_id"]
        for article in file_rows("articles")
        if top in article["partner_ids"] and article["author_count"] <= 50
        for author in article["authors"]
        if author["is_usi"] is True and author["researcher_id"]
    }
    assert rows[0]["usi_researchers"] == len(researchers)


def test_m7_top_topics_per_department(db: Database) -> None:
    rows = queries.m7_top_topics(db, 2020, 2024, top_n=3)
    assert all(len(row["top_topics"]) <= 3 for row in rows)
    for row in rows:
        counts = [t["articles"] for t in row["top_topics"]]
        assert counts == sorted(counts, reverse=True)
    si = next(row for row in rows if row["department_id"] == SOFTWARE_INSTITUTE)
    assert (si["top_topics"][0]["topic"], si["top_topics"][0]["articles"]) == ("Software Engineering Research", 31)
