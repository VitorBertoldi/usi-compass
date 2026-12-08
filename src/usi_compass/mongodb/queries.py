"""The seven MongoDB queries (M1–M7) of the plan, as reusable Python functions.

Each function takes a connected `Database` and returns plain dicts, so the Streamlit app can use them directly.
Running this module executes every query with an example input and saves each result as JSON in
`results/mongodb/` (the "example inputs, reproducible results" deliverable):
    uv run python -m usi_compass.mongodb.queries
"""

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.database import Database

PROJECT_ROOT = Path(__file__).resolve().parents[3]
RESULTS_DIR = PROJECT_ROOT / "results" / "mongodb"

Doc = dict[str, Any]


def get_db(client: MongoClient) -> Database:
    return client[os.getenv("MONGODB_DB", "usi_compass")]


def lookup_department(local_field: str) -> Doc:
    return {"$lookup": {"from": "departments", "localField": local_field, "foreignField": "id", "as": "department"}}


# Each institute at most once per article, so `$unwind` gives distinct (department, article) pairs.
DISTINCT_INSTITUTES = {"$setUnion": ["$institute_ids", []]}


def percent(part: str | Doc, whole: str | Doc) -> Doc:
    """`part / whole` as a percentage with one decimal, or null when `whole` is 0 (no rate)."""
    return {"$cond": [
        {"$gt": [whole, 0]},
        {"$round": [{"$multiply": [100, {"$divide": [part, whole]}]}, 1]},
        None,
    ]}


def m1_article(db: Database, article_id: str) -> Doc | None:
    """M1: Retrieve a complete article with its authors, venue, and publication metadata."""
    return db.articles.find_one({"id": article_id}, {"_id": 0})


def m2_researcher_profile(db: Database, researcher_id: str) -> Doc | None:
    """M2: Retrieve a researcher profile with associated publications and available research information."""
    cursor = db.researchers.aggregate([
        {"$match": {"id": researcher_id}},
        {"$limit": 1},
        {"$lookup": {
            "from": "departments", "localField": "institute_ids", "foreignField": "id", "as": "departments",
            "pipeline": [{"$project": {"_id": 0, "id": 1, "name": 1, "acronym": 1}}],
        }},
        {"$lookup": {
            "from": "articles", "localField": "article_ids", "foreignField": "id", "as": "publications",
            "pipeline": [
                {"$project": {
                    "_id": 0, "id": 1, "title": 1, "year": 1, "type": 1, "venue": 1, "doi": 1, "cited_by_count": 1,
                    "authors": {"$map": {"input": "$authors", "in": "$$this.name"}},
                }},
                {"$sort": {"year": -1, "id": 1}},
            ],
        }},
        # article_ids is replaced by the publications themselves
        {"$project": {"_id": 0, "article_ids": 0}},
    ])
    return next(cursor, None)


def m3_publication_counts(db: Database) -> list[Doc]:
    """M3: Calculate publication counts by department, year, and article type."""
    return list(db.articles.aggregate([
        {"$project": {"year": 1, "type": 1, "institute_ids": DISTINCT_INSTITUTES}},
        # articles without an institute drop out here
        {"$unwind": "$institute_ids"},
        {"$group": {
            "_id": {"department_id": "$institute_ids", "year": "$year", "type": "$type"},
            "articles": {"$sum": 1},
        }},
        lookup_department("_id.department_id"),
        {"$project": {
            "_id": 0,
            "department_id": "$_id.department_id",
            "department": {"$first": "$department.name"},
            "year": "$_id.year",
            "type": "$_id.type",
            "articles": "$articles",
        }},
        {"$sort": {"department_id": 1, "year": 1, "type": 1}},
    ]))


