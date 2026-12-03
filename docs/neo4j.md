# Neo4j: the collaboration graph

Neo4j stores **who works with whom**: researchers, the articles they write, the institutions they write them with,
and how articles cite each other. Questions about connections (paths, neighbours, "never worked together")
are natural in a graph and awkward in tables, so they are Neo4j's part of the project.

## Running it

```sh
docker compose up -d neo4j                    # browser: http://localhost:7474 (no authentication)
uv run python -m usi_compass.neo4j.load       # build the graph from data/load/neo4j/ (~2 s, re-runnable)
uv run python -m usi_compass.neo4j.queries    # run N1–N7 with example inputs
uv run pytest tests/test_neo4j.py             # 19 tests: load counts + query results
```

| File | Role |
| --- | --- |
| `src/usi_compass/neo4j/load.py` | Database creation script: constraints, nodes, relationships |
| `src/usi_compass/neo4j/queries.py` | The 7 queries as Python functions (reused by the Streamlit app) |
| `tests/test_neo4j.py` | Checks that the graph matches the files and that every query answers correctly |

## The graph model

```mermaid
graph LR
    F[Department<br/>faculty] -- CONTAINS --> I[Department<br/>institute]
    R[Researcher] -- WORKS_IN --> I
    R -- "AUTHORED<br/>{position, is_usi, partner_ids}" --> A[Article]
    R -- "AFFILIATED_WITH<br/>{article_ids}" --> P[PartnerInstitution]
    A -- CITES --> A
    A -- "ABOUT {score}" --> T[Topic]
```

| Node | Count | Main properties |
| --- | --- | --- |
| `Department` | 8 | `id, name, acronym, type` (`faculty` or `institute`) |
| `Researcher` | 2,168 | `id, full_name, is_usi, has_usi_profile, role, country, orcid` |
| `Article` | 1,275 | `id, title, year, type, venue, doi, cited_by_count, author_count, has_openalex` |
| `PartnerInstitution` | 500 | `id, name, country, type, is_international` |
| `Topic` | 445 | `id, name, subfield, field` |

| Relationship | Count | Meaning |
| --- | --- | --- |
| `CONTAINS` | 7 | The faculty contains its institutes |
| `WORKS_IN` | 361 | A USI researcher has a role in a department (`title`) |
| `AUTHORED` | 4,971 | A researcher wrote an article, at `position`, with their affiliation **on that article** |
| `AFFILIATED_WITH` | 1,851 | A researcher appeared with an institution, on the articles listed in `article_ids` |
| `CITES` | 1,277 | An article cites another article of our dataset |
| `ABOUT` | 3,060 | An article is about a topic (`score` = OpenAlex confidence) |

Researchers are both USI people (`person:…`, 262 with a USI profile) and co-authors from outside (`oa:…`,
identified by their OpenAlex author ID). 141 USI profiles have no articles (mostly PhD students): they are
nodes without `AUTHORED` edges.

### Design decisions

- **Affiliations belong to the authorship, not to the person.** People change institution, and some sign
  with two. So USI-or-not (`is_usi`) and the institutions (`partner_ids`) are stored on each `AUTHORED`
  relationship. `AFFILIATED_WITH` keeps the `article_ids` it was seen on, so a query can require
  "affiliated with P *on this article*" (`a.id IN aff.article_ids`).
- **Unique IDs everywhere.** One uniqueness constraint per label. It forbids duplicates and indexes `id`,
  which every relationship lookup uses. The IDs are the same as in MongoDB and Elasticsearch, so the app can
  move between databases.
- **Re-runnable loader.** It deletes everything, then rebuilds with `MERGE` (never `CREATE`), sending rows in
  batches of 1,000 as query parameters (`UNWIND $rows`).

## The seven queries

Each query shows a different graph technique. Results below come from
`uv run python -m usi_compass.neo4j.queries`.

### N1: Who are a researcher's closest co-authors?

*Pattern matching + aggregation.* Two researchers are co-authors when they `AUTHORED` the same article.

```cypher
MATCH (r:Researcher {id: $researcher_id})-[:AUTHORED]->(a:Article)<-[:AUTHORED]-(co:Researcher)
RETURN co.full_name AS name, co.is_usi AS is_usi, count(DISTINCT a) AS shared_articles
ORDER BY shared_articles DESC LIMIT $limit
```

Input: Michele Lanza

| name | is_usi | shared_articles |
| --- | --- | --- |
| Marco Raglianti | true | 17 |
| Csaba Nagy | true | 14 |
| Anthony Cleve | false | 8 |
| Roberto Minelli | true | 8 |
| Gabriele Bavota | true | 7 |

### N2: How are two researchers connected?

*Shortest path.* Each co-author step is two hops (researcher → article → researcher).

```cypher
MATCH (a:Researcher {id: $from_id}), (b:Researcher {id: $to_id})
MATCH p = shortestPath((a)-[:AUTHORED*..12]-(b))
RETURN [n IN nodes(p) WHERE n:Researcher | n.full_name] AS researchers, length(p) / 2 AS steps
```

Input: Michele Lanza → Cesare Alippi. Result: **3 steps**, Lanza → Marco D'Ambros → Mauro Prevostini → Alippi.
Several paths of the same length can exist; Neo4j returns one.

### N3: Which outside institutions does a department work with, and through whom?

