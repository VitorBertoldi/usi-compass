"""Compute article embeddings for semantic search in Elasticsearch.

Embeds `embedding_text` (title + abstract) of data/load/elasticsearch/articles.jsonl
with all-MiniLM-L6-v2 and saves ids + vectors to data/search/embeddings.npz,
so the index loader does not recompute them. The .npz file is not in git:
regenerate it with the command below (about 1 minute the first time).

Run from the project root:
    uv run python -m usi_compass.es_search.embeddings
"""

import json
from pathlib import Path

import numpy as np
from sentence_transformers import SentenceTransformer

# This file is in src/usi_compass/es_search/: three levels up is the project root.
PROJECT_ROOT = Path(__file__).resolve().parents[3]
ARTICLES_FILE = PROJECT_ROOT / "data" / "load" / "elasticsearch" / "articles.jsonl"
EMBEDDINGS_FILE = PROJECT_ROOT / "data" / "search" / "embeddings.npz"

# Small English model, downloaded once from Hugging Face (~90 MB) and then cached.
MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
# Size of every vector produced by this model.
# Must match "dims" of the `embedding` field in the index mapping:
# if you change the model, change this number and rebuild the index.
VECTOR_SIZE = 384


def load_model() -> SentenceTransformer:
    """Load the embedding model."""
    return SentenceTransformer(MODEL_NAME)


def embed(model: SentenceTransformer, texts: list[str]) -> np.ndarray:
    """Return one vector per text.

    Vectors are normalized (length 1), so cosine similarity becomes a simple
    dot product. The search queries must embed the user's text with this same
    function, otherwise query and article vectors are not comparable.
    Texts longer than 256 tokens are cut by the model (title + start of abstract are kept).
    """
    return model.encode(
        texts, batch_size=64, normalize_embeddings=True, show_progress_bar=True
    )


def read_articles() -> list[dict]:
    """Read the articles file (one JSON document per line)."""
    with ARTICLES_FILE.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


def main() -> None:
    articles = read_articles()
    ids = [article["id"] for article in articles]
    texts = [article["embedding_text"] for article in articles]

    vectors = embed(load_model(), texts)
    # Stop here if something went wrong, instead of saving bad data.
    assert vectors.shape == (len(ids), VECTOR_SIZE), f"unexpected shape {vectors.shape}"

    # Same order in both arrays: ids[i] is the article of vectors[i].
    EMBEDDINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        EMBEDDINGS_FILE, ids=np.array(ids), vectors=vectors.astype(np.float32)
    )
    print(f"Saved {len(ids)} vectors of size {VECTOR_SIZE} to {EMBEDDINGS_FILE}")


if __name__ == "__main__":
    main()
