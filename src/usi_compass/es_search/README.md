# Elasticsearch: article and researcher search

Elasticsearch is the project's **search engine**: it answers
**"which articles and people are about this?"**, starting from free text typed by a user.

This package:

- **builds two indices**, `usi_articles` and `usi_researchers`;
- **adds a vector to every article**, computed by a small language model (`all-MiniLM-L6-v2`),
  so that articles on the same subject are close even when they use different words;
- **offers seven search functions** for the app:
  - **by words**: articles and researchers containing the search words, even with typos;
  - **by meaning**: articles close to another article or to a question;
  - **by counting**: who publishes most on a topic, and how many articles appear each year.

> **Good to know**
> - IDs (`pub:…`, `person:…`) are the same as in Neo4j and MongoDB: the app can take an article found here and ask the other databases for its co-authors or full record.

## Quick start

From the project root, with Docker Desktop open. Each step needs the one before.

```sh
# 1. Start the Elasticsearch server (localhost:9200)
docker compose up -d elasticsearch

# 2. Create both indices, compute the article vectors and load all documents
#    The loader reports how many documents were indexed in each index.
uv run python -m usi_compass.es_search.load

# 3. Optional: run the seven searches and save their output in results/elasticsearch/
uv run python -m usi_compass.es_search.run_queries
```

> **Good to know**
> - Indices live in a Docker volume: they survive a restart.
> - Step 2 rebuilds from zero: rerun it when the data changes. First run downloads the model (~90 MB).
> - Step 3's files show what each function returns: handy to build the app without Elasticsearch.

## How it works

The code has two parts. **Loading** (`load.py`) prepares the data and builds the Elasticsearch indices. **Searching** (`queries.py`) uses those indices to return ranked matches or aggregated results.

### Loading the indices

```mermaid
flowchart LR
    Articles[/"articles.jsonl"/] --> ReadArticles["`read_jsonl()
    One dict per line`"]
    Researchers[/"researchers.jsonl"/] --> ReadResearchers["`read_jsonl()
    One dict per line`"]
    ReadArticles -->|"List of article dicts"| Vectors["add_vectors()"]
    Vectors -.->|"Texts in, vectors out"| Embed["`embed()
    MiniLM encoder`"]
    Vectors -->|"Articles + embeddings"| Load["Create and load"]
    ReadResearchers -->|"List of researcher dicts"| Load
    subgraph ES["Elasticsearch"]
        direction TB
        ArticlesIndex[("`usi_articles
        Inverted index + HNSW`")]
        ResearchersIndex[("`usi_researchers
        Inverted index`")]
    end
    Load -->|"Bulk index articles"| ArticlesIndex
    Load -->|"Bulk index researchers"| ResearchersIndex

    classDef data fill:#fff4d6,stroke:#c99a2e,color:#1a1a1a
    classDef code fill:#e8f0fe,stroke:#4a6fd1,color:#1a1a1a
    classDef model fill:#f3e8fd,stroke:#8a4fd1,color:#1a1a1a
    classDef store fill:#e3f5e8,stroke:#3a9a5b,color:#1a1a1a
    class Articles,Researchers data
    class ReadArticles,ReadResearchers,Vectors,Load code
    class Embed model
    class ArticlesIndex,ResearchersIndex store
    style ES fill:#f4fbf6,stroke:#3a9a5b
```

`embed()` uses `SentenceTransformer.encode()` on each title and its abstract when available. **Create and load** covers `recreate_index()` and `load_documents()`, which apply the mappings and index records using their original IDs.

### Searching the indices

```mermaid
flowchart LR
    Input[/"Text or article ID"/] --> Query["queries.py"]
    subgraph ES["Elasticsearch"]
        direction TB
        Words["`Keyword search
        BM25 ranking`"]
        Meaning["`Vector search
        kNN with cosine`"]
        HybridRank["`Hybrid ranking
        Weighted BM25 + kNN scores`"]
    end
    Query -->|"Keywords"| Words
    Query -->|"Free-text question"| Encode["text_vector()"]
    Query -->|"Article ID"| Get(["Elasticsearch.get()"])
    Query -->|"Hybrid search text"| Hybrid["`hybrid_search()
    Keep text + encode it`"]
    Encode -->|"New query vector"| Meaning
    Get -->|"Stored article vector"| Meaning
    Hybrid -->|"Text + vector · one request"| HybridRank
    Words -->|"Ranked text matches"| Results[/"List of result dicts"/]
    Meaning -->|"Ranked similar articles"| Results
    HybridRank -->|"Combined article ranking"| Results

    classDef data fill:#fff4d6,stroke:#c99a2e,color:#1a1a1a
    classDef code fill:#e8f0fe,stroke:#4a6fd1,color:#1a1a1a
    classDef lib fill:#f3e8fd,stroke:#8a4fd1,color:#1a1a1a
    classDef search fill:#e3f5e8,stroke:#3a9a5b,color:#1a1a1a
    class Input,Results data
    class Query,Encode,Hybrid code
    class Get lib
    class Words,Meaning,HybridRank search
    style ES fill:#f4fbf6,stroke:#3a9a5b
```