def m4_citation_distribution(db: Database) -> list[Doc]:
    """M4: Analyze citation distributions by publication year and article type.

    Citation counts exist only for articles matched in OpenAlex. The others are reported as missing, not
    counted as 0: every accumulator below ignores null values.
    """
    citations = "$cited_by_count"
    return list(db.articles.aggregate([
        {"$match": {"year": {"$ne": None}}},
        {"$group": {
            "_id": {"year": "$year", "type": "$type"},
            "articles": {"$sum": 1},
            "known": {"$sum": {"$cond": [{"$isNumber": citations}, 1, 0]}},
            "total": {"$sum": citations},
            "avg": {"$avg": citations},
            "min": {"$min": citations},
            "median": {"$median": {"input": citations, "method": "approximate"}},
            "p90": {"$percentile": {"input": citations, "p": [0.9], "method": "approximate"}},
            "max": {"$max": citations},
            "uncited": {"$sum": {"$cond": [{"$eq": [citations, 0]}, 1, 0]}},
        }},
        {"$project": {
            "_id": 0,
            "year": "$_id.year",
            "type": "$_id.type",
            "articles": "$articles",
            "with_citation_count": "$known",
            "missing_citation_count": {"$subtract": ["$articles", "$known"]},
            "total_citations": "$total",
            "avg_citations": {"$round": ["$avg", 2]},
            "min_citations": "$min",
            "median_citations": "$median",
            "p90_citations": {"$first": "$p90"},
            "max_citations": "$max",
            "uncited": "$uncited",
        }},
        {"$sort": {"year": 1, "type": 1}},
    ]))


def m5_external_collaboration(db: Database) -> list[Doc]:
    """M5: Calculate external collaboration rates by department and year.

    Every article is classified as
      - external:    matched in OpenAlex, with at least one co-author from a non-USI institution on that article;
      - no_external: matched, no partner institution, and every author is a USI author (evidence complete);
      - unknown:     not matched, or a non-USI author without a known institution.
    The observed share divides `external` (numerator) by all the department's articles that year (denominator),
    so unknown articles lower it rather than being dropped. `affiliation_coverage_pct` says how many articles
    were classified. International collaboration needs a known partner country outside Switzerland.
    """
    every_author_is_usi = {"$and": [
        {"$gt": [{"$size": "$authors"}, 0]},
        {"$allElementsTrue": [{"$map": {"input": "$authors", "in": {"$eq": ["$$this.is_usi", True]}}}]},
    ]}
    status = {"$switch": {
        "branches": [
            {"case": {"$ne": ["$has_openalex", True]}, "then": "unknown"},
            {"case": {"$gt": [{"$size": "$partner_ids"}, 0]}, "then": "external"},
            {"case": every_author_is_usi, "then": "no_external"},
        ],
        "default": "unknown",
    }}
    is_international = {"$and": [
        {"$eq": ["$status", "external"]},
        {"$anyElementTrue": [{"$map": {
            "input": "$partner_countries",
            "in": {"$and": [{"$ne": ["$$this", None]}, {"$ne": ["$$this", "CH"]}]},
        }}]},
    ]}

    def count(condition: Doc) -> Doc:
        return {"$sum": {"$cond": [condition, 1, 0]}}

    return list(db.articles.aggregate([
        {"$match": {"year": {"$ne": None}}},
        {"$project": {
            "year": 1, "partner_countries": 1, "institute_ids": DISTINCT_INSTITUTES, "status": status,
        }},
        {"$unwind": "$institute_ids"},
        {"$group": {
            "_id": {"department_id": "$institute_ids", "year": "$year"},
            "articles": {"$sum": 1},
            "external": count({"$eq": ["$status", "external"]}),
            "international": count(is_international),
            "no_external": count({"$eq": ["$status", "no_external"]}),
            "unknown": count({"$eq": ["$status", "unknown"]}),
        }},
        lookup_department("_id.department_id"),
        {"$project": {
            "_id": 0,
            "department_id": "$_id.department_id",
            "department": {"$first": "$department.name"},
            "year": "$_id.year",
            "articles": "$articles",
            "external": "$external",
            "observed_external_share_pct": percent("$external", "$articles"),
            "international": "$international",
            "observed_international_share_pct": percent("$international", "$articles"),
            "no_external": "$no_external",
            "unknown": "$unknown",
            "affiliation_coverage_pct": percent({"$subtract": ["$articles", "$unknown"]}, "$articles"),
        }},
        {"$sort": {"department_id": 1, "year": 1}},
    ]))


