# USI Research Explorer

**Data Design and Modeling — USI 2026/2027**  
**Group 3 — 404 Data Not Found**

**Submission deadline:** December 13, 2026, 20:00 (iCorsi)

---

## 1. Project Overview

### Objective

USI Research Explorer is a research knowledge base for USI's Faculty of Informatics.

The system allows users to explore academic publications, discover researchers by topic, and investigate research collaborations between USI and external institutions.

The project focuses on four main data entities:

1. **Department**
2. **Researcher**
3. **Article**
4. **Partner Institution** (pending validation of the candidate affiliation export, with Projects as the fallback)

Research groups, courses, and students are outside scope. Projects enter scope only if the team activates the fallback.

The solution combines three NoSQL database technologies:

- **Neo4j:** relationships and collaboration networks.
- **MongoDB:** academic records, documents, and aggregations.
- **Elasticsearch:** full-text search and semantic similarity.

A Python application integrates these databases, while Apache Spark implements selected equivalent analytical use cases.

### Assignment Requirements

| Level            | Points | Requirements                                                                                                                                                                 |
| ---------------- | ------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Level 1          | 1.5    | Store data in Neo4j, MongoDB, and one additional database technology. Execute 7 queries per database with different types and complexity. Include database creation scripts. |
| Level 2          | 1.0    | Build a Python application that stores different data in different databases and integrates their functionality.                                                             |
| Level 3          | 0.5    | Implement the same use cases using Apache Spark.                                                                                                                             |
| Excellence bonus | +0.5   | Additional bonus for excellent work.                                                                                                                                         |

The official Project Work PDF governs scope and grading (pp. 2–8). It specifies a fixed four-person team, 3–4 related academic data items with minimal overlap across groups, and a project pass threshold of 1.5 out of 3 base points. The whiteboard illustrates seven queries for each of three database technologies, worth 1.5 points collectively, followed by the integrated app for 1 point and Spark for 0.5 points. Redis and the teaching-domain entities on the board are classroom examples. Group 3 chooses Elasticsearch and the research domain. The PDF documents the additional 0.5-point excellence bonus.

The official assignment does not specify the exact number of Spark use cases to reproduce. We propose five equivalent analyses, subject to clarification if required.

---

## 2. Data Sources

We will primarily use real, publicly available academic information.

### Sources

- USI Research Portal: https://search.usi.ch
- OpenAlex API: https://api.openalex.org

The existing dataset collected by the team will be used as the starting point.

### Dataset Scope

| Entity              | Planned data                                                      |
| ------------------- | ----------------------------------------------------------------- |
| Department          | USI Faculty of Informatics and its relevant institutes            |
| Researcher          | USI researchers and external co-authors                           |
| Article             | Academic publications associated with USI Informatics researchers |
| Partner Institution | External institutions identified through co-author affiliations   |

The working scope covers the seven relevant Informatics institutes discussed by the team, excluding the Law Institute. The final institute list will be verified against the collected dataset.

### Documented baseline and candidate upstream snapshot

Maliheh's December 2 data dictionary describes eight JSONL tables in `data/clean/`. These counts refer to that snapshot before project imports.

| File | Rows | Key or join |
| --- | ---: | --- |
| `departments.jsonl` | 8 | `id`, with `parent_id` for the faculty hierarchy |
| `people.jsonl` | 227 | `id`, with `roles[].unit_id` for affiliations |
| `publications.jsonl` | 1,360 | `id`, with ordered `authors[]` and optional `person_id` |
| `publication_enrichment.jsonl` | 865 | `pub_id` to publication, with topic IDs and OpenAlex metadata |
| `citations.jsonl` | 964 | Directed `(citing_pub_id, cited_pub_id)` within the corpus |
| `topics.jsonl` | 416 | `id` referenced by enrichment |
| `projects.jsonl` | 514 | `id`, with nested investigator and organizational-unit references |
| `project_funding.jsonl` | 201 | `project_id` to project, with optional SNSF metadata |

The dictionary snapshot has no dedicated external researcher, publication-specific affiliation, or Partner Institution tables. It reports 1,396 resolving publication-author references out of 1,572 non-null references and 4,566 author entries without IDs. An out-of-scope USI ID or an unlinked author name is insufficient evidence of external collaboration. The dictionary's 865 enrichment rows cover roughly 64% of publications and represent 794 distinct OpenAlex works. Work matching and affiliation coverage are separate measures.

