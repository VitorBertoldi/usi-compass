"""Compute one vector per article for semantic search.

Reads the article documents, turns `embedding_text` (title + abstract) into a vector
and saves ids and vectors to a file, so loading the index does not recompute them.
The vectors file is not versioned: regenerate it with the command below.

Run from the project root:
    uv run python -m usi_compass.es_search.embeddings
"""

import numpy as np
from sentence_transformers import SentenceTransformer

from usi_compass.es_search.config import (
    ARTICLES_FILE,
    EMBEDDINGS_FILE,
    MODEL_NAME,
    VECTOR_SIZE,
)
from usi_compass.es_search.documents import read_jsonl


def load_model() -> SentenceTransformer:
    """Load the embedding model (downloaded on first use, then cached)."""
    return SentenceTransformer(MODEL_NAME)


def embed(model: SentenceTransformer, texts: list[str]) -> np.ndarray:
    """Return one vector per text.

    Vectors are normalized to length 1, so cosine similarity is a simple dot product.
    Search queries must embed their text with this same function to be comparable.
    Very long texts are truncated by the model; the beginning carries most of the meaning.
    """
    vectors = model.encode(
        texts, batch_size=64, normalize_embeddings=True, show_progress_bar=True
    )
    # The model can return several array types: always hand back a NumPy array.
    return np.asarray(vectors, dtype=np.float32)


def main() -> None:
    articles = read_jsonl(ARTICLES_FILE)
    ids = [article["id"] for article in articles]
    texts = [article["embedding_text"] for article in articles]

    vectors = embed(load_model(), texts)
    # Stop instead of saving vectors of the wrong number or size.
    if vectors.shape != (len(ids), VECTOR_SIZE):
        expected = (len(ids), VECTOR_SIZE)
        raise SystemExit(
            f"Unexpected vectors shape {vectors.shape}, expected {expected}"
        )

    # Both arrays keep the same order: ids[i] is the article of vectors[i].
    EMBEDDINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(EMBEDDINGS_FILE, ids=np.array(ids), vectors=vectors)
    print(f"Saved {len(ids)} vectors of size {VECTOR_SIZE} to {EMBEDDINGS_FILE}")


if __name__ == "__main__":
    main()