`hybrid_search()` runs `multi_match` on the article title, keywords, topics and abstract. It calls `text_vector()` on the same input for kNN on the article `embedding` field. Elasticsearch receives both in a single request to `usi_articles` and returns one ranking.

## Index mappings (`mappings.py`)

A mapping defines the fields in an Elasticsearch document and how each field can be searched. When `load.py` creates the indices, it uses a different mapping for each kind of document.

- **`ARTICLES_MAPPING` → `usi_articles`.** Defines fields such as title, abstract, publication year and type. It also indexes the article embedding for similarity search.
- **`RESEARCHERS_MAPPING` → `usi_researchers`.** Defines fields such as full name, research interests and publication titles for text search, plus `is_usi` to filter for USI researchers.

| Field type | What the field represents | Example use |
| --- | --- | --- |
| `text` with the `english` analyzer | An article's title (`title`) or summary (`abstract`). | `network` can match `networks`. |
| `text` with the `standard` analyzer | A researcher's full name (`full_name`). | `Rossi` can match `Maria Rossi`. |
| `keyword` | A publication category (`type`) treated as one exact value. | Filter for `Journal Article`. |
| `text` with a `.raw` subfield | `title` is analyzed for word searches. `title.raw` represents the whole title. | Search for `robot` or match `Learning for Robots` exactly. |
| `integer` | The publication year (`year`) as a number. | Find articles from 2020 onward. |
| `boolean` | Whether the dataset marks someone as a USI researcher (`is_usi`). | Filter with `is_usi: true`. |
| `dense_vector` with cosine similarity | An embedding of the title and, when available, the abstract (`embedding`). | Find articles close in meaning to a question. |

Both mappings use `dynamic: strict`, so unknown fields are rejected during loading. Each index uses one shard and zero replicas for the single-node setup. The article field `embedding_text` is stored with `index: false` because it serves as input for the embedding model.

## Query functions (`queries.py`)

`queries.py` contains seven functions that the app can call to search the indices. Each one builds a request, runs it in Elasticsearch and turns the response into a list of Python dictionaries. If nothing matches, the list is empty. A connection problem or a missing index raises an error.

The seven queries share a few helpers:

- `client()` reuses the Elasticsearch client. `model()` loads the embedding model on first use, and `text_vector()` uses it to convert query text into a vector.
- `hit_result()` gives ranked matches a consistent format with an ID, a score and the fields to display.
- `topic_query()` builds the shared text match for expert rankings and publication trends. All search terms must match within at least one article field.

### The seven queries

Required inputs are in **bold**. The other parameters are optional.

| Query | Inputs | How it works |
| --- | --- | --- |
| `search_articles()` | **`text`**, `year_from`, `year_to`, `types`, `size` | Finds articles by text, ranks them with BM25 and can filter by year or publication type. |
| `find_researchers()` | **`text`**, `usi_only`, `size` | Finds researchers by name or research topic with typo tolerance. Searches USI profiles by default. |
| `similar_articles()` | **`article_id`**, `size` | Uses the selected article's stored vector to find similar articles with kNN. |
| `semantic_search()` | **`question`**, `size` | Embeds the question and uses kNN to find articles closest in meaning. |
| `hybrid_search()` | **`text`**, `text_boost`, `vector_boost`, `size` | Combines text matches (BM25) and vector matches (kNN) into one article ranking. |
| `experts_for_topic()` | **`text`**, `size`, `examples` | Ranks USI researchers by the number of matching articles and shows sample publications. |
| `topic_trend()` | **`text`**, `top_institutes` | Counts matching articles by year and shows the most active institutes for each year. |

**Result limits.** `size` sets the maximum number of articles or researchers returned by the ranked queries. In `topic_trend()`, `top_institutes` limits the institutes shown per year.

**Hybrid weights.** The default score is `BM25 score × 1 + kNN score × 10`. We chose the weights by comparing searches. BM25 scores can be larger, so the extra weight lets the semantic score contribute more to the combined ranking.

## Interpreting search results

- **Article similarity.** Articles without an abstract use the title alone for the embedding. MiniLM uses only the portion of the input that fits its length limit. The full abstract remains searchable by text.
- **Researcher search.** Publication titles can help a researcher appear in a topic search even when their profile has no biography or listed research interests.
- **Publication trends.** `topic_trend()` counts only articles with a publication year.
