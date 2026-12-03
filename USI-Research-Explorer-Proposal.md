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
4. **Partner Institution**

Research groups, funded projects, courses, and students are outside the project scope.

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

**Project goal:** Complete all three levels while keeping the implementation focused and manageable.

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

The initial collection includes approximately 1,360 publications and 227 USI people records, based on the figures shared within the group.

These figures are preliminary and do not imply that all articles have complete OpenAlex enrichment.

### Data Quality

Before implementation, we will:

- Validate the collected records.
- Remove duplicate researchers and articles.
- Assign consistent identifiers across databases.
- Match USI publications with OpenAlex when possible.
- Extract author and institution relationships.
- Preserve publication-specific affiliations.
- Resolve citation links between articles in our dataset.
- Track missing or incomplete information.
- Document the provenance of imported data.

Articles without an OpenAlex match will be retained using their available USI information.

External institutions will be considered collaborators when supported by observed co-authorship data, not automatically treated as official institutional partners.

We will avoid unnecessary enrichment, such as collecting h-index metrics for all external researchers.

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

Each database will store a representation of the same cleaned academic corpus, optimized for its corresponding database model.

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

For M5, results must report the number of publications classified as externally collaborative, the chosen denominator, and affiliation-data coverage. Publications must be deduplicated when joins or array expansion create multiple rows per article.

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

The 21 queries do not need to be exposed as HTTP endpoints unless explicitly required by the professor.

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

The proposed five analyses are:

| ID  | Spark analysis              | Corresponding query |
| --- | --------------------------- | ------------------- |
| S1  | Co-author Network           | Neo4j N1            |
| S2  | Department Collaboration    | Neo4j N4            |
| S3  | Publication Statistics      | MongoDB M3          |
| S4  | External Collaboration      | MongoDB M5          |
| S5  | Partner Institution Ranking | MongoDB M6          |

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

The project is divided into **four work packages**, with no predefined assignments.

Each member can choose the package they prefer.

The existing data collection is shared project input; it does not automatically determine who must take WP1.

### WP1 — Data Preparation & Neo4j

**Responsibilities**

- Review and validate the existing collected datasets.
- Define consistent identifiers and shared data exports.
- Document missing fields and data coverage.
- Design the Neo4j graph structure.
- Preserve publication-specific affiliations.
- Implement graph creation and loading scripts.
- Implement the seven Cypher queries.
- Provide reusable Python functions for Neo4j.
- Test and document the graph component.

**Deliverables**

- Clean shared datasets.
- Neo4j schema and loader.
- Seven working Cypher queries.
- Reusable Python functions.
- Graph documentation.

### WP2 — MongoDB

**Responsibilities**

- Design MongoDB collections and document structures.
- Define required indexes.
- Implement document loading scripts.
- Implement the seven MongoDB queries.
- Develop aggregation pipelines.
- Implement reusable Python query functions.
- Test and document the MongoDB component.

**Deliverables**

- MongoDB schema and loader.
- Seven working queries.
- Reusable Python functions.
- Query and aggregation documentation.

### WP3 — Elasticsearch

**Responsibilities**

- Design Elasticsearch mappings and indices.
- Prepare searchable documents.
- Generate article embeddings.
- Implement keyword and semantic search.
- Implement the seven Elasticsearch queries.
- Provide reusable Python search functions.
- Test and document the Elasticsearch component.

**Deliverables**

- Elasticsearch mappings and loader.
- Embeddings and searchable indices.
- Seven working queries.
- Reusable Python functions.
- Search documentation.

### WP4 — Python App & Integration

**Responsibilities**

- Develop the Streamlit application.
- Integrate the Python functions provided by the database components.
- Implement the Find Experts page.
- Implement the Researcher Profile page.
- Handle cross-database identifiers and missing information.
- Coordinate the shared Spark implementation.
- Test both application workflows.
- Prepare a working application demonstration.

**Deliverables**

- Functional Streamlit application.
- Two complete pages.
- Integration of all three databases.
- End-to-end tests.
- Coordinated Spark execution.

### Shared Responsibilities

To keep the workload balanced, the following tasks are shared among all four members.

**Spark**

- Each member contributes to at least one Spark analysis.
- A responsible member will be chosen for each of the five analyses.
- WP4 coordinates the shared implementation.
- Everyone helps verify the final results.

**Database Integration**

- Each database owner supplies reusable, tested Python functions.
- WP4 integrates them into Streamlit.
- Database owners help resolve problems related to their components.

**Testing**

- Each member tests their own component.
- The team checks all 21 database queries.
- All database loaders must work from a clean setup.
- Both Streamlit workflows must run using the submitted dataset.
- Equivalent Spark and database results must be compared.

**Documentation and Presentation**

- Everyone contributes to documentation.
- Each member prepares an explanation of their component.
- The team prepares and rehearses the final presentation.

The four work packages define primary responsibilities, but everyone remains involved in the final integration.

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

Development will follow three stages.

### Stage 1 — Database Implementation

**Priority: Highest**

- Finalize the data model.
- Validate and prepare datasets.
- Load Neo4j, MongoDB, and Elasticsearch.
- Implement all 21 queries.
- Verify the query results.

The common dataset schema and identifier conventions should be agreed upon before parallel development.

### Stage 2 — Python Integration

**Priority: High**

- Integrate the database functions.
- Implement the two Streamlit pages.
- Test cross-database queries.
- Validate the displayed results.
- Prepare the application demonstration.

### Stage 3 — Spark and Finalization

**Priority: High**

- Implement the five equivalent Spark analyses.
- Compare results with the corresponding databases.
- Complete testing and documentation.
- Prepare the presentation.

Work on independent components can run in parallel once the shared data contract has been established.

Optional improvements will only be considered after the mandatory requirements are satisfied.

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
- Presentation for the class.

**Deadline: December 13, 2026, at 20:00 on iCorsi.**

The objective is to complete all three project levels, corresponding to 3 points, with the possibility of an additional excellence bonus.

---

## 11. Remaining Points to Confirm

The overall architecture and project scope follow the team's latest agreement.

Before finalizing implementation, the team should confirm:

1. Whether the proposed five Spark use cases are sufficient for Level 3.
2. Whether the Level 2 database separation satisfies the professor's interpretation of storing different data in different databases.
3. Whether the collected source data contains enough reliable affiliations and article metadata for the planned collaboration analyses.

These points do not require changing the project's main idea, but may affect implementation details.

---

**Group 3 — 404 Data Not Found**  
_USI Research Explorer — Data Design and Modeling 2026/2027_
