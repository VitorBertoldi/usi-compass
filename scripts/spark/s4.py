"""S4: measure observed external collaboration by department and year.

From the repository root:
    uv run --with pyspark==4.3.0 python scripts/spark/s4.py

The JSON rows use the same fields and counting rules as MongoDB M5.
"""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from pyspark.sql import Column, DataFrame, SparkSession
from pyspark.sql import functions as F

DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "load" / "mongodb"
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


def main() -> None:
    spark = (
        SparkSession.builder.master("local[2]")
        .appName("USI Compass - S4")
        .getOrCreate()
    )
    try:
        with TemporaryDirectory(prefix="usi-s4-") as temp_dir:
            tables = {}
            for name, schema in (
                ("articles", ARTICLE_SCHEMA),
                ("departments", DEPARTMENT_SCHEMA),
            ):
                parquet_path = str(Path(temp_dir) / name)
                source = str(DATA_DIR / f"{name}.jsonl")
                spark.read.schema(schema).json(source).write.parquet(parquet_path)
                tables[name] = spark.read.parquet(parquet_path)

            results = external_collaboration(tables["articles"], tables["departments"])
            print(
                json.dumps(
                    [row.asDict() for row in results.collect()],
                    ensure_ascii=False,
                    indent=2,
                )
            )
    finally:
        spark.stop()


if __name__ == "__main__":
    main()
