"""MongoDB queries M1–M7.

Each function takes a connected `Database` and returns the query result.

Usage:
    uv run python -m usi_compass.mongodb.queries
"""

import os
from pathlib import Path
from pprint import pprint
from typing import Any

from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.database import Database

PROJECT_ROOT = Path(__file__).resolve().parents[3]

Doc = dict[str, Any]


def get_db(client: MongoClient) -> Database:
    return client[os.getenv("MONGODB_DB", "usi_compass")]


def lookup_department(local_field: str) -> Doc:
    return {"$lookup": {"from": "departments", "localField": local_field, "foreignField": "id", "as": "department"}}


def m1_article(db: Database, article_id: str) -> Doc | None:
    """M1: Retrieve a complete article with its authors, venue, and publication metadata."""
    return db.articles.find_one({"id": article_id}, {"_id": 0, "authors": 1, "venue": 1})


def m2_researcher_profile(db: Database, researcher_id: str) -> Doc | None:
    """M2: Retrieve a researcher profile with associated publications and available research information."""
    cursor = db.researchers.aggregate([
        {"$match": {"id": researcher_id}},
        {"$limit": 1},
        {"$lookup": {"from": "articles", "localField": "article_ids", "foreignField": "id", "as": "publications"}},
        {"$project": {
            "_id": 0,
            "research_interests": 1,
            "publications.title": 1,
            "publications.venue": 1,
            "publications.authors": 1,
        }},
    ])
    return next(cursor, None)


def m3_publication_counts(db: Database) -> list[Doc]:
    """M3: Calculate publication counts by department, year, and article type."""
    return list(db.articles.aggregate([
        # articles without an institute drop out here
        {"$unwind": "$institute_ids"},
        {"$group": {
            "_id": {"department_id": "$institute_ids", "year": "$year", "type": "$type"},
            "count": {"$sum": 1},
        }},
        lookup_department("_id.department_id"),
        {"$project": {
            "_id": 0,
            "department_id": "$_id.department_id",
            "department": {"$first": "$department.name"},
            "year": "$_id.year",
            "type": "$_id.type",
            "count": 1,
        }},
        {"$sort": {"department": 1, "year": 1, "type": 1}},
    ]))


def m4_citation_distribution(db: Database) -> list[Doc]:
    """M4: Analyze citation distributions by publication year and article type."""
    return list(db.articles.aggregate([
        # citation counts exist only for articles matched in OpenAlex
        {"$match": {"has_openalex": True, "year": {"$ne": None}}},
        {"$group": {
            "_id": {"year": "$year", "type": "$type"},
            "articles": {"$sum": 1},
            "total_citations": {"$sum": "$cited_by_count"},
            "avg_citations": {"$avg": "$cited_by_count"},
            "min_citations": {"$min": "$cited_by_count"},
            "max_citations": {"$max": "$cited_by_count"},
            "median_citations": {"$median": {"input": "$cited_by_count", "method": "approximate"}},
            "p90_citations": {"$percentile": {"input": "$cited_by_count", "p": [0.9], "method": "approximate"}},
            "uncited": {"$sum": {"$cond": [{"$eq": ["$cited_by_count", 0]}, 1, 0]}},
        }},
        {"$project": {
            "_id": 0,
            "year": "$_id.year",
            "type": "$_id.type",
            "articles": 1,
            "total_citations": 1,
            "avg_citations": {"$round": ["$avg_citations", 2]},
            "min_citations": 1,
            "median_citations": 1,
            "p90_citations": {"$first": "$p90_citations"},
            "max_citations": 1,
            "uncited": 1,
        }},
        {"$sort": {"year": 1, "type": 1}},
    ]))


