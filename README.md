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
| `publications.jsonl` | 1,281 articles (79 duplicate portal entries merged; their IDs are kept in `merged_ids`) | search.usi.ch |
| `publication_enrichment.jsonl` | 1,020 articles matched in OpenAlex (690 by DOI, 330 by exact title): abstract (785), keywords, topics, citation count | OpenAlex |
| `topics.jsonl` | 445 topics | OpenAlex |
| `citations.jsonl` | 1,277 citations between our articles | OpenAlex |
| `authorships.jsonl` | 4,823 authors of the matched articles, in order. `researcher_id` = `person:…` (USI profile) or `oa:…` (OpenAlex author) | OpenAlex |
| `partner_institutions.jsonl` | 500 institutions outside USI (51 countries), co-authoring 684 articles | OpenAlex |
| `openalex_authors.jsonl` | 1,906 authors without a USI profile; `is_usi` marks USI people (PhD students, former members), the rest are outside co-authors | OpenAlex |
| `projects.jsonl` | 514 projects (not used in the current proposal) | search.usi.ch |
| `project_funding.jsonl` | 201 SNSF grants (not used in the current proposal) | SNSF open data |

Join an enrichment row or an authorship to its article with `pub_id`, and a funding row to its project with `project_id`.

### How the data was cleaned

- **Duplicates:** two portal entries are one article when they share a DOI, or the same title in the same year.
  Same title in different years stays separate (usually a conference paper and its journal version).
  Each OpenAlex work is attached to one article only.
- **USI's side:** USI, IDSIA, IRSOL, SUPSI and anything under USI in OpenAlex (e.g. the Institute for Research
  in Biomedicine) are never partners. A USI author's other affiliations are not partners either:
  `partner_ids` is empty on every USI authorship.
- **Partner sub-units:** rolled up into their parent when exactly one parent is itself a partner
  (ETH's "Seminar for Applied Mathematics" → ETH Zurich). Joint units with several parents stay separate.

### Shared rules for queries (everyone counts the same way)

1. **Coverage:** authorships and partners exist only for the 1,020 articles matched in OpenAlex.
   The other 261 are *unknown*, not "no external collaboration": use the 1,020 as denominator and say so.
2. **Departments:** an article belongs to an institute through its USI authors' institute roles.
   778 of the 1,020 matched articles can be linked to an institute (many PhD students have no institute role).
   Mention this coverage in department results (M3, M5, M7, N4).
3. **Joins:** every `person_id` exists in `people.jsonl`; `researcher_id` is `null` for 43 authors
   without an OpenAlex author ID. Use left joins anyway.
4. **Known limits:** 10 USI profile authors (unusual name spellings) were not recognised in OpenAlex
   and appear as non-USI; a few partners may still be split across names. Both are under 1%.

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
