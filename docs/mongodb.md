# MongoDB: the academic records

MongoDB stores the **full records**: each article with its ordered authors, their affiliations on that article,
topics and citations; each researcher profile; the departments and the partner institutions. One document
holds everything about one record, so retrieving a complete article or profile is a single read, and
statistics over the records (counts, distributions, rates) are aggregation pipelines. These are MongoDB's part
of the project.

## Running it

```sh
docker compose up -d mongo                      # mongodb://localhost:27017 (no authentication)
uv run python -m usi_compass.mongodb.loader     # load data/load/mongodb/ (re-runnable)
uv run python -m usi_compass.mongodb.queries    # run M1–M7 with example inputs, save to results/mongodb/
uv run pytest tests/test_mongodb.py             # 15 tests: load counts + query results
```

| File | Role |
| --- | --- |
| `src/usi_compass/mongodb/loader.py` | Database creation script: collections, upserts, indexes |
| `src/usi_compass/mongodb/queries.py` | The 7 queries as Python functions (reused by the Streamlit app) |
| `tests/test_mongodb.py` | Checks that the collections match the files and that every query answers correctly |
| `results/mongodb/*.json` | The saved result of each query: its ID, description, example inputs and output |

## The document model

```mermaid
graph LR
    A[articles] -- "authors[].researcher_id" --> R[researchers]
    A -- "institute_ids" --> D[departments]
    A -- "authors[].partner_ids<br/>partner_ids" --> P[partner_institutions]
    R -- "article_ids" --> A
    R -- "institute_ids" --> D
    D -- "parent_id" --> D
```

| Collection | Docs | Main fields |
| --- | --- | --- |
| `departments` | 8 | `id, name, acronym, type` (`faculty` or `institute`), `parent_id, description, website` |
| `researchers` | 2,168 | `id, full_name, is_usi, has_usi_profile, role, institute_ids, affiliations, country, orcid, research_interests, biography, competence_areas, article_ids, article_count` |
| `articles` | 1,275 | `id, title, year, type, venue, doi, abstract, keywords, topics[], authors[], institute_ids, partner_ids, partner_countries, has_openalex, cited_by_count, references, cited_by, author_count` |
| `partner_institutions` | 500 | `id, name, country, type, ror, openalex_id, is_international` |

| Embedded array | In | Content |
| --- | --- | --- |
| `authors[]` | article | `{position, researcher_id, name, is_usi, partner_ids}`, ordered by `position` |
| `topics[]` | article | `{id, name, field, score}`, highest OpenAlex score first |
| `references`, `cited_by` | article | IDs of the articles of our dataset it cites and that cite it |

Researchers are both USI people (`person:…`, 262 with a USI profile) and co-authors from outside (`oa:…`,
identified by their OpenAlex author ID). An article looks like this (shortened):

```json
{
  "id": "pub:488", "title": "A Methodology for Bridging the Gap between UML and Codesign",
  "year": 2005, "type": "Book chapter", "venue": "UML for SOC Design",
  "authors": [
    {"position": 1, "researcher_id": "oa:A5083419582", "name": "Ananda Shankar Basu", "is_usi": false, "partner_ids": ["inst:I4210107353"]},
    {"position": 3, "researcher_id": "person:1f3d…", "name": "Mauro Prevostini", "is_usi": true, "partner_ids": []}
  ],
  "topics": [{"id": "topic:T10904", "name": "Embedded Systems Design Techniques", "field": "Computer Science", "score": 0.997}],
  "institute_ids": ["unit:414"], "partner_ids": ["inst:I4210107353"], "partner_countries": ["US"],
  "has_openalex": true, "cited_by_count": 7, "references": [], "cited_by": []
}
```

### Design decisions

- **Embed what belongs to one record, reference what is shared.** Authorships, topics and keywords are embedded
  in the article: they are always read with it. Researchers, departments and institutions are shared by many
  articles, so they are separate collections, joined with `$lookup` when a query needs them.
