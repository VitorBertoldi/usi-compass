# USI Research Explorer

Data Design and Modeling, USI 2026/27 · Group 3, "404 Data Not Found".

A research knowledge base of USI's Faculty of Informatics, loaded into Neo4j, MongoDB and Elasticsearch.

## The data (`data/clean/`)

One JSON record per line. All IDs are shared across databases (`unit:…`, `person:…`, `pub:…`, `project:…`, `topic:…`).
The record shapes are defined in `src/usi_compass/ingest/models.py`.

| File | Records | Source |
| --- | --- | --- |
| `departments.jsonl` | 8 (Faculty of Informatics + 7 institutes) | search.usi.ch |
| `people.jsonl` | 262 USI researchers: 227 from the Informatics listing + 35 USI profiles linked from our articles (`faculty_role` = "Not listed in the Faculty of Informatics") | search.usi.ch |
| `publications.jsonl` | 1,275 articles (85 duplicate portal entries merged; their IDs are kept in `merged_ids`) | search.usi.ch |
| `publication_enrichment.jsonl` | 1,020 articles matched in OpenAlex (690 by DOI, 330 by exact title): abstract (785), keywords, topics, citation count, author count | OpenAlex |
| `topics.jsonl` | 445 topics | OpenAlex |
| `citations.jsonl` | 1,277 citations between our articles | OpenAlex |
| `authorships.jsonl` | 4,819 authors of the matched articles, in order. `researcher_id` = `person:…` (USI profile) or `oa:…` (OpenAlex author) | OpenAlex |
| `partner_institutions.jsonl` | 500 institutions outside USI (51 countries), co-authoring 684 articles | OpenAlex |
| `openalex_authors.jsonl` | 1,906 authors without a USI profile; `is_usi` marks USI people (PhD students, former members: USI on most of their articles with us), the rest are outside co-authors | OpenAlex |
| `projects.jsonl` | 514 projects (not used in the current proposal) | search.usi.ch |
| `project_funding.jsonl` | 201 SNSF grants (not used in the current proposal) | SNSF open data |

Join an enrichment row or an authorship to its article with `pub_id`, and a funding row to its project with `project_id`.

### How the data was cleaned

- **Duplicates:** two portal entries are one article when they share a DOI, or the same title in the same year,
  or the same title, type and authors at most one year apart with no conflicting venue (a book listed twice,
  an article at its online and print date). Otherwise the same title stays separate (usually a conference
  paper and its journal version, or one work presented at two venues).
  Each OpenAlex work is attached to one article only.
- **USI's side:** USI, IDSIA, IRSOL, SUPSI and anything under USI in OpenAlex (e.g. the Institute for Research
  in Biomedicine) are never partners. A USI author's other affiliations are not partners either:
  `partner_ids` is empty on every USI authorship.
