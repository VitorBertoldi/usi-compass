"""Create the Neo4j graph from data/load/neo4j/. Usage: uv run python -m usi_compass.neo4j.load"""

import json
from collections.abc import Iterator
from pathlib import Path

from neo4j import GraphDatabase

LOAD_DIR = Path(__file__).resolve().parents[3] / "data" / "load" / "neo4j"
NODES = {
    "Department": "nodes_departments",
    "Researcher": "nodes_researchers",
    "Article": "nodes_articles",
    "PartnerInstitution": "nodes_partner_institutions",
    "Topic": "nodes_topics",
}
RELATIONSHIPS = {
    "rels_contains": "MATCH (f:Department {id: row.department_id}), (i:Department {id: row.institute_id}) "
    "MERGE (f)-[:CONTAINS]->(i)",
    "rels_works_in": "MATCH (r:Researcher {id: row.researcher_id}), (d:Department {id: row.department_id}) "
    "MERGE (r)-[w:WORKS_IN]->(d) SET w.title = row.title",
    "rels_authored": "MATCH (r:Researcher {id: row.researcher_id}), (a:Article {id: row.article_id}) "
    "MERGE (r)-[x:AUTHORED]->(a) "
    "SET x.position = row.position, x.is_usi = row.is_usi, x.partner_ids = row.partner_ids",
    "rels_affiliated_with": "MATCH (r:Researcher {id: row.researcher_id}), (p:PartnerInstitution {id: row.institution_id}) "
    "MERGE (r)-[x:AFFILIATED_WITH]->(p) "
    "SET x.article_ids = row.article_ids, x.article_count = row.article_count",
    "rels_cites": "MATCH (a:Article {id: row.citing_pub_id}), (b:Article {id: row.cited_pub_id}) MERGE (a)-[:CITES]->(b)",
    "rels_about": "MATCH (a:Article {id: row.article_id}), (t:Topic {id: row.topic_id}) "
    "MERGE (a)-[x:ABOUT]->(t) SET x.score = row.score",
}


def read_rows(name: str) -> list[dict]:
    with (LOAD_DIR / f"{name}.jsonl").open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


def batches(rows: list[dict], size: int = 1000) -> Iterator[list[dict]]:
    for start in range(0, len(rows), size):
        yield rows[start : start + size]


def main() -> None:
    with (
        GraphDatabase.driver("bolt://localhost:7687", auth=None) as driver,
        driver.session() as session,
    ):
        # Start clean, so the script can be re-run.
        session.run("MATCH (n) DETACH DELETE n")
        for label in NODES:
            session.run(
                f"CREATE CONSTRAINT {label.lower()}_id IF NOT EXISTS FOR (n:{label}) REQUIRE n.id IS UNIQUE"
            )
        for label, file in NODES.items():
            for batch in batches(read_rows(file)):
                session.run(f"UNWIND $rows AS row MERGE (n:{label} {{id: row.id}}) SET n += row", rows=batch)
        for file, cypher in RELATIONSHIPS.items():
            for batch in batches(read_rows(file)):
                session.run(f"UNWIND $rows AS row {cypher}", rows=batch)


if __name__ == "__main__":
    main()
