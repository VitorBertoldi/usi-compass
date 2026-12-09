"""S5: rank partner institutions by distinct collaborating USI researchers.

From the repository root:
    uv run --with pyspark==4.3.0 python scripts/spark/s5.py

Uses the same counting and ordering rules as MongoDB M6.
"""

import argparse
import json
import os

from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure
from pyspark.sql import functions as F

from shared import PROJECT_ROOT, parquet_snapshot, start_spark

from usi_compass.mongodb.queries import get_db, m6_partner_ranking


def rank_partners(articles, institutions):
    collaborations = (
        articles.filter(F.col("author_count") <= 50)
        .select(
            F.col("id").alias("article_id"),
            F.explode("partner_ids").alias("institution_id"),
            F.filter("authors", lambda author: author.is_usi).alias("usi_authors"),
        )
        # Retain article–partner pairs even when there is no identified USI author.
        .withColumn("author", F.explode_outer("usi_authors"))
    )
    return (
        collaborations.groupBy("institution_id")
        .agg(
            F.countDistinct("author.researcher_id").alias("usi_researchers"),
            F.countDistinct("article_id").alias("articles"),
        )
        .join(
            institutions.select(F.col("id").alias("institution_id"), "name", "country"),
            "institution_id",
            "left",
        )
        .select("institution_id", "name", "country", "usi_researchers", "articles")
        .orderBy(F.desc("usi_researchers"), F.desc("articles"), "institution_id")
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--refresh", action="store_true", help="rebuild the Parquet snapshots")
    args = parser.parse_args()
    root = PROJECT_ROOT
    spark = start_spark("USI Compass - S5")
    try:
        tables = {
            name: parquet_snapshot(spark, f"mongodb/{name}", args.refresh)
            for name in ("articles", "partner_institutions")
        }
        results = rank_partners(tables["articles"], tables["partner_institutions"])
        rows = [row.asDict() for row in results.collect()]
        results.show(20, truncate=False)
    finally:
        spark.stop()

    load_dotenv(root / ".env")
    uri = os.getenv("MONGODB_URI", "mongodb://127.0.0.1:27017")
    try:
        with MongoClient(uri, serverSelectionTimeoutMS=3000) as client:
            expected = m6_partner_ranking(get_db(client), limit=max(len(rows) + 1, 1))
    except ConnectionFailure:
        comparison = "not compared: MongoDB is unavailable"
    else:
        for row in expected:
            row["institution_id"] = row.pop("partner_id")
        if rows != expected:
            raise SystemExit("S5 differs from MongoDB M6; check that the same exports were loaded.")
        comparison = f"matches MongoDB M6 ({len(rows)} rows identical)"
    output = root / "results/spark/s5_partner_ranking.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({
        "analysis": "S5 partner institution ranking (MongoDB M6)",
        "comparison": comparison,
        "results": rows,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(comparison)
    print(f"Saved {len(rows)} rows to {output.relative_to(root)}")


if __name__ == "__main__":
    main()