Vitor's current upstream README lists three additional exports, `authorships.jsonl`, `partner_institutions.jsonl`, and `external_researchers.jsonl`. The files and their first records were verified in GitHub. Its README reports 5,328 authorships, 575 institutions, 1,627 external researchers, and revised totals of 1,106 matched publication rows, 445 topics and 1,369 citation links. Those totals are upstream-reported. Pin one coherent revision and recalculate them locally before adopting it. The sample authorship can be `is_usi=true` with a null `person_id`, so identity resolution and affiliation classification need separate checks. [Upstream README](https://github.com/VitorBertoldi/usi-compass/blob/main/README.md)

### Collection, shared preparation, and per-database preparation

1. **Collection and source enrichment.** Vitor maintains the scraping and enrichment pipeline for the USI Research Portal and OpenAlex, with SNSF relevant to the Projects fallback. Reuse the existing exports. Refresh only the fields or records needed to close validated coverage gaps.
2. **Shared cleaning and data contract.** Vitor coordinates external authorship and affiliation validation. Maliheh updates the dictionary, Renato audits text and topic coverage, and Mustafa verifies cross-store identifier resolution. Agree on stable source-based IDs, join keys, snapshot revision, checksums, scope rules, and null handling before loaders diverge.
3. **Engine-specific preparation and loading.** Vitor transforms the shared data into graph nodes and relationships, Maliheh into documents and indexes, and Renato into search documents, mappings and vectors. Each owns a repeatable loader and records imported, skipped and unresolved counts. Spark uses a parallel Parquet export from the same canonical data.

Preserve `unit:`, `person:`, `pub:`, and `topic:` IDs. Validate DOI and OpenAlex matches before merging duplicate works. Preserve ordered authorships, cite only resolvable in-corpus articles, retain unmatched USI records, and use left joins with display-name fallbacks for unresolved relationships. Preserve source provenance and report linkage coverage.

### Partner Institution decision

Vitor will check `pub_id`, author identity, and `partner_ids` resolution, USI/IDSIA exclusion, multiple affiliations, and publication-specific evidence. Distinguish a documented external co-author affiliation from a formal institutional partnership. International collaboration requires a known country outside Switzerland. For collaboration rates, classify each eligible article as observed external, confirmed without external co-authorship when evidence is complete, or unknown.

Keep Partner Institution pending until the team pins the export and approves the coverage and representative cases for N3, N6, M5 and M6. If the enrichment is impractical, use **Projects** as the fourth entity. Link project investigators to researchers, owning units to departments, and optional SNSF funding by `project_id`. Keep unresolved investigators and units visible as coverage gaps. Do not infer article-to-project relationships without an explicit source link.

| Affected item | Projects fallback |
| --- | --- |
| N3 | Find projects connected to a department through owning-unit links and list linked investigators. |
| N6 | Rank researchers who connect multiple projects or project teams via shared investigator links. |
| M5 / S4 | Compute the share of projects jointly owned by multiple in-scope units by owning unit and start year, reporting unit-link coverage. |
| M6 / S5 | Rank projects by distinct linked USI investigators, preserving the same filters and tie-breaking across MongoDB and Spark. |
| Streamlit | Show linked projects via researcher IDs on both pages. Update the group scope record, schema, queries, fixtures and demo together. |

---

## 3. Data Model

### 3.1 Department

Represents the Faculty of Informatics and its institutes.

**Attributes**

- `id`
- `name`
- `acronym`
- `type`
- `parent_id`
- `description`
- `website`

**Relationships**

- A faculty contains institutes.
- Researchers may belong to an institute.
- Institutes collaborate through shared publications.

### 3.2 Researcher

Represents USI researchers and external co-authors.

**Attributes**

- `id`
- `full_name`
- `is_usi`
- `role`
- `institute_id`
- `affiliations`
- `country`
- `orcid`
- `research_interests`
- `biography`

**Relationships**

- A researcher may work in a USI institute.
- A researcher authors articles.
- Researchers collaborate through co-authorship.
- External researchers may be affiliated with partner institutions.

An author can have multiple affiliations, and these may change between publications.

Therefore, affiliations observed for an article must be associated with that specific authorship, rather than treated only as permanent researcher attributes.

### 3.3 Article

Represents scientific publications.

**Attributes**