def m5_external_collaboration(db: Database) -> list[Doc]:
    """M5: Calculate external collaboration rates by department and year."""
    has_partner = {"$gt": [{"$size": "$partner_ids"}, 0]}
    has_foreign_partner = {"$anyElementTrue": [
        {"$map": {"input": "$partner_countries", "in": {"$ne": ["$$this", "CH"]}}},
    ]}
    return list(db.articles.aggregate([
        # partners are known only for OpenAlex-matched articles; the others are unknown, not internal
        {"$match": {"has_openalex": True, "year": {"$ne": None}}},
        {"$unwind": "$institute_ids"},
        {"$group": {
            "_id": {"department_id": "$institute_ids", "year": "$year"},
            "articles": {"$sum": 1},
            "external": {"$sum": {"$cond": [has_partner, 1, 0]}},
            "international": {"$sum": {"$cond": [has_foreign_partner, 1, 0]}},
        }},
        lookup_department("_id.department_id"),
        {"$project": {
            "_id": 0,
            "department_id": "$_id.department_id",
            "department": {"$first": "$department.name"},
            "year": "$_id.year",
            "articles": 1,
            "external": 1,
            "external_rate": {"$round": [{"$divide": ["$external", "$articles"]}, 3]},
            "international": 1,
            "international_rate": {"$round": [{"$divide": ["$international", "$articles"]}, 3]},
        }},
        {"$sort": {"department": 1, "year": 1}},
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
        {"$sort": {"usi_researchers": -1, "articles": -1, "_id": 1}},
        {"$limit": limit},
        {"$lookup": {"from": "partner_institutions", "localField": "_id", "foreignField": "id", "as": "partner"}},
        {"$project": {
            "_id": 0,
            "partner_id": "$_id",
            "name": {"$first": "$partner.name"},
            "country": {"$first": "$partner.country"},
            "usi_researchers": 1,
            "articles": 1,
        }},
    ]))


def m7_top_topics(db: Database, start_year: int, end_year: int, top_n: int = 5) -> list[Doc]:
    """M7: Identify the most frequent research topics for each department over a selected period."""
    return list(db.articles.aggregate([
        {"$match": {"year": {"$gte": start_year, "$lte": end_year}, "topics.0": {"$exists": True}}},
        # only the main topic counts: topics[0] has the highest score, the rest are mostly noise
        {"$project": {"institute_ids": 1, "topic": {"$first": "$topics"}}},
        {"$unwind": "$institute_ids"},
        {"$group": {
            "_id": {"department_id": "$institute_ids", "topic_id": "$topic.id"},
            "topic": {"$first": "$topic.name"},
            "field": {"$first": "$topic.field"},
            "articles": {"$sum": 1},
        }},
        # sorted before grouping so each department's topics are pushed in rank order
        {"$sort": {"articles": -1, "topic": 1}},
        {"$group": {
            "_id": "$_id.department_id",
            "total_articles": {"$sum": "$articles"},
            "topics": {"$push": {
                "topic_id": "$_id.topic_id", "topic": "$topic", "field": "$field", "articles": "$articles",
            }},
        }},
        lookup_department("_id"),
        {"$project": {
            "_id": 0,
            "department_id": "$_id",
            "department": {"$first": "$department.name"},
            "total_articles": 1,
            "top_topics": {"$slice": ["$topics", top_n]},
        }},
        {"$sort": {"department": 1}},
    ]))


def main() -> None:
    load_dotenv(PROJECT_ROOT / ".env")
    uri = os.getenv("MONGODB_URI", "mongodb://localhost:27017")

    with MongoClient(uri, serverSelectionTimeoutMS=5000) as client:
        db = get_db(client)
        results = {
            "M1": m1_article(db, "pub:488"),
            "M2": m2_researcher_profile(db, "person:83636b7ab2950f852dbd345e9220c266"),
            "M3": m3_publication_counts(db),
            "M4": m4_citation_distribution(db),
            "M5": m5_external_collaboration(db),
            "M6": m6_partner_ranking(db),
            "M7": m7_top_topics(db, 2020, 2024),
        }
        for name, result in results.items():
            print(f"\n=== {name} ===")
            pprint(result, sort_dicts=False)


if __name__ == "__main__":
    main()
