"""The seven Neo4j queries (N1-N7) of the proposal, as reusable Python functions.

Each function takes an open session and returns plain dicts, so the Streamlit app can use them directly.
Running this module executes every query with an example input:
    uv run python -m usi_compass.neo4j.queries
"""

from typing import Any

from neo4j import GraphDatabase, Session

NEO4J_URI = "bolt://localhost:7687"
Row = dict[str, Any]

# N1. Co-authors of a researcher, ranked by shared articles.
TOP_COAUTHORS = """
MATCH (r:Researcher {id: $researcher_id})-[:AUTHORED]->(a:Article)<-[:AUTHORED]-(co:Researcher)
RETURN co.id AS id, co.full_name AS name, co.is_usi AS is_usi, count(DISTINCT a) AS shared_articles
ORDER BY shared_articles DESC, name, id
LIMIT $limit
"""

# N2. Shortest co-authorship chain: researcher -> article -> researcher -> ...
SHORTEST_PATH = """
MATCH (a:Researcher {id: $from_id}), (b:Researcher {id: $to_id})
MATCH p = shortestPath((a)-[:AUTHORED*..12]-(b))
RETURN [n IN nodes(p) WHERE n:Researcher | n.full_name] AS researchers,
       [n IN nodes(p) WHERE n:Article | n.title] AS via_articles,
       length(p) / 2 AS steps
"""

# N3. Partner institutions of a department, with the department's researchers who connect to them.
# The partner is found through the co-author's affiliation *on that same article* (aff.article_ids).
DEPARTMENT_PARTNERS = """
MATCH (d:Department {id: $department_id})<-[:WORKS_IN]-(r:Researcher)-[:AUTHORED]->(a:Article)
      <-[:AUTHORED]-(:Researcher)-[aff:AFFILIATED_WITH]->(p:PartnerInstitution)
WHERE a.id IN aff.article_ids
RETURN p.name AS partner, p.country AS country, count(DISTINCT a) AS articles,
       collect(DISTINCT r.full_name)[..5] AS connected_by
ORDER BY articles DESC, partner
LIMIT $limit
"""

# N4. Pairs of USI institutes that co-author articles.
INSTITUTE_COLLABORATION = """
MATCH (d1:Department {type: "institute"})<-[:WORKS_IN]-(:Researcher)-[:AUTHORED]->(a:Article)
      <-[:AUTHORED]-(:Researcher)-[:WORKS_IN]->(d2:Department {type: "institute"})
WHERE d1.id < d2.id
RETURN d1.acronym AS institute_1, d2.acronym AS institute_2, count(DISTINCT a) AS joint_articles
ORDER BY joint_articles DESC, institute_1, institute_2
"""

# N5. What an article cites, and who cites it directly (distance 1) or through one article (distance 2).
CITATIONS = """
MATCH (a:Article {id: $article_id})
OPTIONAL MATCH (a)-[:CITES]->(cited:Article)
WITH a, collect(DISTINCT cited.title) AS cites
OPTIONAL MATCH chain = (citing:Article)-[:CITES*1..2]->(a)
WITH a, cites, citing, min(length(chain)) AS distance
ORDER BY distance, citing.year DESC
RETURN a.title AS article, cites,
       [c IN collect({title: citing.title, year: citing.year, distance: distance}) WHERE c.title IS NOT NULL]
           AS cited_by
"""

# N6. USI researchers connecting USI to the most outside institutions.
# README rules: use the per-article is_usi, and skip consortium papers (more than 50 authors).
BRIDGE_RESEARCHERS = """
MATCH (r:Researcher)-[au:AUTHORED]->(a:Article)<-[:AUTHORED]-(:Researcher)
      -[aff:AFFILIATED_WITH]->(p:PartnerInstitution)
WHERE au.is_usi AND a.author_count <= 50 AND a.id IN aff.article_ids
RETURN r.id AS id, r.full_name AS researcher, count(DISTINCT p) AS institutions,
       count(DISTINCT p.country) AS countries
ORDER BY institutions DESC, researcher
LIMIT $limit
"""

# N7. USI researchers working on the same topics who never co-authored with this researcher.
COLLABORATOR_SUGGESTIONS = """
MATCH (r:Researcher {id: $researcher_id})-[:AUTHORED]->(:Article)-[:ABOUT]->(t:Topic)
      <-[:ABOUT]-(:Article)<-[:AUTHORED]-(c:Researcher)
WHERE c <> r AND c.has_usi_profile AND NOT (r)-[:AUTHORED]->(:Article)<-[:AUTHORED]-(c)
RETURN c.id AS id, c.full_name AS suggestion, count(DISTINCT t) AS shared_topics,
       collect(DISTINCT t.name)[..5] AS topics
ORDER BY shared_topics DESC, suggestion
LIMIT $limit
"""


def top_coauthors(session: Session, researcher_id: str, limit: int = 10) -> list[Row]:
    return session.run(TOP_COAUTHORS, researcher_id=researcher_id, limit=limit).data()


def shortest_path(session: Session, from_id: str, to_id: str) -> Row | None:
    return session.run(SHORTEST_PATH, from_id=from_id, to_id=to_id).single(strict=False)


def department_partners(session: Session, department_id: str, limit: int = 10) -> list[Row]:
    return session.run(DEPARTMENT_PARTNERS, department_id=department_id, limit=limit).data()


def institute_collaboration(session: Session) -> list[Row]:
    return session.run(INSTITUTE_COLLABORATION).data()


def citations(session: Session, article_id: str) -> Row | None:
    record = session.run(CITATIONS, article_id=article_id).single(strict=False)
    return record.data() if record else None


def bridge_researchers(session: Session, limit: int = 10) -> list[Row]:
    return session.run(BRIDGE_RESEARCHERS, limit=limit).data()


def collaborator_suggestions(session: Session, researcher_id: str, limit: int = 10) -> list[Row]:
    return session.run(COLLABORATOR_SUGGESTIONS, researcher_id=researcher_id, limit=limit).data()


def main() -> None:
    """Run every query with an example input (the "example inputs, reproducible results" deliverable)."""
    lanza, alippi = "person:8b4717057b3c2d30a3b28425aa4e29d5", "person:e45d870d6c9d9871b8cf6493e73c0558"
    software_institute, most_cited_article = "unit:414", "pub:35444"
    with GraphDatabase.driver(NEO4J_URI, auth=None) as driver, driver.session() as session:
        examples: dict[str, Any] = {
            "N1 top co-authors of Michele Lanza": top_coauthors(session, lanza, 5),
            "N2 shortest path Lanza -> Alippi": dict(shortest_path(session, lanza, alippi) or {}),
            "N3 partners of the Software Institute": department_partners(session, software_institute, 5),
            "N4 institute collaboration": institute_collaboration(session)[:5],
            "N5 citations of pub:35444": citations(session, most_cited_article),
            "N6 bridge researchers": bridge_researchers(session, 5),
            "N7 suggestions for Michele Lanza": collaborator_suggestions(session, lanza, 5),
        }
    for title, result in examples.items():
        print(f"\n== {title}")
        rows = result if isinstance(result, list) else [result]
        for row in rows:
            print(f"  {row}"[:300])


if __name__ == "__main__":
    main()
