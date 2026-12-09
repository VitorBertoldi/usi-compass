"""S4: measure observed external collaboration by department and year.

From the repository root:
    uv run --with pyspark==4.3.0 python scripts/spark/s4.py
    (add --refresh to rebuild the Parquet snapshots)

The JSON rows use the same fields and counting rules as MongoDB M5.
The inputs are read through their Parquet snapshots in data/parquet/mongodb/ (built on
the first run, rebuilt only when the load files change). The result is saved in
results/spark/s4_external_collaboration.json and, if MongoDB is loaded, compared with M5.
MongoDB is reached with the same settings as the loader (MONGODB_URI, MONGODB_DB in .env).
"""

import argparse
import json
import os
from typing import Any

from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.errors import ServerSelectionTimeoutError
from pyspark.sql import Column, DataFrame
from pyspark.sql import functions as F
from shared import PROJECT_ROOT, NotCompared, parquet_snapshot, start_spark

from usi_compass.mongodb.queries import get_db, m5_external_collaboration

RESULT_FILE = PROJECT_ROOT / "results" / "spark" / "s4_external_collaboration.json"
ARTICLE_COLUMNS = [
    "id", "year", "institute_ids", "has_openalex", "partner_ids", "partner_countries", "authors",
]
DEPARTMENT_COLUMNS = ["id", "name"]


def external_collaboration(articles: DataFrame, departments: DataFrame) -> DataFrame:
    """Return one row of collaboration counts and percentages per department and year."""
    # A missing OpenAlex match leaves the collaboration status unknown.
    all_authors_usi = (F.size("authors") > 0) & F.forall(
        "authors", lambda author: author.is_usi
    )
    status = (
        F.when(~F.col("has_openalex").eqNullSafe(True), "unknown")
        .when(F.size("partner_ids") > 0, "external")
        .when(all_authors_usi, "no_external")
        .otherwise("unknown")
    )
    foreign_partner = F.exists(
        "partner_countries", lambda country: country.isNotNull() & (country != "CH")
    )

    article_id = F.col("article_id")
    article_status = F.col("status")

    # Count each article once within every department it belongs to.
    by_department = (
        articles.filter(F.col("year").isNotNull())
        .select(
            F.col("id").alias("article_id"),
            F.explode(F.array_distinct("institute_ids")).alias("department_id"),
            "year",
            status.alias("status"),
            foreign_partner.alias("foreign_partner"),
        )
        .groupBy("department_id", "year")
        .agg(
            F.countDistinct(article_id).alias("articles"),
            F.countDistinct(F.when(article_status == "external", article_id)).alias(
                "external"
            ),
            F.countDistinct(
                F.when(
                    (article_status == "external") & F.col("foreign_partner"),
                    article_id,
                )
            ).alias("international"),
            F.countDistinct(F.when(article_status == "no_external", article_id)).alias(
                "no_external"
            ),
            F.countDistinct(F.when(article_status == "unknown", article_id)).alias(
                "unknown"
            ),
        )
    )

    def percent(part: Column) -> Column:
        # Include unknown cases in the denominator and use MongoDB's half-even rounding.
        total = F.col("articles")
        return F.when(total > 0, F.bround((part / total) * 100, 1))

    department_names = departments.select(
        F.col("id").alias("department_id"), F.col("name").alias("department")
    )
    return (
        by_department.join(department_names, "department_id", "left")
        .select(
            "department_id",
            "department",
            "year",
            "articles",
            "external",
            percent(F.col("external")).alias("observed_external_share_pct"),
            "international",
            percent(F.col("international")).alias("observed_international_share_pct"),
            "no_external",
            "unknown",
            percent(F.col("articles") - F.col("unknown")).alias(
                "affiliation_coverage_pct"
            ),
        )
        .orderBy("department_id", "year")
    )


def mongodb_m5() -> list[dict[str, Any]]:
    """M5 on the same data. Raises NotCompared if MongoDB is not running or not loaded."""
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
            return m5_external_collaboration(db)
    except ServerSelectionTimeoutError:
        raise NotCompared(f"MongoDB is not running at {uri}") from None


def compare(spark_rows: list[dict[str, Any]], m5_rows: list[dict[str, Any]]) -> str:
    """Both sides are sorted by department and year, so the rows can be compared in order."""
    if spark_rows == m5_rows:
        return f"matches MongoDB M5 ({len(spark_rows)} rows identical)"
    differences = [
        (spark_row, m5_row)
        for spark_row, m5_row in zip(spark_rows, m5_rows)
        if spark_row != m5_row
    ]
    return (
        f"DIFFERS from MongoDB M5: {len(spark_rows)} vs {len(m5_rows)} rows, "
        f"first differences {differences[:3]}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--refresh", action="store_true", help="rebuild the Parquet snapshots")
    args = parser.parse_args()

    spark = start_spark("USI Compass - S4")
    try:
        articles = parquet_snapshot(spark, "mongodb/articles", args.refresh).select(
            *ARTICLE_COLUMNS
        )
        departments = parquet_snapshot(spark, "mongodb/departments", args.refresh).select(
            *DEPARTMENT_COLUMNS
        )
        results = external_collaboration(articles, departments)
        rows = [row.asDict() for row in results.collect()]
    finally:
        spark.stop()

    try:
        comparison = compare(rows, mongodb_m5())
    except NotCompared as reason:
        comparison = f"not compared: {reason}"
    output = {
        "analysis": "S4 external collaboration (MongoDB M5)",
        "comparison": comparison,
        "results": rows,
    }
    RESULT_FILE.parent.mkdir(parents=True, exist_ok=True)
    RESULT_FILE.write_text(
        json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"{len(rows)} department-year rows")
    print(comparison)
    print(f"Saved to {RESULT_FILE.relative_to(PROJECT_ROOT)}")


if __name__ == "__main__":
    main()