- **Affiliations belong to the authorship, not to the person.** People change institution, and some sign with
  two. So `is_usi` and `partner_ids` are stored on each entry of `authors[]`. The article-level `partner_ids` and
  `partner_countries` are their union, kept for filtering and grouping.
- **Coverage is explicit.** `has_openalex` says whether the article was matched in OpenAlex. Only matched
  articles (1,020 of 1,275) have affiliations, topics and citation counts. Unmatched ones keep
  `cited_by_count: null`, which is different from 0. The queries report this coverage instead of hiding it (M4, M5).
- **Unique IDs everywhere.** A unique index on `id` in every collection. The IDs are the same as in Neo4j
  and Elasticsearch, so the app can move between databases. Secondary indexes cover the fields queries
  filter, group or join on: `year`, `institute_ids`, `partner_ids`, `partner_countries`, `topics.id` and
  `authors.researcher_id` on articles; `is_usi`, `institute_ids`, `article_ids` and `full_name` on researchers;
  `parent_id` and `type` on departments; `country` and `is_international` on partner institutions.
- **Re-runnable loader.** Each document is upserted on its `id` (`ReplaceOne(…, upsert=True)`, in batches of
  1,000), and documents no longer in the file are deleted, so a rerun gives the same database.

## The seven queries

Each query shows a different MongoDB technique. Results below come from
`uv run python -m usi_compass.mongodb.queries` (full output in `results/mongodb/`). Pipelines are shortened
where a step only renames fields; the full versions are in `queries.py`.

### M1: What is the complete record of an article?

*Document retrieval.* One `find_one` on the indexed `id`. Because authors, affiliations and topics are embedded,
there is nothing to join: the projection only hides MongoDB's internal `_id`.

```python
db.articles.find_one({"id": article_id}, {"_id": 0})
```

Input: `pub:488`. Result: the whole document shown above: metadata, venue, the 3 authors in order with their
affiliations on this article, topics, partners and citations.

### M2: What is a researcher's profile, with their publications?

*Join.* `$lookup` with a sub-pipeline follows `article_ids` into `articles` (keeping only the fields to
display, newest first) and `institute_ids` into `departments`.

```python
db.researchers.aggregate([
    {"$match": {"id": researcher_id}},
    {"$lookup": {"from": "departments", "localField": "institute_ids", "foreignField": "id", "as": "departments",
                 "pipeline": [{"$project": {"_id": 0, "id": 1, "name": 1, "acronym": 1}}]}},
    {"$lookup": {"from": "articles", "localField": "article_ids", "foreignField": "id", "as": "publications",
                 "pipeline": [{"$project": {"_id": 0, "id": 1, "title": 1, "year": 1, "type": 1, "venue": 1,
                                            "doi": 1, "cited_by_count": 1, "authors": "$authors.name"}},
                              {"$sort": {"year": -1, "id": 1}}]}},
    {"$project": {"_id": 0, "article_ids": 0}},
])
```

Input: Ernst-Jan Wit. Result: role *Dean*, affiliations *Faculty of Informatics* and *Institute of Computing
(CI)*, 5 competence areas, a biography and ORCID. There are no research interests on the profile (`null`).
The 5 publications:

| year | title | cited_by_count |
| --- | --- | --- |
| 2024 | A predictive model for planning emergency events rescue during COVID-19 in Lombardy, Italy | 1 |
| 2024 | Bayesian poisson regression tensor train decomposition model for learning mortality pattern changes … | 1 |
| 2024 | Modeling non-linear effects with neural networks in Relational Event Models | 11 |
| 2024 | Generative models for periodicity detection in noisy signals | 2 |
| 2023 | Dynamic latent space relational event model | 19 |

### M3: How many articles does each department publish, by year and type?

*Array expansion + grouping.* `$unwind` gives one row per distinct (department, article) pair, so an article
counts once in each of its departments. `$group` counts them and `$lookup` adds the department name. The 322
articles without an institute drop out at the `$unwind`.

