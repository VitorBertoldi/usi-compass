# USI Research Explorer

Data Design and Modeling, USI 2026/27 · Group 3, "404 Data Not Found".

A research knowledge base of USI's Faculty of Informatics, loaded into Neo4j, MongoDB and Elasticsearch.

## The data (`data/clean/`)

One JSON record per line. All IDs are shared across databases (`unit:…`, `person:…`, `pub:…`, `project:…`, `topic:…`).
The record shapes are defined in `src/usi_compass/ingest/models.py`.

| File | Records | Source |
| --- | --- | --- |
| `departments.jsonl` | 8 (Faculty of Informatics + 7 institutes) | search.usi.ch |
| `people.jsonl` | 227 researchers | search.usi.ch |
| `publications.jsonl` | 1,360 articles | search.usi.ch |
| `publication_enrichment.jsonl` | 1,106 articles matched in OpenAlex: abstract (856), keywords, topics, citation count | OpenAlex |
| `topics.jsonl` | 445 topics | OpenAlex |
| `citations.jsonl` | 1,369 citations between our articles | OpenAlex |
| `authorships.jsonl` | 5,328 authors of the matched articles, in order; USI authors linked to `person:…` | OpenAlex |
| `partner_institutions.jsonl` | 575 institutions outside USI (52 countries), co-authoring 736 articles | OpenAlex |
| `external_researchers.jsonl` | 1,627 co-authors from outside USI, ID `ext:<OpenAlex author ID>` | OpenAlex |
| `projects.jsonl` | 514 projects (not used in the current proposal) | search.usi.ch |
| `project_funding.jsonl` | 201 SNSF grants (not used in the current proposal) | SNSF open data |

Join an enrichment row or an authorship to its article with `pub_id`, and a funding row to its project with `project_id`.

USI and IDSIA count as USI, never as partners. A USI author's other affiliations (e.g. a professor also at Politecnico di Milano)
are not partners either: `partner_ids` is empty on every USI authorship.

## Setup

```sh
uv sync                    # Python 3.12 + dependencies
docker compose up -d       # Neo4j :7474/:7687, MongoDB :27017, Elasticsearch :9200
```

## Rebuilding the data (not needed to use it)

Downloaded pages are cached in `data/raw/` (not committed), so a second run makes no network requests.

```sh
uv run python -m usi_compass.ingest.scrape_usi        # search.usi.ch → departments, people, projects, publications
cp .env.example .env                                  # then add a free key from https://openalex.org/settings/api
uv run python -m usi_compass.ingest.enrich_openalex   # → enrichment, topics, citations, authorships, partners
# SNSF: download https://data.snf.ch/datasets/grants_with_abstracts.csv into data/raw/snsf/, then
uv run python -m usi_compass.ingest.enrich_snsf       # → project_funding
```
