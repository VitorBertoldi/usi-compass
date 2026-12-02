"""Tests for the Neo4j graph and the seven queries.

They run against the real database, so first:
    docker compose up -d neo4j
    uv run python -m usi_compass.neo4j.load
    uv run pytest tests/test_neo4j.py

If Neo4j is not running, every test is skipped instead of failing.
"""

from collections.abc import Iterator

import pytest
from neo4j import GraphDatabase, Session
from neo4j.exceptions import ServiceUnavailable

from usi_compass.neo4j import queries
from usi_compass.neo4j.load import NODES, RELATIONSHIPS, read_rows

LANZA = "person:8b4717057b3c2d30a3b28425aa4e29d5"
ALIPPI = "person:e45d870d6c9d9871b8cf6493e73c0558"
SOFTWARE_INSTITUTE = "unit:414"
MOST_CITED_ARTICLE = "pub:35444"


@pytest.fixture(scope="module")
def session() -> Iterator[Session]:
    try:
        driver = GraphDatabase.driver(queries.NEO4J_URI, auth=None)
        driver.verify_connectivity()
    except ServiceUnavailable:
        pytest.skip("Neo4j is not running (docker compose up -d neo4j)")
    with driver, driver.session() as neo4j_session:
        yield neo4j_session


# ---------------------------------------------------------------- the load matches the files


@pytest.mark.parametrize(("label", "file"), NODES.items())
def test_every_row_becomes_a_node(session: Session, label: str, file: str) -> None:
    count = session.run(f"MATCH (n:{label}) RETURN count(n) AS n").single()["n"]
    assert count == len(read_rows(file))


@pytest.mark.parametrize("file", RELATIONSHIPS)
def test_every_row_becomes_a_relationship(session: Session, file: str) -> None:
    rel_type = file.removeprefix("rels_").upper()
    count = session.run(f"MATCH ()-[r:{rel_type}]->() RETURN count(r) AS n").single()["n"]
    assert count == len(read_rows(file)), "a relationship whose nodes were not found is silently skipped"


# ---------------------------------------------------------------- the queries


def test_n1_top_coauthors(session: Session) -> None:
    rows = queries.top_coauthors(session, LANZA, limit=5)
    assert rows[0]["name"] == "Marco Raglianti"
    assert rows[0]["shared_articles"] == 17
    assert LANZA not in {row["id"] for row in rows}, "a researcher is not their own co-author"
    assert [row["shared_articles"] for row in rows] == sorted((row["shared_articles"] for row in rows), reverse=True)


def test_n2_shortest_path(session: Session) -> None:
    path = queries.shortest_path(session, LANZA, ALIPPI)
    assert path is not None
    assert path["researchers"][0] == "Michele Lanza"
    assert path["researchers"][-1] == "Cesare Alippi"
    assert path["steps"] == 3
    assert len(path["via_articles"]) == path["steps"]


def test_n3_department_partners(session: Session) -> None:
    rows = queries.department_partners(session, SOFTWARE_INSTITUTE, limit=5)
    assert rows[0]["partner"] == "University of Namur"
    assert all(row["connected_by"] for row in rows), "every partner is reached through at least one SI researcher"


def test_n4_institute_pairs_are_counted_once(session: Session) -> None:
    rows = queries.institute_collaboration(session)
    pairs = [(row["institute_1"], row["institute_2"]) for row in rows]
    assert {"institute_1": "SYS", "institute_2": "CI", "joint_articles": 17} == rows[0]
    assert not any((b, a) in pairs for a, b in pairs), "A–B and B–A must not both appear"


def test_n5_citations(session: Session) -> None:
    result = queries.citations(session, MOST_CITED_ARTICLE)
    assert result is not None
    direct = [c for c in result["cited_by"] if c["distance"] == 1]
    assert len(direct) == 23
    assert len(result["cites"]) == 5


def test_n5_article_without_citations_still_returns_a_row(session: Session) -> None:
    uncited = session.run(
        "MATCH (a:Article) WHERE NOT ()-[:CITES]->(a) AND NOT (a)-[:CITES]->() RETURN a.id AS id LIMIT 1"
    ).single()["id"]
    result = queries.citations(session, uncited)
    assert result is not None
    assert result["cites"] == []
    assert result["cited_by"] == []


def test_n6_bridge_researchers(session: Session) -> None:
    rows = queries.bridge_researchers(session, limit=5)
    assert rows[0]["researcher"] == "Olaf Schenk"
    assert all(row["id"].startswith("person:") or row["id"].startswith("oa:") for row in rows)
    assert all(row["countries"] <= row["institutions"] for row in rows)


def test_n7_suggestions_never_coauthored(session: Session) -> None:
    rows = queries.collaborator_suggestions(session, LANZA, limit=10)
    coauthors = {row["id"] for row in queries.top_coauthors(session, LANZA, limit=1000)}
    assert rows, "Lanza should get suggestions"
    assert not coauthors & {row["id"] for row in rows}, "a suggestion must not be an existing co-author"
    assert all(row["shared_topics"] > 0 for row in rows)