- `id`
- `title`
- `year`
- `type`
- `venue`
- `doi`
- `abstract`
- `keywords`
- `topics`
- `authors`
- `cited_by_count`
- `references`

**Relationships**

- Articles are authored by researchers.
- Articles may cite other articles.
- Articles may be associated with research topics.

Citation links will only be created when referenced publications can be resolved within our dataset. Global citation counts from OpenAlex will be stored separately.

### 3.4 Partner Institution

Represents external research institutions identified through co-authorship affiliations.

**Attributes**

- `id`
- `name`
- `country`
- `type`
- `ror`
- `openalex_id`

**Relationships**

- Researchers may be affiliated with institutions.
- Institutions are connected to USI through observed academic collaborations.
- An institution may collaborate with multiple USI departments.

External collaboration and international collaboration will be distinguished. International collaboration requires evidence that an institution is located outside Switzerland.

---

## 4. Database Architecture — Level 1

Each Level 1 database uses the same validated source snapshot, with a projection tailored to its seven operations. Level 2 uses different data responsibilities and combines their results by shared IDs.

All databases will use shared identifiers.

### 4.1 Neo4j — Graph Database

**Purpose:** Represent academic relationships and perform graph-based analysis.

**Nodes**

- Department
- Researcher
- Article
- Partner Institution
- Topic (supporting node)

**Relationships**

- `CONTAINS`
- `WORKS_IN`
- `AUTHORED`
- `AFFILIATED_WITH`
- `CITES`
- `ABOUT`

The graph schema must preserve affiliations associated with individual publications. This can be implemented through authorship relationship properties or an explicit authorship structure connecting researchers, articles, and observed institutions.

**Seven Neo4j queries**

| ID  | Query                                                                                                    |
| --- | -------------------------------------------------------------------------------------------------------- |
| N1  | Rank a researcher's co-authors by the number of shared articles.                                         |
| N2  | Find the shortest co-authorship path between two researchers.                                            |
| N3  | Find partner institutions collaborating with a department, including the researchers connecting them.    |
| N4  | Identify pairs of USI departments collaborating through jointly authored articles.                       |
| N5  | Explore incoming and outgoing citation links between articles within the dataset.                        |
| N6  | Identify researchers connecting USI with the largest number of distinct external institutions.           |
| N7  | Suggest researchers with overlapping research topics who have not co-authored an article in the dataset. |

Queries will demonstrate graph traversal, shortest paths, aggregation, and relationship discovery.

### 4.2 MongoDB — Document Database

**Purpose:** Store academic records and support document retrieval and aggregations.

**Collections**

- `departments`
- `researchers`
- `articles`
- `partner_institutions`

Article documents will contain ordered authorship information, available publication-specific affiliations, topics, and references.

**Seven MongoDB queries**

| ID  | Query                                                                                          |
| --- | ---------------------------------------------------------------------------------------------- |
| M1  | Retrieve a complete article with its authors, venue, and publication metadata.                 |
| M2  | Retrieve a researcher profile with associated publications and available research information. |
| M3  | Calculate publication counts by department, year, and article type.                            |
| M4  | Analyze citation distributions by publication year and article type.                           |
| M5  | Calculate external collaboration rates by department and year.                                 |
| M6  | Rank partner institutions by the number of distinct collaborating USI researchers.             |
| M7  | Identify the most frequent research topics for each department over a selected period.         |

Queries will include document retrieval, filters, grouping, aggregation pipelines, and statistics.

For M5 and S4, divide the distinct articles with observed external collaboration by all distinct in-scope articles for each department and year. Label the result as the observed share. Also return the numerator, denominator, unknown count, and usable-affiliation coverage. A zero denominator yields no rate. Use distinct `(department, article)` pairs, and count a multi-department article once in each qualifying department.

### 4.3 Elasticsearch — Search Database

**Purpose:** Provide advanced search and semantic similarity.

**Indices**

- `articles`
- `researchers`

We will index publication titles, abstracts, research interests, and available research-related text.

Semantic embeddings will be generated where suitable text is available, using `sentence-transformers` and `all-MiniLM-L6-v2`.

**Seven Elasticsearch queries**