```python
db.articles.aggregate([
    {"$project": {"year": 1, "type": 1, "institute_ids": {"$setUnion": ["$institute_ids", []]}}},
    {"$unwind": "$institute_ids"},
    {"$group": {"_id": {"department_id": "$institute_ids", "year": "$year", "type": "$type"},
                "articles": {"$sum": 1}}},
    {"$lookup": {"from": "departments", "localField": "_id.department_id", "foreignField": "id", "as": "department"}},
    {"$sort": {"_id.department_id": 1, "_id.year": 1, "_id.type": 1}},
])
```

Result: 289 rows. For example, 2023:

| department | year | type | articles |
| --- | --- | --- | --- |
| Dalle Molle Institute for Artificial Intelligence | 2023 | Article in conference proceedings | 12 |
| Dalle Molle Institute for Artificial Intelligence | 2023 | Book chapter | 1 |
| Dalle Molle Institute for Artificial Intelligence | 2023 | Journal Article | 7 |
| Computer Systems Institute | 2023 | Article in conference proceedings | 5 |
| Computer Systems Institute | 2023 | Journal Article | 6 |

**Spark check (S3).** `scripts/spark/s3.py` computes the same counts in Spark from the same load files and,
when MongoDB is loaded, compares them with M3 row by row (saved to `results/spark/s3_publication_counts.json`):

```sh
uv run --with pyspark==4.3.0 python scripts/spark/s3.py
```

```text
289 department-year-type rows
953 of 1275 articles are linked to a department
matches MongoDB M3 (289 rows identical)
```

### M4: How are citations distributed by year and article type?

*Statistical accumulators.* Besides sum, average, min and max, `$median` and `$percentile` (MongoDB 7) describe
the distribution, which is very skewed. Articles without a citation count are reported as missing, not counted
as 0: every accumulator ignores `null`.

```python
db.articles.aggregate([
    {"$match": {"year": {"$ne": None}}},
    {"$group": {"_id": {"year": "$year", "type": "$type"},
                "articles": {"$sum": 1},
                "known": {"$sum": {"$cond": [{"$isNumber": "$cited_by_count"}, 1, 0]}},
                "avg": {"$avg": "$cited_by_count"},
                "median": {"$median": {"input": "$cited_by_count", "method": "approximate"}},
                "p90": {"$percentile": {"input": "$cited_by_count", "p": [0.9], "method": "approximate"}},
                "uncited": {"$sum": {"$cond": [{"$eq": ["$cited_by_count", 0]}, 1, 0]}},
                ...}},  # also total, min and max
    {"$sort": {"_id.year": 1, "_id.type": 1}},
])
```

Result: 134 rows. For example:

| year | type | articles | known / missing | avg | median | p90 | max | uncited |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2019 | Article in conference proceedings | 14 | 10 / 4 | 25.1 | 5 | 23 | 178 | 1 |
| 2019 | Journal Article | 24 | 21 / 3 | 32.52 | 18 | 60 | 149 | 0 |
| 2020 | Article in conference proceedings | 20 | 16 / 4 | 17.81 | 10 | 31 | 84 | 0 |
| 2020 | Journal Article | 21 | 18 / 3 | 32.5 | 19 | 81 | 162 | 1 |

The average is far above the median (25.1 against 5 for 2019 conference papers) because one paper with 178
citations pulls it up. The median is the better summary. Over all rows, 1,014 articles have a citation count
and 253 do not. In 29 rows, none of the articles has one, so their statistics are `null`.

### M5: What share of each department's articles is externally collaborative, by year?

*Classification + rates with coverage.* `$switch` classifies each article once, then `$unwind` and `$group`
count the classes per distinct (department, article) pair. An article shared by two institutes counts once in
each.

| Class | Rule |
| --- | --- |
| `external` | Matched in OpenAlex, and a co-author is affiliated with a non-USI institution **on this article** |
| `no_external` | Matched, no partner institution, and every author is a USI author (complete evidence) |
| `unknown` | Not matched in OpenAlex, or a non-USI author without a known institution |

