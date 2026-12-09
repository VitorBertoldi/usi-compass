"""S5: rank partner institutions by distinct collaborating USI researchers.

From the repository root:
    uv run --with pyspark==4.3.0 python scripts/spark/s5.py

Uses the same counting and ordering rules as MongoDB M6.
"""

import json
import os
from pathlib import Path

from dotenv import load_dotenv
from pymongo import MongoClient
from pyspark.sql import SparkSession, functions as F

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
    root = Path(__file__).resolve().parents[2]
    data_dir = root / "data/load/mongodb"
    spark = SparkSession.builder.master("local[2]").appName("USI Compass - S5").getOrCreate()
    try:
        tables = {}
        for name in ("articles", "partner_institutions"):
            path = str(root / "data/parquet/s5" / name)
            data = spark.read.json(str(data_dir / f"{name}.jsonl"))
            if name == "articles":
                data = data.select("id", "author_count", "partner_ids", "authors")
            else:
                data = data.select("id", "name", "country")
            data.write.mode("overwrite").parquet(path)
            tables[name] = spark.read.parquet(path)
        results = rank_partners(tables["articles"], tables["partner_institutions"])
        rows = [row.asDict() for row in results.collect()]
        results.show(20, truncate=False)
    finally:
        spark.stop()

    load_dotenv(root / ".env")
    uri = os.getenv("MONGODB_URI", "mongodb://127.0.0.1:27017")
    with MongoClient(uri, serverSelectionTimeoutMS=3000) as client:
        expected = m6_partner_ranking(get_db(client), limit=max(len(rows) + 1, 1))
    for row in expected:
        row["institution_id"] = row.pop("partner_id")
    if rows != expected:
        raise SystemExit("S5 differs from MongoDB M6; check that the same exports were loaded.")
    output = root / "results/spark/s5_partner_ranking.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({
        "analysis": "S5 partner institution ranking (MongoDB M6)",
        "comparison": f"matches MongoDB M6 ({len(rows)} rows identical)",
        "results": rows,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {len(rows)} matching rows to {output.relative_to(root)}")


if __name__ == "__main__":
    main()