| ID  | Query                                                                                |
| --- | ------------------------------------------------------------------------------------ |
| E1  | Search articles by title and abstract using boosts, filters, and highlighting.       |
| E2  | Find researchers by name or interest, including typo-tolerant search.                |
| E3  | Find articles semantically similar to an existing article using kNN.                 |
| E4  | Find articles similar to a free-text research question.                              |
| E5  | Combine keyword and semantic rankings for research-topic discovery.                  |
| E6  | Identify researchers with expertise in a specified topic based on matching articles. |
| E7  | Analyze publication trends over time for a selected search topic.                    |

E3, E4, and E5 will use distinct test cases to demonstrate article-to-article similarity, natural-language queries, and hybrid retrieval.

Articles without embeddings will remain available for keyword-based search.

### Level 1 Deliverables

Each database component must provide:

- Database schema or mapping definition.
- Creation and loading scripts.
- Seven executable and parameterized queries.
- Example inputs.
- Reproducible results.
- Appropriate indexes and configuration.
- Reusable Python query functions.
- Short documentation of the data model.

The plan uses callable Python functions and runnable query examples. HTTP endpoints are outside the current design.

---

## 5. Python Application — Level 2

The application will be implemented using **Python and Streamlit**.

Unlike Level 1, where each database demonstrates its own data model, Level 2 must demonstrate the integration of different data responsibilities across multiple databases.

### Database Responsibilities

| Database      | Main responsibility                                                                       |
| ------------- | ----------------------------------------------------------------------------------------- |
| Neo4j         | Authorship, collaboration, institute membership, affiliations, and citation relationships |
| MongoDB       | Full researcher, article, department, and institution records                             |
| Elasticsearch | Searchable text, indexed fields, and semantic embeddings                                  |

Shared identifiers and selected fields may be duplicated where required for linking and search, but the application must depend on information provided by different databases.

### Page 1 — Find Experts

Users enter a research topic.

**Workflow**

1. Elasticsearch searches articles matching the topic.
2. The application obtains matching article identifiers.
3. Neo4j identifies associated researchers and collaboration relationships.
4. MongoDB retrieves complete researcher profiles and publication details.
5. Streamlit displays the integrated results.

**Displayed information**

- Relevant researchers.
- Matching publications.
- Research interests.
- Departments.
- External collaborations.

### Page 2 — Researcher Profile

Users select a researcher.

**Workflow**

1. MongoDB retrieves the researcher's profile and publication information.
2. Neo4j identifies co-authors, collaboration networks, and partner institutions.
3. Elasticsearch retrieves related articles using semantic or keyword search.
4. Streamlit displays the combined results.

**Displayed information**

- Researcher profile.
- Publications.
- Co-authors.
- Collaboration network.
- Partner institutions.
- Related articles.

### Integration Requirements

- Connect directly to all three databases through Python drivers.
- Reuse query functions implemented by the database components.
- Exchange consistent identifiers between databases.
- Handle missing records and unavailable search embeddings.
- Clearly demonstrate the contribution of each database.
- Test both end-to-end workflows.

A separate FastAPI backend is not planned.

---

## 6. Apache Spark — Level 3

We will use PySpark DataFrames and Parquet to reproduce selected use cases already implemented in Neo4j and MongoDB.

The PDF (p. 7) asks for “the same use cases” and provides no count or explicit reference set. The five below are the initial implementation scope. They cover Neo4j and MongoDB analytics, with no Elasticsearch or full application equivalent in this initial set. Mustafa will ask whether the professor means the 21 Level 1 queries, the integrated Level 2 workflows, or a representative subset. If broader coverage is required, each database owner maps the remaining operations in their engine, including Renato for search, and Mustafa coordinates parity for any required app workflows.

| ID | Spark analysis | Corresponding query | Owner |
| --- | --- | --- | --- |
| S1 | Co-author Network | Neo4j N1 | Vitor |
| S2 | Department Collaboration | Neo4j N4 | Mustafa |
| S3 | Publication Statistics | MongoDB M3 | Maliheh |
| S4 | External Collaboration | MongoDB M5 | Renato |
| S5 | Partner Institution Ranking | MongoDB M6 | Mustafa |

Mustafa retains S5 by default. If the Streamlit integration falls behind the internal checkpoint, transfer S5 to the first database owner with capacity. Hand over the M6 contract, fixture, job and expected result together.

### Implementation Details

**S1 — Co-author Network**

Count shared publications for researcher pairs, then rank co-authors for the same selected researcher used in N1.

**S2 — Department Collaboration**

Identify department pairs connected through publications with authors from both departments.

**S3 — Publication Statistics**

Count distinct articles grouped by department, year, and publication type.