*Multi-hop traversal with a per-article condition.* Department → its researchers → their articles → co-authors
→ the co-authors' institutions on **that** article.

```cypher
MATCH (d:Department {id: $department_id})<-[:WORKS_IN]-(r:Researcher)-[:AUTHORED]->(a:Article)
      <-[:AUTHORED]-(:Researcher)-[aff:AFFILIATED_WITH]->(p:PartnerInstitution)
WHERE a.id IN aff.article_ids
RETURN p.name AS partner, p.country AS country, count(DISTINCT a) AS articles,
       collect(DISTINCT r.full_name)[..5] AS connected_by
ORDER BY articles DESC LIMIT $limit
```

Input: Software Institute (SI)

| partner | country | articles | connected_by |
| --- | --- | --- | --- |
| University of Namur | BE | 8 | Marco Raglianti, Michele Lanza |
| IT University of Copenhagen | DK | 5 | Michele Lanza |
| Kyushu University | JP | 3 | Hassan Atwi, Michele Lanza, Gabriele Bavota |
| Universidad de Los Andes | CO | 3 | Michele Lanza, Gabriele Bavota |

### N4: Which USI institutes publish together?

*Symmetric pattern.* `d1.id < d2.id` keeps each pair once (SYS–CI, not also CI–SYS).

```cypher
MATCH (d1:Department {type: "institute"})<-[:WORKS_IN]-(:Researcher)-[:AUTHORED]->(a:Article)
      <-[:AUTHORED]-(:Researcher)-[:WORKS_IN]->(d2:Department {type: "institute"})
WHERE d1.id < d2.id
RETURN d1.acronym AS institute_1, d2.acronym AS institute_2, count(DISTINCT a) AS joint_articles
ORDER BY joint_articles DESC
```

| institute_1 | institute_2 | joint_articles |
| --- | --- | --- |
| SYS | CI | 17 |
| IDSIA | SYS | 8 |
| CCMC | IRSOL | 4 |
| IDSIA | CCMC | 3 |

### N5: What does an article cite, and who builds on it?

*Variable-length paths.* `CITES*1..2` follows citations one or two levels deep; `OPTIONAL MATCH` still returns
a row for articles without citations.

```cypher
MATCH (a:Article {id: $article_id})
OPTIONAL MATCH (a)-[:CITES]->(cited:Article)
WITH a, collect(DISTINCT cited.title) AS cites
OPTIONAL MATCH chain = (citing:Article)-[:CITES*1..2]->(a)
RETURN a.title, cites, collect({title: citing.title, distance: length(chain)}) AS cited_by
```

Input: *OpenSMT2: An SMT Solver for Multi-core and Cloud Computing* (the most cited article inside our dataset).
Result: it cites 5 of our articles; **23** cite it directly and 3 more through one intermediate article.

### N6: Which USI researchers connect USI to the most outside institutions?

*Filtering on relationship properties.* USI status is read from the authorship (`au.is_usi`), and papers with
more than 50 authors are skipped, so a few consortium papers do not dominate.

```cypher
MATCH (r:Researcher)-[au:AUTHORED]->(a:Article)<-[:AUTHORED]-(:Researcher)
      -[aff:AFFILIATED_WITH]->(p:PartnerInstitution)
WHERE au.is_usi AND a.author_count <= 50 AND a.id IN aff.article_ids
RETURN r.full_name AS researcher, count(DISTINCT p) AS institutions, count(DISTINCT p.country) AS countries
ORDER BY institutions DESC LIMIT $limit
```

| researcher | institutions | countries |
| --- | --- | --- |
| Olaf Schenk | 66 | 18 |
| Francesco Regazzoni | 53 | 17 |
| Christian Monstein | 50 | 18 |
| Rolf Krause | 48 | 12 |
| Luca Belluzzi | 39 | 13 |

### N7: Who should a researcher collaborate with?

*Negative pattern (recommendation).* USI researchers who share topics with the input researcher **but never
co-authored** with them.

```cypher
MATCH (r:Researcher {id: $researcher_id})-[:AUTHORED]->(:Article)-[:ABOUT]->(t:Topic)
      <-[:ABOUT]-(:Article)<-[:AUTHORED]-(c:Researcher)
WHERE c <> r AND c.has_usi_profile AND NOT (r)-[:AUTHORED]->(:Article)<-[:AUTHORED]-(c)
RETURN c.full_name AS suggestion, count(DISTINCT t) AS shared_topics, collect(DISTINCT t.name)[..5] AS topics
ORDER BY shared_topics DESC LIMIT $limit
```

Input: Michele Lanza

| suggestion | shared_topics | example topics |
| --- | --- | --- |
| Mauro Pezzè | 7 | Software Engineering Research, Software System Performance and Reliability |
| Andrea Rosà | 6 | Software Testing and Debugging Techniques, Advanced Software Engineering Methodologies |
| Antonio Carzaniga | 6 | Software Engineering Research, Software Testing and Debugging Techniques |

## Limits to mention with the results

- Authorships and partner institutions exist only for the **1,020 of 1,275** articles matched in OpenAlex;
  the other articles have no `AUTHORED` edges from OpenAlex authors, only from USI profiles.
- Department queries (N3, N4) see only researchers with an institute role: 769 of the 1,020 matched articles
  can be linked to an institute.
- Shortest paths (N2) only go through people in our dataset, so two researchers may be closer in reality.
