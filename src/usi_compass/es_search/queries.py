"""Search functions over the article and researcher indices.

Every function takes plain parameters and returns a list of dicts, ready to show
in the app or save as JSON. Article results never include the vector, only the
fields needed for display.

No results (including an empty search text) gives an empty list.
Problems are raised as errors instead, so the caller can tell them apart:
elasticsearch.ConnectionError if the server is not running,
elasticsearch.NotFoundError if an index has not been loaded.
"""

from __future__ import annotations

from functools import cache
from typing import TYPE_CHECKING

from elasticsearch import Elasticsearch, NotFoundError

from usi_compass.es_search.config import ARTICLES_INDEX, ES_URL, RESEARCHERS_INDEX
if TYPE_CHECKING:
    from sentence_transformers import SentenceTransformer

# Article fields searched by words; ^n makes a match in that field count n times more.
ARTICLE_TEXT_FIELDS = ["title^3", "keywords^2", "topics^2", "abstract"]

# Researcher fields searched by words: name first, then what the person works on.
RESEARCHER_TEXT_FIELDS = [
    "full_name^3",
    "competence_areas^2",
    "research_interests^2",
    "article_titles",
    "biography",
]

# Article fields returned with each result.
ARTICLE_DISPLAY_FIELDS = ["title", "year", "type", "institutes", "cited_by_count"]

# How many nearest neighbours each shard examines before keeping the best k.
# Higher is more accurate and slower.
CANDIDATES = 100


@cache
def client() -> Elasticsearch:
    """Return one shared connection to Elasticsearch."""
    return Elasticsearch(ES_URL, request_timeout=3, max_retries=0)


@cache
def model() -> SentenceTransformer:
    """Return the embedding model, loaded once on first use."""
    from usi_compass.es_search.embeddings import load_model

    return load_model()


def text_vector(text: str) -> list[float]:
    """Turn a free text into a vector comparable with the article vectors."""
    from usi_compass.es_search.embeddings import embed

    return embed(model(), [text])[0].tolist()


def _knn_candidates(size: int) -> int:
    """Choose enough candidates for the requested kNN result count."""
    if not 1 <= size <= 10_000:
        raise ValueError("size must be between 1 and 10,000 for kNN search.")
    return max(CANDIDATES, size)


def hit_result(hit: dict) -> dict:
    """Turn one search hit into a flat result: id, score and the returned fields."""
    result = {"id": hit["_id"], "score": round(hit["_score"], 3)}
    result.update(hit["_source"])
    if "highlight" in hit:
        result["highlight"] = hit["highlight"]
    return result


def topic_query(text: str) -> dict:
    """Match articles whose text fields contain all the words of `text`."""
    return {
        "multi_match": {
            "query": text,
            "fields": ARTICLE_TEXT_FIELDS,
            "operator": "and",
        }
    }


def search_articles(
    text: str,
    year_from: int | None = None,
    year_to: int | None = None,
    types: list[str] | None = None,
    size: int = 10,
    *,
    require_all_terms: bool = False,
) -> list[dict]:
    """Full-text search of articles, ranked by BM25, with optional filters.

    Filters (years, publication types) only include or exclude articles; they do not
    change the score. Matching words are returned highlighted between <em> tags.
    """
    if not text.strip():
        return []
    filters = []
    if year_from is not None:
        filters.append({"range": {"year": {"gte": year_from}}})
    if year_to is not None:
        filters.append({"range": {"year": {"lte": year_to}}})
    if types:
        filters.append({"terms": {"type": types}})

    match = topic_query(text) if require_all_terms else {
        "multi_match": {"query": text, "fields": ARTICLE_TEXT_FIELDS}
    }
    response = client().search(
        index=ARTICLES_INDEX,
        query={
            "bool": {
                "must": match,
                "filter": filters,
            }
        },
        highlight={"fields": {"title": {}, "abstract": {"fragment_size": 150}}},
        source_includes=ARTICLE_DISPLAY_FIELDS,
        size=size,
    )
    return [hit_result(hit) for hit in response["hits"]["hits"]]


def find_researchers(text: str, usi_only: bool = True, size: int = 10) -> list[dict]:
    """Search researchers by name or by what they work on, tolerating typos.

    Fuzzy matching accepts a few wrong letters, more for longer words
    (for example "lerning" still finds "learning").
    """
    if not text.strip():
        return []
    filters = [{"term": {"is_usi": True}}] if usi_only else []
    response = client().search(
        index=RESEARCHERS_INDEX,
        query={
            "bool": {
                "must": {
                    "multi_match": {
                        "query": text,
                        "fields": RESEARCHER_TEXT_FIELDS,
                        "fuzziness": "AUTO",
                    }
                },
                "filter": filters,
            }
        },
        source_includes=["full_name", "role", "institutes", "article_count", "is_usi"],
        size=size,
    )
    return [hit_result(hit) for hit in response["hits"]["hits"]]