**S4 — External Collaboration**

Calculate the percentage of publications with observed external co-authorship using the same classification rules, denominator, and coverage reporting as M5.

**S5 — Partner Institution Ranking**

Rank external institutions by the number of distinct USI researchers collaborating with them, matching M6.

### Spark Deliverables

- Parquet snapshots of the cleaned datasets.
- PySpark scripts implementing the five analyses.
- DataFrame transformations and aggregations.
- Joins and grouping where necessary.
- Reproducible example executions.
- Result comparisons against the corresponding database queries.

All five comparisons will use the same dataset snapshot, parameters, counting rules, and deterministic tie-breaking.

The team will verify with the professor whether the proposed subset is sufficient for Level 3 or whether additional use cases are expected.

---

## 7. Work Distribution

| Work package | Owner | Responsibilities and handoff |
| --- | --- | --- |
| WP1 · Neo4j | **Vitor** | Coordinate shared affiliation validation and publish the pinned snapshot and coverage report. Separately own graph preparation, constraints, loader, N1–N7, tested Python functions, graph documentation, and S1. |
| WP2 · MongoDB | **Maliheh** | Maintain the dictionary, define document shapes and update rules, prepare MongoDB documents, choose indexes, implement loaders and M1–M7, provide Python functions and expected results, and implement S3. Own the M5/M6 counting contracts and review Spark parity. |
| WP3 · Elasticsearch | **Renato** | Prepare search documents, index mappings and analyzers, build embeddings and bulk loader, implement E1–E7, provide tested search functions, document text/vector coverage, and implement S4 using Maliheh's M5 contract. |
| WP4 · Streamlit integration | **Mustafa** | Agree on function inputs/outputs with WP1–WP3, implement both integrated pages, own cross-store smoke tests and demo, coordinate the Spark runner and parity checks, and implement S2 and S5. |

WP4 can build UI flows against fixtures as soon as query interfaces are agreed. WP1–WP3 then supply parameterized Python functions with canonical IDs, predictable return fields, sorting and pagination where relevant, small fixtures, and distinct empty-result and connection-error behavior. Everyone tests and documents their own work and presents their component. Mustafa coordinates the final delivery, with one teammate verifying the archive and iCorsi confirmation.

### Repository roles