- **Partner sub-units:** rolled up into their parent when exactly one parent is itself a partner
  (ETH's "Seminar for Applied Mathematics" → ETH Zurich). Joint units with several parents stay separate.

### Shared rules for queries (everyone counts the same way)

1. **Coverage:** authorships and partners exist only for the 1,020 articles matched in OpenAlex.
   The other 255 are *unknown*, not "no external collaboration": compute rates over the matched articles,
   and report alongside them all articles, the unknown count and the coverage (matched / all), as the
   proposal asks for M5 and S4.
2. **Departments:** an article belongs to an institute through its USI authors' institute roles.
   769 of the 1,020 matched articles can be linked to one of our 7 institutes (many PhD students have no institute role).
   Mention this coverage in department results (M3, M5, M7, N4).
3. **USI or not, per article:** for any count, use `authorships.is_usi`. People can sign one article with USI
   and another with a different affiliation (e.g. Cristina Silvano), so `openalex_authors.is_usi`
   (USI on most of their articles) disagrees with the per-article value in 96 authorships.
4. **Consortium papers:** 3 articles have more than 50 authors (up to 239, a fusion-reactor paper).
   They barely change article counts but inflate counts of *people* per institution
   (UK Atomic Energy Authority jumps from 41 to 128). Exclude `author_count > 50` in N6, M6 and S5.
5. **Joins:** every `person_id` exists in `people.jsonl`. `researcher_id` is `null` for 110 authors
   without an OpenAlex author ID (43 USI, 67 external). Use left joins.
6. **Researchers without articles:** 141 of the 262 USI profiles have no articles (mostly PhD students the portal
   does not list as authors). They are nodes without AUTHORED edges; that is expected.
7. **One authorship per person per article:** OpenAlex occasionally lists a person twice on one paper; these are
   merged (first position kept), so `rels_authored` has no duplicate pairs. Still prefer `MERGE` over `CREATE` in Neo4j.
8. **Known limits** (each under 1%): 10 USI profile authors with unusual name spellings were not recognised
   and appear as non-USI; 13 matched articles have no recognised USI author; 8 articles have no year;
   a few partners may still be split across names.

## Files ready for each database (`data/load/`)

Built from `data/clean/` by `uv run python -m usi_compass.export.build_load_files`, following the data model of the proposal.
**Each database owner only needs their own folder.**

### `mongodb/`: the four collections

| Collection | Docs | Content |
| --- | --- | --- |
| `departments` | 8 | `id, name, acronym, type, parent_id, description, website` |
| `researchers` | 2,168 | 262 USI profiles (`person:…`) + 1,906 OpenAlex authors (`oa:…`): `full_name, is_usi, has_usi_profile, role, institute_id(s), affiliations, country, orcid, research_interests, biography, competence_areas, article_ids, article_count` |
| `articles` | 1,275 | `title, year, type, venue, doi, abstract, keywords, topics[{id,name,field,score}]`, ordered `authors[{position, researcher_id, name, is_usi, partner_ids}]`, `institute_ids, partner_ids, partner_countries, has_openalex, cited_by_count, references, cited_by, author_count` |
| `partner_institutions` | 500 | `id, name, country, type, ror, openalex_id, is_international` |

`authors_source` says where an article's authors come from: `openalex` (with affiliations) or `usi_portal`
(names only; `is_usi` is `null` for authors without a USI profile).

### `neo4j/`: nodes and relationships

| File | Rows | Becomes |
| --- | --- | --- |
| `nodes_departments`, `nodes_researchers`, `nodes_articles`, `nodes_partner_institutions`, `nodes_topics` | 8 / 2,168 / 1,275 / 500 / 445 | `(:Department)`, `(:Researcher)`, `(:Article)`, `(:PartnerInstitution)`, `(:Topic)` |
| `rels_contains` | 7 | `(faculty)-[:CONTAINS]->(institute)` |
| `rels_works_in` | 361 | `(researcher)-[:WORKS_IN {title}]->(department)` |
| `rels_authored` | 4,971 | `(researcher)-[:AUTHORED {position, is_usi, partner_ids}]->(article)`: the affiliation *on that article* |
| `rels_affiliated_with` | 1,851 | `(researcher)-[:AFFILIATED_WITH {article_ids, article_count}]->(institution)` |
| `rels_cites` | 1,277 | `(article)-[:CITES]->(article)` |
| `rels_about` | 3,060 | `(article)-[:ABOUT {score}]->(topic)` |

### `elasticsearch/`: two indices

| Index | Docs | Content |
| --- | --- | --- |
| `articles` | 1,275 | `title, abstract, keywords, topics, fields, year, type, venue, author_names, researcher_ids, usi_researcher_ids, institutes, partners, cited_by_count`, and `embedding_text` (title + abstract) to embed with `all-MiniLM-L6-v2` |
| `researchers` | 2,168 | `full_name, is_usi, role, institutes, affiliations, research_interests, competence_areas, biography, article_titles` |

Embeddings are not precomputed: WP3 generates them from `embedding_text` (785 articles have an abstract,
the rest embed the title only).

**Spark** can read the `mongodb/` files directly (`spark.read.json`) and save them as Parquet.

## Setup

```sh
uv sync                    # Python 3.12 + dependencies
docker compose up -d       # Neo4j :7474/:7687, MongoDB :27017, Elasticsearch :9200
```

## Running each database

Each loader creates its database from `data/load/` and can be rerun safely (no duplicates).
Each query runner executes the 7 queries with example inputs.

| Database | Load | Run the 7 queries | Docs |
| --- | --- | --- | --- |
| Neo4j | `uv run python -m usi_compass.neo4j.load` | `uv run python -m usi_compass.neo4j.queries` | [docs/neo4j.md](docs/neo4j.md) |
| MongoDB | `uv run python -m usi_compass.mongodb.loader` | `uv run python -m usi_compass.mongodb.queries` (saves to `results/mongodb/`) | [docs/mongodb.md](docs/mongodb.md) |
| Elasticsearch | `uv run python -m usi_compass.es_search.load` | `uv run python -m usi_compass.es_search.run_queries` (saves to `results/elasticsearch/`) | [es_search/README.md](src/usi_compass/es_search/README.md) |

The Elasticsearch loader downloads the embedding model (~90 MB) on first run.
Tests (skipped if the database is not running): `uv run pytest`.

## Running the integrated Explorer and Spark checks

After loading the databases above:

```sh
uv run --with streamlit streamlit run streamlit_app.py
uv run --with pyspark==4.3.0 python scripts/spark/s2.py
uv run --with pyspark==4.3.0 python scripts/spark/s5.py
```

Find Experts searches article text in Elasticsearch. The Explorer reads profile and
article documents from MongoDB and uses Neo4j for co-author rankings. The
interface labels the corresponding data source and falls back to the local exports
when a service is unavailable. The article-to-author lookup uses Neo4j, with the authorship export as a fallback. For the full-text flow alone, the Elasticsearch loader accepts
`--full-text-only` to skip embeddings.

S2 and S5 reuse shared Parquet snapshots under `data/parquet/`. Use `--refresh`
to rebuild them explicitly. The scripts compare every row against Neo4j N4 and
MongoDB M6, respectively, and save JSON reports under `results/spark/`. If the
reference database is unavailable, the Spark rows are saved as not compared.
Run with Java available and load the databases from the same export snapshot
to verify parity.

## Rebuilding the data (not needed to use it)

Downloaded pages are cached in `data/raw/` (not committed), so a second run makes no network requests.

```sh
uv run python -m usi_compass.ingest.scrape_usi        # search.usi.ch → departments, people, projects, publications
cp .env.example .env                                  # then add a free key from https://openalex.org/settings/api
uv run python -m usi_compass.ingest.enrich_openalex   # → enrichment, topics, citations, authorships, partners
# SNSF: download https://data.snf.ch/datasets/grants_with_abstracts.csv into data/raw/snsf/, then
uv run python -m usi_compass.ingest.enrich_snsf       # → project_funding
```
