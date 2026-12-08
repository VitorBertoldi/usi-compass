"""S2: count distinct publications co-authored across USI institutes.

Run from the repository root:
    uv run --with pyspark==4.3.0 python scripts/spark/s2.py

Validated against Neo4j N4 on the same snapshot:
9 institute pairs, led by SYS–CI (17) and IDSIA–SYS (8).
"""

from pathlib import Path
from tempfile import TemporaryDirectory

from pyspark.sql import SparkSession, functions as F

spark = (
    SparkSession.builder
    .master("local[2]")
    .appName("USI Compass - S2")
    .getOrCreate()
)

data_dir = Path("data/load/neo4j").resolve()

try:
    with TemporaryDirectory(prefix="usi-s2-") as temp_dir:
        tables = {}
        for name in ("nodes_departments", "rels_works_in", "rels_authored"):
            parquet_path = str(Path(temp_dir) / name)
            spark.read.json(str(data_dir / f"{name}.jsonl")).write.parquet(
                parquet_path
            )
            tables[name] = spark.read.parquet(parquet_path)

        institutes = (
            tables["nodes_departments"]
            .filter(F.col("type") == "institute")
            .select(F.col("id").alias("department_id"), "acronym")
        )

        affiliations = (
            tables["rels_authored"]
            .select("article_id", "researcher_id")
            .join(
                tables["rels_works_in"].select("researcher_id", "department_id"),
                "researcher_id",
            )
            .join(institutes, "department_id")
        )

        pairs = affiliations.alias("a").join(
            affiliations.alias("b"),
            (F.col("a.article_id") == F.col("b.article_id"))
            & (F.col("a.researcher_id") != F.col("b.researcher_id"))
            & (F.col("a.department_id") < F.col("b.department_id")),
        )

        results = (
            pairs.groupBy(
                F.col("a.acronym").alias("institute_1"),
                F.col("b.acronym").alias("institute_2"),
            )
            .agg(F.countDistinct("a.article_id").alias("joint_articles"))
            .orderBy(F.desc("joint_articles"), "institute_1", "institute_2")
        )
        results.show(50, truncate=False)
finally:
    spark.stop()

