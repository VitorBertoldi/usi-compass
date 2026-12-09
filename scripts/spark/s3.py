"""S3: count publications by department, year and article type (Spark version of MongoDB M3).

From the repository root:
    uv run --with pyspark==4.3.0 python scripts/spark/s3.py
    (add --refresh to rebuild the Parquet snapshots)

Steps:
1. Read the MongoDB load files through their Parquet snapshots in data/parquet/mongodb/
   (built on the first run, rebuilt only when the load files change).
2. Give each article one row per distinct department (institute) it belongs to.
   Articles without a department drop out, as with $unwind in M3; the output reports
   how many articles that leaves (README shared rule 2).
3. Count the distinct articles of every (department, year, type) group. Articles without
   a year are kept as year null, like M3.
4. Add the department name and sort by department id, year (nulls first) and type.
5. Save the counts in results/spark/s3_publication_counts.json and, if MongoDB is loaded,
   compare them with M3. MongoDB is reached with the same settings as the loader
   (MONGODB_URI, MONGODB_DB in .env).
"""

import argparse
import json
import os
from itertools import zip_longest
from typing import Any

from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.errors import ServerSelectionTimeoutError
from pyspark.sql import DataFrame
from pyspark.sql import functions as F
from shared import PROJECT_ROOT, NotCompared, parquet_snapshot, start_spark

from usi_compass.mongodb.queries import get_db, m3_publication_counts

RESULT_FILE = PROJECT_ROOT / "results" / "spark" / "s3_publication_counts.json"
ARTICLE_COLUMNS = ["id", "year", "type", "institute_ids"]
DEPARTMENT_COLUMNS = ["id", "name"]

Row = dict[str, Any]


def publication_counts(articles: DataFrame, departments: DataFrame) -> DataFrame:
    """One row per department, year and article type, with the number of distinct articles."""
    # array_distinct matches M3's $setUnion. explode skips empty lists, like $unwind.
    by_department = articles.select(
        F.col("id").alias("article_id"),
        F.explode(F.array_distinct("institute_ids")).alias("department_id"),
        "year",
        "type",
    )
    counts = by_department.groupBy("department_id", "year", "type").agg(
        F.countDistinct("article_id").alias("articles")
    )
    department_names = departments.select(
        F.col("id").alias("department_id"), F.col("name").alias("department")
    )
    return (
        counts.join(department_names, "department_id", "left")
        .select("department_id", "department", "year", "type", "articles")
        # Ascending order puts null years first in Spark, as in MongoDB.
        .orderBy("department_id", "year", "type")
    )


def department_coverage(articles: DataFrame) -> dict[str, int]:
    """How many articles are linked to at least one department, i.e. are counted in the results."""
    counts = articles.agg(
        F.count("*").alias("all_articles"),
        F.count(F.when(F.size("institute_ids") > 0, True)).alias("with_department"),
    ).first()
    return {
        "all_articles": counts["all_articles"],
        "with_department": counts["with_department"],
        "without_department": counts["all_articles"] - counts["with_department"],
    }


def mongodb_m3() -> list[Row]:
    """M3 on the same data. Raises NotCompared if MongoDB is not running or not loaded."""
    load_dotenv(PROJECT_ROOT / ".env")
    uri = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
    try:
        with MongoClient(uri, serverSelectionTimeoutMS=3000) as client:
            db = get_db(client)
            if db.articles.estimated_document_count() == 0:
                raise NotCompared(
                    f"MongoDB database '{db.name}' has no articles "
                    "(run usi_compass.mongodb.loader)"
                )
            return m3_publication_counts(db)
    except ServerSelectionTimeoutError:
        raise NotCompared(f"MongoDB is not running at {uri}") from None


def compare(spark_rows: list[Row], m3_rows: list[Row]) -> str:
    """Both sides are sorted by department, year and type, so the rows can be compared in order."""
    if spark_rows == m3_rows:
        return f"matches MongoDB M3 ({len(spark_rows)} rows identical)"
    # Pad the shorter side with None so rows only one side has are reported too.
    differences = [
        (position, spark_row, m3_row)
        for position, (spark_row, m3_row) in enumerate(
            zip_longest(spark_rows, m3_rows), start=1
        )
        if spark_row != m3_row
    ]
    return (
        f"DIFFERS from MongoDB M3: {len(spark_rows)} vs {len(m3_rows)} rows, "
        f"differing positions: {len(differences)}, first (position, spark, m3) "
        f"{differences[:3]}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--refresh", action="store_true", help="rebuild the Parquet snapshots")
    args = parser.parse_args()

    spark = start_spark("USI Compass - S3")
    try:
        articles = parquet_snapshot(spark, "mongodb/articles", args.refresh).select(
            *ARTICLE_COLUMNS
        )
        departments = parquet_snapshot(spark, "mongodb/departments", args.refresh).select(
            *DEPARTMENT_COLUMNS
        )
        results = publication_counts(articles, departments)
        rows = [row.asDict() for row in results.collect()]
        coverage = department_coverage(articles)
    finally:
        spark.stop()

    try:
        comparison = compare(rows, mongodb_m3())
    except NotCompared as reason:
        comparison = f"not compared: {reason}"
    output = {
        "analysis": "S3 publication statistics (MongoDB M3)",
        "department_coverage": coverage,
        "comparison": comparison,
        "results": rows,
    }
    RESULT_FILE.parent.mkdir(parents=True, exist_ok=True)
    RESULT_FILE.write_text(
        json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"{len(rows)} department-year-type rows")
    print(
        f"{coverage['with_department']} of {coverage['all_articles']} articles "
        "are linked to a department"
    )
    print(comparison)
    print(f"Saved to {RESULT_FILE.relative_to(PROJECT_ROOT)}")


if __name__ == "__main__":
    main()
