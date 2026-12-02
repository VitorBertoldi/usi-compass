"""Create the search indices and load all documents into Elasticsearch.

Every run deletes and recreates both indices, so the result is always the same
and documents are never duplicated. Article vectors must exist first (embeddings module).

Run from the project root:
    uv run python -m usi_compass.es_search.load
"""

from collections.abc import Iterator

import numpy as np
from elasticsearch import ConnectionError as ESConnectionError
from elasticsearch import Elasticsearch, helpers

from usi_compass.es_search.config import (
    ARTICLES_FILE,
    ARTICLES_INDEX,
    EMBEDDINGS_FILE,
    ES_URL,
    RESEARCHERS_FILE,
    RESEARCHERS_INDEX,
)
from usi_compass.es_search.documents import read_jsonl
from usi_compass.es_search.mappings import (
    ARTICLES_MAPPING,
    INDEX_SETTINGS,
    RESEARCHERS_MAPPING,
)


def read_vectors() -> dict[str, list[float]]:
    """Return the saved vectors as {article id: vector}."""
    with np.load(EMBEDDINGS_FILE) as saved:
        return {
            str(doc_id): vector.tolist()
            for doc_id, vector in zip(saved["ids"], saved["vectors"])
        }


def add_vectors(articles: list[dict]) -> None:
    """Attach its vector to every article; stop if any article has none."""
    vectors = read_vectors()
    missing = [article["id"] for article in articles if article["id"] not in vectors]
    if missing:
        raise SystemExit(
            f"{len(missing)} articles have no vector: run the embeddings module again."
        )
    for article in articles:
        article["embedding"] = vectors[article["id"]]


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
    if not EMBEDDINGS_FILE.exists():
        raise SystemExit(f"Missing {EMBEDDINGS_FILE}: run the embeddings module first.")

    es = connect()

    articles = read_jsonl(ARTICLES_FILE)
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