- Vitor's `usi-compass` is the upstream scraping and data repository. Record the selected revision and carry over attribution and source provenance. [Vitor's repository](https://github.com/VitorBertoldi/usi-compass)
- Maliheh's `usi-research-explorer` is the proposed shared project repository for loaders, queries, app, Spark, tests and documentation. It is private or otherwise inaccessible from the current connection, and its contents remain unverified. Maliheh confirms its role and team access. [Maliheh's repository](https://github.com/malihgh/usi-research-explorer)

---

## 8. Technology Stack

| Purpose               | Technology            |
| --------------------- | --------------------- |
| Main language         | Python                |
| Dependency management | uv                    |
| Data collection       | httpx, selectolax     |
| Data enrichment       | OpenAlex API          |
| Validation            | Pydantic              |
| Graph database        | Neo4j                 |
| Document database     | MongoDB               |
| Search database       | Elasticsearch         |
| Embeddings            | sentence-transformers |
| Application           | Streamlit             |
| Data processing       | PySpark               |
| Data formats          | JSONL, Parquet        |
| Infrastructure        | Docker Compose        |

The team will use compatible versions of Python, Java, Spark, and the database drivers, verified in the development environment.

All code will be maintained in a shared repository.

---

## 9. Development Plan

These dates are internal targets. Development proceeds in parallel after the schema and ID contract are agreed.

| Target | Owners | Exit criteria |
| --- | --- | --- |
| Dec 2–4 · Agree scope and interfaces | All, Vitor for the snapshot, Mustafa for instructor questions | Approve the source revision, scope and query interfaces. Decide on Partner Institution or Projects. Confirm repo access and publish a small shared fixture with expected IDs. Ask for Spark scope clarification. |
| Dec 5–8 · Load data and implement queries | WP1–WP3 and Spark owners | Rebuild all three stores from the pinned snapshot. Each owner supplies seven runnable operations with fixtures. Export Parquet and start comparisons. WP4 wires real adapters as they arrive. |
| Dec 9–11 · Verify integration and Spark | All, coordinated by Mustafa | Exercise all 21 queries, run both live app workflows and compare Spark outputs. Reassign S5 if integration capacity requires it. Resolve failures before assembling the submission. |
| Dec 12 · Release rehearsal | All | Rebuild from the packaged files on a teammate's machine, rehearse the presentation, and review the archive. |
| Dec 13 · Submit | Mustafa coordinates, teammate verifies | Upload code and data on iCorsi before **20:00 Europe/Zurich** and verify the submission receipt. |

### Acceptance tests

- **Data and loaders.** Check primary-key uniqueness, joins, declared counts and deterministic reruns. Refresh or reload twice and verify that no duplicate nodes, edges, documents or index records appear. Keep unmatched articles and surface unresolved references.
- **Neo4j.** Check distinct co-author counts, shortest paths for connected and disconnected researchers, directed citations, and institution edges at the authorship level where used.
- **MongoDB.** Check ordered authors, known and missing citation counts, multiple roles and affiliations, grouping without duplicate publication counts, zero denominators, and coverage reporting.
- **Elasticsearch.** Exercise lexical matches and highlighting, filters, typo tolerance, three distinct vector/hybrid paths, USI author grouping and year buckets. Test missing vectors and use a fixed embedding model version, consistent vector dimensions and documented ranking examples.
- **Streamlit.** Demonstrate both pages against all three running databases. Trace shared IDs through each workflow. Exercise empty matches, missing profiles or affiliations, stale search hits and service failures. Provide intelligible partial-results or service-error messages.
- **Spark.** Compare corresponding outputs using one snapshot, identical parameters, counting and null rules, and stable tie-breaking by canonical ID. Compare exact counts and record an explicit tolerance for ratios. Save reproducible invocations and comparison results.

---

## 10. Final Deliverables

The submission will contain:

- Collected and cleaned data.
- Dataset provenance and coverage notes.
- Database creation and loading scripts.
- Neo4j model and 7 queries.
- MongoDB model and 7 queries.
- Elasticsearch mappings and 7 queries.
- Python application integrating the databases.
- Spark analyses using DataFrames and Parquet.
- Reproducible execution instructions.
- Source code and configuration.
- Project documentation.
- Presentation and demo for the class during the last lesson. The official PDF specifies the in-class presentation and submission of code and data. Confirm any separate slide upload instructions in iCorsi.

**Deadline: December 13, 2026, at 20:00 on iCorsi.**

The objective is to complete all three project levels, corresponding to 3 points, with the possibility of an additional excellence bonus.

---

## 11. Remaining Points to Confirm

| Decision | Owner | Close when |
| --- | --- | --- |
| Spark scope and acceptable equivalence, including search if required | Mustafa with the professor | The required cases are confirmed and mapped to owners and tests. |
| Level 2 data placement | Mustafa with the professor | The planned division of document, graph and search responsibilities meets the expected interpretation. |
| Partner Institution or Projects | Vitor with the team | A pinned data audit supports the proposed queries and demo or the team activates the fallback. |
| Data semantics and repo access | All, with Maliheh for access | The team approves the institute list, handling of multi-unit membership and unknown affiliations, and shared repository access. |
| Presentation logistics and submission format | Mustafa | iCorsi details are checked and the four presenters have a rehearsed demo. |

## Source materials

- Marco Brambilla, *Data Design and Modeling — Project Work*, `00-data-design-modeling-brambilla-USI-project-work-2026(1).pdf`, pp. 2–8. Authoritative assignment and delivery requirements.
- Professor's whiteboard photo, `IMG_4690.jpg`. Classroom illustration of the scoring levels and integrated workflow.
- Group 3, `USI-Research-Explorer-Proposal(1).md`. Baseline scope, query catalog, architecture and Spark mappings.
- Maliheh, `USI_Compass__dataclean_Data_Dictionary.pdf`, pp. 1–6. December 2 snapshot counts, fields, relationships and join coverage.
- Vitor, *USI Compass*. Upstream pipeline and candidate affiliation exports. [README](https://github.com/VitorBertoldi/usi-compass/blob/main/README.md) · [Authorships](https://github.com/VitorBertoldi/usi-compass/blob/main/data/clean/authorships.jsonl) · [Partner institutions](https://github.com/VitorBertoldi/usi-compass/blob/main/data/clean/partner_institutions.jsonl) · [External researchers](https://github.com/VitorBertoldi/usi-compass/blob/main/data/clean/external_researchers.jsonl)
