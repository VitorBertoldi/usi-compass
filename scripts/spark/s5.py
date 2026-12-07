"""S5: rank partner institutions by distinct collaborating USI researchers.

From the repository root:
    uv run --with pyspark==4.3.0 python scripts/spark/s5.py

Uses the MongoDB exports; comparing against live M6 is a separate check.
"""

from pathlib import Path
from tempfile import TemporaryDirectory

from pyspark.sql import SparkSession, functions as F


def rank_partners(articles, institutions):
    collaborations = (
        articles.filter(F.col("has_openalex") & (F.col("author_count") <= 50))
        .select(
            "partner_ids",
            F.explode(F.filter("authors", lambda author: author.is_usi)).alias("author"),
        )
        .select(
            F.col("author.researcher_id").alias("researcher_id"),
            F.explode("partner_ids").alias("institution_id"),
        )
        .filter(F.col("researcher_id").isNotNull())
    )
    return (
        collaborations.groupBy("institution_id")
        .agg(F.countDistinct("researcher_id").alias("usi_researchers"))
        .join(
            institutions.select(F.col("id").alias("institution_id"), "name", "country"),
            "institution_id",
            "left",
        )
        .select("institution_id", "name", "country", "usi_researchers")
        .orderBy(F.desc("usi_researchers"), "name", "institution_id")
    )


def main():
    data_dir = Path(__file__).resolve().parents[2] / "data" / "load" / "mongodb"
    spark = SparkSession.builder.master("local[2]").appName("USI Compass - S5").getOrCreate()
    try:
        with TemporaryDirectory(prefix="usi-s5-") as temp_dir:
            tables = {}
            for name in ("articles", "partner_institutions"):
                path = str(Path(temp_dir) / name)
                spark.read.json(str(data_dir / f"{name}.jsonl")).write.parquet(path)
                tables[name] = spark.read.parquet(path)
            rank_partners(tables["articles"], tables["partner_institutions"]).show(20, truncate=False)
    finally:
        spark.stop()


if __name__ == "__main__":
    main()