The **observed share** divides `external` (numerator) by **all** the department's articles that year
(denominator), as the plan specifies. Unknown articles stay in the denominator, so the share is a lower bound.
`affiliation_coverage_pct` is the classified part of the denominator (`(articles − unknown) / articles`).
`international` additionally needs a known partner country outside Switzerland. A zero denominator gives
`null`, not a rate.

```python
status = {"$switch": {"branches": [
    {"case": {"$ne": ["$has_openalex", True]}, "then": "unknown"},
    {"case": {"$gt": [{"$size": "$partner_ids"}, 0]}, "then": "external"},
    {"case": every_author_is_usi, "then": "no_external"},
], "default": "unknown"}}

db.articles.aggregate([
    {"$match": {"year": {"$ne": None}}},
    {"$project": {"year": 1, "partner_countries": 1, "status": status,
                  "institute_ids": {"$setUnion": ["$institute_ids", []]}}},
    {"$unwind": "$institute_ids"},
    {"$group": {"_id": {"department_id": "$institute_ids", "year": "$year"},
                "articles": {"$sum": 1},
                "external": {"$sum": {"$cond": [{"$eq": ["$status", "external"]}, 1, 0]}},
                "unknown": {"$sum": {"$cond": [{"$eq": ["$status", "unknown"]}, 1, 0]}},
                ...}},  # also international and no_external
    {"$project": {...,
                  "observed_external_share_pct": percent("$external", "$articles"),
                  "affiliation_coverage_pct": percent({"$subtract": ["$articles", "$unknown"]}, "$articles")}},
])
```

`percent(a, b)` is `round(100 · a / b, 1)`, or `null` when `b` is 0.

Result: 122 rows. For example, the Software Institute:

| year | articles | external | observed share % | international | intl. share % | no_external | unknown | coverage % |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2021 | 12 | 4 | 33.3 | 4 | 33.3 | 8 | 0 | 100.0 |
| 2022 | 15 | 5 | 33.3 | 5 | 33.3 | 8 | 2 | 86.7 |
| 2023 | 14 | 9 | 64.3 | 8 | 57.1 | 5 | 0 | 100.0 |
| 2024 | 18 | 11 | 61.1 | 9 | 50.0 | 7 | 0 | 100.0 |
| 2025 | 17 | 11 | 64.7 | 10 | 58.8 | 4 | 2 | 88.2 |

Over all 985 (department, article) pairs: 519 external, 245 no_external, 221 unknown, so coverage is 77.6%.
It is below 100% in 81 of the 122 department-years.

### M6: Which partner institutions work with the most USI researchers?

*De-duplication with sets.* For each article, `$filter` + `$map` keep the IDs of its USI authors. `$unwind` on
`partner_ids` gives one row per (article, partner). `$addToSet` collects the researcher lists per partner, and
`$reduce` + `$setUnion` flatten and de-duplicate them, so a researcher with ten papers with a partner counts
once. Papers with more than 50 authors are skipped, so consortium papers do not dominate. Ties are broken by
articles, then by partner ID, so Spark (S5) can reproduce the exact order.

```python
db.articles.aggregate([
    {"$match": {"author_count": {"$lte": 50}, "partner_ids.0": {"$exists": True}}},
    {"$project": {"id": 1, "partner_ids": 1, "usi_researchers": {"$map": {
        "input": {"$filter": {"input": "$authors", "cond": is_known_usi_author}}, "in": "$$this.researcher_id"}}}},
    {"$unwind": "$partner_ids"},
    {"$group": {"_id": "$partner_ids", "researchers": {"$addToSet": "$usi_researchers"},
                "articles": {"$addToSet": "$id"}}},
    {"$project": {"usi_researchers": {"$size": {"$setUnion": {"$reduce": {
        "input": "$researchers", "initialValue": [], "in": {"$concatArrays": ["$$value", "$$this"]}}}}},
        "articles": {"$size": "$articles"}}},
    {"$sort": {"usi_researchers": -1, "articles": -1, "_id": 1}},
    {"$limit": limit},
    {"$lookup": {"from": "partner_institutions", "localField": "_id", "foreignField": "id", "as": "partner"}},
])
```

