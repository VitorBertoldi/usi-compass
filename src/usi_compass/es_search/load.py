"""Create the search indices and load all documents into Elasticsearch.

Every run deletes and recreates both indices and computes the article vectors again,
so the result always matches the current data and documents are never duplicated.

Run from the project root:
    uv run python -m usi_compass.es_search.load
"""

import argparse
from collections.abc import Iterator

from elasticsearch import ConnectionError as ESConnectionError
from elasticsearch import Elasticsearch, helpers

from usi_compass.es_search.config import (
    ARTICLES_FILE,
    ARTICLES_INDEX,
    ES_URL,
    RESEARCHERS_FILE,
    RESEARCHERS_INDEX,
    VECTOR_SIZE,
)
from usi_compass.es_search.documents import read_jsonl
from usi_compass.es_search.mappings import (
    ARTICLES_MAPPING,
    INDEX_SETTINGS,
    RESEARCHERS_MAPPING,
)


def add_vectors(articles: list[dict]) -> None:
    """Compute the meaning vector of every article from its `embedding_text`."""
    from usi_compass.es_search.embeddings import embed, load_model

    if not articles:
        raise SystemExit(f"No articles found in {ARTICLES_FILE.name}.")

    vectors = embed(load_model(), [article["embedding_text"] for article in articles])
    # One vector per article, of the size the index expects: otherwise stop clearly.
    expected = (len(articles), VECTOR_SIZE)
    if vectors.shape != expected:
        raise SystemExit(f"Got vectors of shape {vectors.shape}, expected {expected}.")
    for article, vector in zip(articles, vectors, strict=True):
        article["embedding"] = vector.tolist()


def recreate_index(es: Elasticsearch, name: str, mapping: dict) -> None:
    """Delete the index if it exists, then create it empty with the given mapping."""
    es.indices.delete(index=name, ignore_unavailable=True)
    es.indices.create(index=name, settings=INDEX_SETTINGS, mappings=mapping)


def bulk_actions(index: str, documents: list[dict]) -> Iterator[dict]:
    """Turn documents into bulk requests; the document id becomes the Elasticsearch id."""
    for document in documents:
        yield {"_index": index, "_id": document["id"], "_source": document}


def load_documents(es: Elasticsearch, index: str, documents: list[dict]) -> int:
    """Send all documents in bulk and return how many the index contains."""
    try:
        helpers.bulk(es, bulk_actions(index, documents))
    except helpers.BulkIndexError as error:
        raise SystemExit(
            f"{len(error.errors)} documents rejected by {index}. "
            f"First error: {error.errors[0]}"
        ) from None
    # Make the new documents visible to searches and counts.
    es.indices.refresh(index=index)
    return es.count(index=index)["count"]


def connect() -> Elasticsearch:
    """Connect to Elasticsearch, with a clear message if it is not running."""
    es = Elasticsearch(ES_URL)
    try:
        es.info()
    except ESConnectionError:
        raise SystemExit(
            f"Elasticsearch is not reachable at {ES_URL}. Is the container running?"
        ) from None
    return es


def main() -> None:
    parser = argparse.ArgumentParser(description="Rebuild the USI search indices.")
    parser.add_argument("--full-text-only", action="store_true", help="Skip computing embeddings; semantic search needs a full reload.")
    args = parser.parse_args()
    es = connect()

    articles = read_jsonl(ARTICLES_FILE)
    if not args.full_text_only:
        add_vectors(articles)
    researchers = read_jsonl(RESEARCHERS_FILE)

    for index, mapping, documents in [
        (ARTICLES_INDEX, ARTICLES_MAPPING, articles),
        (RESEARCHERS_INDEX, RESEARCHERS_MAPPING, researchers),
    ]:
        recreate_index(es, index, mapping)
        count = load_documents(es, index, documents)
        print(f"{index}: {count} of {len(documents)} documents loaded")


if __name__ == "__main__":
    main()
