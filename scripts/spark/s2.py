"""S2: count distinct publications co-authored across USI institutes.

Run from the repository root:
    uv run --with pyspark==4.3.0 python scripts/spark/s2.py

Validated against Neo4j N4 on the same snapshot:
9 institute pairs, led by SYS–CI (17) and IDSIA–SYS (8).
"""

import json
from pathlib import Path

from neo4j import GraphDatabase
from pyspark.sql import SparkSession, functions as F

from usi_compass.neo4j.queries import NEO4J_URI, institute_collaboration

spark = (
    SparkSession.builder
    .master("local[2]")
    .appName("USI Compass - S2")
    .getOrCreate()
)

root = Path(__file__).resolve().parents[2]
data_dir = root / "data/load/neo4j"

try:
    tables = {}
    for name in ("nodes_departments", "rels_works_in", "rels_authored"):
        parquet_path = str(root / "data/parquet/s2" / name)
        spark.read.json(str(data_dir / f"{name}.jsonl")).write.mode("overwrite").parquet(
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
    rows = [row.asDict() for row in results.collect()]
    results.show(50, truncate=False)
finally:
    spark.stop()


with GraphDatabase.driver(NEO4J_URI, auth=None) as driver, driver.session() as session:
    expected = institute_collaboration(session)
if rows != expected:
    raise SystemExit("S2 differs from Neo4j N4; check that the same exports were loaded.")
output = root / "results/spark/s2_institute_collaboration.json"
output.parent.mkdir(parents=True, exist_ok=True)
output.write_text(json.dumps({
    "analysis": "S2 institute collaboration (Neo4j N4)",
    "comparison": f"matches Neo4j N4 ({len(rows)} rows identical)",
    "results": rows,
}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"Saved {len(rows)} matching rows to {output.relative_to(root)}")