| partner | country | usi_researchers | articles |
| --- | --- | --- | --- |
| Politecnico di Milano | IT | 38 | 76 |
| ETH Zurich | CH | 28 | 42 |
| University of Zurich | CH | 27 | 17 |
| Institut national de recherche en sciences et technologies du numérique | FR | 21 | 12 |
| École Polytechnique Fédérale de Lausanne | CH | 18 | 52 |

The ranking differs from one by articles: EPFL has more joint articles than UZH, but fewer distinct USI
researchers.

### M7: What are each department's main topics over a period?

*Top-N per group.* Only the article's main topic (`topics[0]`, the highest OpenAlex score) counts, because the
lower-ranked ones are mostly noise. Topics are counted per department and sorted; a second `$group` then `$push`es
them in rank order, and `$slice` keeps the first N.

```python
db.articles.aggregate([
    {"$match": {"year": {"$gte": start_year, "$lte": end_year}, "topics.0": {"$exists": True}}},
    {"$project": {"institute_ids": {"$setUnion": ["$institute_ids", []]}, "topic": {"$first": "$topics"}}},
    {"$unwind": "$institute_ids"},
    {"$group": {"_id": {"department_id": "$institute_ids", "topic_id": "$topic.id"},
                "topic": {"$first": "$topic.name"}, "articles": {"$sum": 1}}},
    {"$sort": {"articles": -1, "_id.topic_id": 1}},
    {"$group": {"_id": "$_id.department_id", "articles": {"$sum": "$articles"},
                "topics": {"$push": {"topic": "$topic", "articles": "$articles"}}}},
    {"$project": {"top_topics": {"$slice": ["$topics", top_n]}, ...}},
])
```

Input: 2020–2024, top 5. First three per department:

| department | articles | main topics (articles) |
| --- | --- | --- |
| Dalle Molle Institute for Artificial Intelligence | 80 | Formal Methods in Verification (15), Advanced Numerical Analysis Techniques (10), Advanced Graph Neural Networks (6) |
| Center for Computational Medicine in Cardiology | 23 | Numerical methods in engineering (3), Contact Mechanics and Variational Inequalities (3), Cardiac electrophysiology and arrhythmias (2) |
| Software Institute | 58 | Software Engineering Research (31), Software Testing and Debugging Techniques (13), Teaching and Learning Programming (5) |
| Computer Systems Institute | 52 | Formal Methods in Verification (5), Software-Defined Networks and 5G (5), Matrix Theory and Algorithms (5) |
| Istituto ricerche solari Aldo e Cele Daccò | 34 | Solar and Space Plasma Dynamics (22), Magnetic confinement fusion research (7), Stellar, planetary, and galactic studies (1) |
| Institute of Computing | 17 | Statistical Methods and Inference (4), Complex Network Analysis Techniques (2), Hydrocarbon exploration and reservoir analysis (2) |
| Euler Institute | 2 | Risk and Portfolio Optimization (1), Gaussian Processes and Bayesian Inference (1) |

## Limits to mention with the results

- Affiliations, topics and citation counts exist only for the **1,020 of 1,275** articles matched in OpenAlex.
  M4 reports the missing citation counts, M5 the unknown articles and the coverage, and M7 sees only matched articles.
- Department queries (M3, M5, M7) see only articles linked to an institute: 953 of 1,275, and 769 of the 1,020
  matched ones. An article with authors in two institutes counts in both.
- The M5 observed share is a lower bound: an unknown article may well be collaborative.
- Citation counts are OpenAlex's at download time. Recent articles have had less time to be cited, so compare
  M4 within a year, not across years.
- 8 articles have no year: M3 shows them under `year: null`, and M4, M5 and M7 leave them out.
