"""S4: measure observed external collaboration by department and year.

From the repository root:
    uv run --with pyspark==4.3.0 python scripts/spark/s4.py

The JSON rows use the same fields and counting rules as MongoDB M5.
The inputs are kept as Parquet snapshots in data/parquet/; the result is saved in
results/spark/s4_external_collaboration.json and, if MongoDB is running, compared with M5.
"""

import json
from pathlib import Path
from typing import Any

from pymongo import MongoClient
from pymongo.errors import ServerSelectionTimeoutError
from pyspark.sql import Column, DataFrame, SparkSession
from pyspark.sql import functions as F

from usi_compass.mongodb.queries import m5_external_collaboration

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data" / "load" / "mongodb"
PARQUET_DIR = PROJECT_ROOT / "data" / "parquet"
RESULT_FILE = PROJECT_ROOT / "results" / "spark" / "s4_external_collaboration.json"
ARTICLE_SCHEMA = (
    "id STRING, year INT, institute_ids ARRAY<STRING>, has_openalex BOOLEAN, "
    "partner_ids ARRAY<STRING>, partner_countries ARRAY<STRING>, "
    "authors ARRAY<STRUCT<is_usi: BOOLEAN>>"
)
DEPARTMENT_SCHEMA = "id STRING, name STRING"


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


def mongodb_m5() -> list[dict[str, Any]] | None:
    """M5 on the same data, or None if MongoDB is not running."""
    try:
        with MongoClient(serverSelectionTimeoutMS=3000) as client:
            return m5_external_collaboration(client["usi_compass"])
    except ServerSelectionTimeoutError:
        return None


def compare(spark_rows: list[dict[str, Any]], m5_rows: list[dict[str, Any]] | None) -> str:
    """Both sides are sorted by department and year, so the rows can be compared in order."""
    if m5_rows is None:
        return "not compared: MongoDB is not running"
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
    spark = (
        SparkSession.builder.master("local[2]")
        .appName("USI Compass - S4")
        # Local run: bind to localhost so Spark starts on any network setup.
        .config("spark.driver.bindAddress", "127.0.0.1")
        .config("spark.driver.host", "127.0.0.1")
        .getOrCreate()
    )
    try:
        tables = {}
        for name, schema in (
            ("articles", ARTICLE_SCHEMA),
            ("departments", DEPARTMENT_SCHEMA),
        ):
            snapshot = str(PARQUET_DIR / name)
            source = str(DATA_DIR / f"{name}.jsonl")
            spark.read.schema(schema).json(source).write.mode("overwrite").parquet(snapshot)
            tables[name] = spark.read.parquet(snapshot)

        results = external_collaboration(tables["articles"], tables["departments"])
        rows = [row.asDict() for row in results.collect()]
    finally:
        spark.stop()

    comparison = compare(rows, mongodb_m5())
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