def similar_articles(article_id: str, size: int = 10) -> list[dict]:
    """Articles closest in meaning to a given article (nearest vectors).

    Returns an empty list if the article does not exist.
    """
    num_candidates = _knn_candidates(size)
    try:
        article = client().get(
            index=ARTICLES_INDEX, id=article_id, source_includes=["embedding"]
        )
    except NotFoundError as error:
        # Unknown article: no results. Missing index: a real problem, raise it.
        if error.body.get("found") is False:
            return []
        raise

    response = client().search(
        index=ARTICLES_INDEX,
        knn={
            "field": "embedding",
            "query_vector": article["_source"]["embedding"],
            "k": size,
            "num_candidates": num_candidates,
            # The article itself would be the closest result: leave it out.
            "filter": {"bool": {"must_not": {"ids": {"values": [article_id]}}}},
        },
        source_includes=ARTICLE_DISPLAY_FIELDS,
        size=size,
    )
    return [hit_result(hit) for hit in response["hits"]["hits"]]


def semantic_search(question: str, size: int = 10) -> list[dict]:
    """Articles closest in meaning to a free-text question, even with no shared words.

    The score goes from 0 to 1: higher means more similar.
    """
    if not question.strip():
        return []
    num_candidates = _knn_candidates(size)
    response = client().search(
        index=ARTICLES_INDEX,
        knn={
            "field": "embedding",
            "query_vector": text_vector(question),
            "k": size,
            "num_candidates": num_candidates,
        },
        source_includes=ARTICLE_DISPLAY_FIELDS,
        size=size,
    )
    return [hit_result(hit) for hit in response["hits"]["hits"]]


def hybrid_search(
    text: str, text_boost: float = 1.0, vector_boost: float = 10.0, size: int = 10
) -> list[dict]:
    """Combine word matching and meaning in one ranking.

    Elasticsearch runs both searches and adds the two scores of each article:
    text_boost * word score + vector_boost * meaning score.
    Word scores can grow large while meaning scores stay between 0 and 1,
    so the meaning score needs a larger boost to count.
    The default boosts were chosen by comparing results on example searches.
    """
    if not text.strip():
        return []
    response = client().search(
        index=ARTICLES_INDEX,
        query={
            "multi_match": {
                "query": text,
                "fields": ARTICLE_TEXT_FIELDS,
                "boost": text_boost,
            }
        },
        knn={
            "field": "embedding",
            "query_vector": text_vector(text),
            # Give a meaning score to many articles, not only to the final top results:
            # an article missing from this list gets 0 for meaning.
            "k": CANDIDATES,
            "num_candidates": CANDIDATES,
            "boost": vector_boost,
        },
        source_includes=ARTICLE_DISPLAY_FIELDS,
        size=size,
    )
    return [hit_result(hit) for hit in response["hits"]["hits"]]


def experts_for_topic(text: str, size: int = 10, examples: int = 3) -> list[dict]:
    """USI researchers with the most articles on a topic, with example articles.

    Finds the articles matching the topic, groups them by USI author and counts them.
    """
    if not text.strip():
        return []
    response = client().search(
        index=ARTICLES_INDEX,
        query=topic_query(text),
        aggs={
            "experts": {
                "terms": {"field": "usi_researcher_ids", "size": size},
                "aggs": {
                    "best_articles": {
                        "top_hits": {"size": examples, "_source": ["title", "year"]}
                    }
                },
            }
        },
        size=0,  # only the groups are needed, not the article list
    )
    buckets = response["aggregations"]["experts"]["buckets"]
    if not buckets:
        return []

    # Add name, role and institutes from the researchers index.
    people = client().mget(
        index=RESEARCHERS_INDEX,
        ids=[bucket["key"] for bucket in buckets],
        source_includes=["full_name", "role", "institutes"],
    )
    profiles = {doc["_id"]: doc.get("_source", {}) for doc in people["docs"]}

    return [
        {
            "id": bucket["key"],
            **profiles.get(bucket["key"], {}),
            "matching_articles": bucket["doc_count"],
            "examples": [
                {"id": hit["_id"], **hit["_source"]}
                for hit in bucket["best_articles"]["hits"]["hits"]
            ],
        }
        for bucket in buckets
    ]


def topic_trend(text: str, top_institutes: int = 3) -> list[dict]:
    """Number of articles on a topic per year, with the most active institutes each year.

    Years between the first and the last match appear even with zero articles.
    Articles without a year are not counted.
    """
    if not text.strip():
        return []
    response = client().search(
        index=ARTICLES_INDEX,
        query=topic_query(text),
        aggs={
            "per_year": {
                "histogram": {"field": "year", "interval": 1, "min_doc_count": 0},
                "aggs": {
                    "institutes": {
                        "terms": {"field": "institutes", "size": top_institutes}
                    }
                },
            }
        },
        size=0,
    )
    return [
        {
            "year": int(bucket["key"]),
            "articles": bucket["doc_count"],
            "institutes": {
                institute["key"]: institute["doc_count"]
                for institute in bucket["institutes"]["buckets"]
            },
        }
        for bucket in response["aggregations"]["per_year"]["buckets"]
    ]