def m6_partner_ranking(db: Database, limit: int = 20) -> list[Doc]:
    """M6: Rank partner institutions by the number of distinct collaborating USI researchers."""
    is_known_usi_author = {"$and": [{"$eq": ["$$this.is_usi", True]}, {"$ne": ["$$this.researcher_id", None]}]}
    return list(db.articles.aggregate([
        # consortium papers (> 50 authors) would inflate the researcher counts
        {"$match": {"author_count": {"$lte": 50}, "partner_ids.0": {"$exists": True}}},
        {"$project": {
            "id": 1,
            "partner_ids": 1,
            "usi_researchers": {"$map": {
                "input": {"$filter": {"input": "$authors", "cond": is_known_usi_author}},
                "in": "$$this.researcher_id",
            }},
        }},
        {"$unwind": "$partner_ids"},
        {"$group": {
            "_id": "$partner_ids",
            "researchers": {"$addToSet": "$usi_researchers"},
            "articles": {"$addToSet": "$id"},
        }},
        {"$project": {
            # researchers is a list of lists: flatten, then de-duplicate
            "usi_researchers": {"$size": {"$setUnion": {"$reduce": {
                "input": "$researchers", "initialValue": [], "in": {"$concatArrays": ["$$value", "$$this"]},
            }}}},
            "articles": {"$size": "$articles"},
        }},
        # ties are broken by the canonical partner id, so Spark (S5) can reproduce the exact order
        {"$sort": {"usi_researchers": -1, "articles": -1, "_id": 1}},
        {"$limit": limit},
        {"$lookup": {"from": "partner_institutions", "localField": "_id", "foreignField": "id", "as": "partner"}},
        {"$project": {
            "_id": 0,
            "partner_id": "$_id",
            "name": {"$first": "$partner.name"},
            "country": {"$first": "$partner.country"},
            "usi_researchers": "$usi_researchers",
            "articles": "$articles",
        }},
    ]))


def m7_top_topics(db: Database, start_year: int, end_year: int, top_n: int = 5) -> list[Doc]:
    """M7: Identify the most frequent research topics for each department over a selected period."""
    return list(db.articles.aggregate([
        {"$match": {"year": {"$gte": start_year, "$lte": end_year}, "topics.0": {"$exists": True}}},
        # only the main topic counts: topics[0] has the highest score, the rest are mostly noise
        {"$project": {"institute_ids": DISTINCT_INSTITUTES, "topic": {"$first": "$topics"}}},
        {"$unwind": "$institute_ids"},
        {"$group": {
            "_id": {"department_id": "$institute_ids", "topic_id": "$topic.id"},
            "topic": {"$first": "$topic.name"},
            "field": {"$first": "$topic.field"},
            "articles": {"$sum": 1},
        }},
        # sorted before grouping so each department's topics are pushed in rank order
        {"$sort": {"articles": -1, "_id.topic_id": 1}},
        {"$group": {
            "_id": "$_id.department_id",
            "articles": {"$sum": "$articles"},
            "topics": {"$push": {
                "topic_id": "$_id.topic_id", "topic": "$topic", "field": "$field", "articles": "$articles",
            }},
        }},
        lookup_department("_id"),
        {"$project": {
            "_id": 0,
            "department_id": "$_id",
            "department": {"$first": "$department.name"},
            "articles": "$articles",
            "top_topics": {"$slice": ["$topics", top_n]},
        }},
        {"$sort": {"department_id": 1}},
    ]))


# Example inputs: Ernst-Jan Wit (profile with roles, affiliations and competence areas), pub:488 (an article
# with ordered authors and publication-specific affiliations).
EXAMPLES: list[tuple[str, Callable[..., Any], Doc]] = [
    ("M1", m1_article, {"article_id": "pub:488"}),
    ("M2", m2_researcher_profile, {"researcher_id": "person:83636b7ab2950f852dbd345e9220c266"}),
    ("M3", m3_publication_counts, {}),
    ("M4", m4_citation_distribution, {}),
    ("M5", m5_external_collaboration, {}),
    ("M6", m6_partner_ranking, {"limit": 20}),
    ("M7", m7_top_topics, {"start_year": 2020, "end_year": 2024, "top_n": 5}),
]


def main() -> None:
    load_dotenv(PROJECT_ROOT / ".env")
    uri = os.getenv("MONGODB_URI", "mongodb://localhost:27017")

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    with MongoClient(uri, serverSelectionTimeoutMS=5000) as client:
        client.admin.command("ping")
        db = get_db(client)
        for query_id, function, parameters in EXAMPLES:
            result = function(db, **parameters)
            output = {
                "query": query_id,
                "function": function.__name__,
                "description": function.__doc__.splitlines()[0].removeprefix(f"{query_id}: "),
                "parameters": parameters,
                "results": result,
            }
            path = RESULTS_DIR / f"{function.__name__}.json"
            path.write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            size = len(result) if isinstance(result, list) else int(result is not None)
            print(f"{query_id} {function.__name__}: {size} result(s) -> {path.relative_to(PROJECT_ROOT)}")


if __name__ == "__main__":
    main()
