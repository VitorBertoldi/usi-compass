"""S1: co-author network, then rank one researcher's co-authors (Spark version of Neo4j N1).

From the repository root:
    uv run --with pyspark==4.3.0 python scripts/spark/s1.py
    uv run --with pyspark==4.3.0 python scripts/spark/s1.py --researcher-id person:... --limit 5
    (add --refresh to rebuild the Parquet snapshots)

Steps:
1. Read the Neo4j load files through their Parquet snapshots in data/parquet/neo4j/
   (built on the first run, rebuilt only when the load files change).
2. Count shared articles for every pair of researchers (the whole co-author network).
3. Keep the pairs of the selected researcher and rank the co-authors like N1:
   most shared articles first, then by name, then by id.
4. Save the ranking in results/spark/s1_top_coauthors.json and, if Neo4j is running,
   compare it with N1 on the same researcher and limit.
"""

import argparse
import json
from typing import Any

from neo4j import GraphDatabase
from neo4j.exceptions import ServiceUnavailable
from pyspark.sql import DataFrame
from pyspark.sql import functions as F
from shared import PROJECT_ROOT, NotCompared, parquet_snapshot, start_spark

from usi_compass.neo4j.queries import NEO4J_URI
from usi_compass.neo4j.queries import top_coauthors as n1

RESULT_FILE = PROJECT_ROOT / "results" / "spark" / "s1_top_coauthors.json"

# Same example as N1 in usi_compass.neo4j.queries.
MICHELE_LANZA = "person:8b4717057b3c2d30a3b28425aa4e29d5"

Row = dict[str, Any]


def coauthor_network(authored: DataFrame) -> DataFrame:
    """One row per pair of researchers who wrote at least one article together.

    Each pair appears once, with researcher_1 < researcher_2. Authors without a
    researcher id cannot be linked (they are not nodes in Neo4j either).
    """
    authors = authored.filter(F.col("researcher_id").isNotNull()).distinct()
    left, right = authors.alias("left"), authors.alias("right")
    return (
        left.join(
            right,
            (F.col("left.article_id") == F.col("right.article_id"))
            & (F.col("left.researcher_id") < F.col("right.researcher_id")),
        )
        .groupBy(
            F.col("left.researcher_id").alias("researcher_1"),
            F.col("right.researcher_id").alias("researcher_2"),
        )
        .agg(F.countDistinct("left.article_id").alias("shared_articles"))
    )


def top_coauthors(
    network: DataFrame, researchers: DataFrame, researcher_id: str, limit: int
) -> DataFrame:
    """The researcher's co-authors, ranked by shared articles (same columns and order as N1)."""
    pairs = network.filter(
        (F.col("researcher_1") == researcher_id) | (F.col("researcher_2") == researcher_id)
    )
    coauthors = pairs.select(
        F.when(F.col("researcher_1") == researcher_id, F.col("researcher_2"))
        .otherwise(F.col("researcher_1"))
        .alias("id"),
        "shared_articles",
    )
    profiles = researchers.select(
        "id", F.col("full_name").alias("name"), "is_usi"
    )
    return (
        coauthors.join(profiles, "id", "left")
        .select("id", "name", "is_usi", "shared_articles")
        .orderBy(
            F.desc("shared_articles"), F.asc_nulls_last("name"), F.asc("id")
        )
        .limit(limit)
    )


def neo4j_n1(researcher_id: str, limit: int) -> list[Row]:
    """N1 on the same input. Raises NotCompared if Neo4j is not running or not loaded."""
    try:
        with GraphDatabase.driver(NEO4J_URI, auth=None) as driver, driver.session() as session:
            if session.run("MATCH (r:Researcher) RETURN count(r) AS n").single()["n"] == 0:
                raise NotCompared("Neo4j has no researchers loaded (run usi_compass.neo4j.load)")
            return n1(session, researcher_id, limit)
    except ServiceUnavailable:
        raise NotCompared("Neo4j is not running") from None


def compare(spark_rows: list[Row], neo4j_rows: list[Row]) -> str:
    if spark_rows == neo4j_rows:
        return f"matches Neo4j N1 ({len(spark_rows)} rows identical)"
    differences = [
        (position, spark_row, neo4j_row)
        for position, (spark_row, neo4j_row) in enumerate(zip(spark_rows, neo4j_rows), start=1)
        if spark_row != neo4j_row
    ]
    return (
        f"DIFFERS from Neo4j N1: {len(spark_rows)} vs {len(neo4j_rows)} rows, "
        f"first differences {differences[:3]}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--researcher-id", default=MICHELE_LANZA)
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--refresh", action="store_true", help="rebuild the Parquet snapshots")
    args = parser.parse_args()

    spark = start_spark("USI Compass - S1")
    try:
        authored = parquet_snapshot(spark, "neo4j/rels_authored", args.refresh).select(
            "researcher_id", "article_id"
        )
        researchers = parquet_snapshot(spark, "neo4j/nodes_researchers", args.refresh).select(
            "id", "full_name", "is_usi"
        )
        network = coauthor_network(authored).cache()
        ranking = top_coauthors(network, researchers, args.researcher_id, args.limit)
        rows = [row.asDict() for row in ranking.collect()]
        network_size = network.count()
    finally:
        spark.stop()

    try:
        comparison = compare(rows, neo4j_n1(args.researcher_id, args.limit))
    except NotCompared as reason:
        comparison = f"not compared: {reason}"
    output = {
        "analysis": "S1 co-author network (Neo4j N1)",
        "parameters": {"researcher_id": args.researcher_id, "limit": args.limit},
        "coauthor_pairs_in_network": network_size,
        "comparison": comparison,
        "results": rows,
    }
    RESULT_FILE.parent.mkdir(parents=True, exist_ok=True)
    RESULT_FILE.write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"Co-author pairs in the network: {network_size}")
    for position, row in enumerate(rows, start=1):
        print(f"{position:>3}. {row['shared_articles']:>3}  {row['name']}  ({row['id']})")
    print(comparison)
    print(f"Saved to {RESULT_FILE.relative_to(PROJECT_ROOT)}")


if __name__ == "__main__":
    main()
