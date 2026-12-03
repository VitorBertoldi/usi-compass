"""Turn texts into vectors that capture their meaning, for semantic search.

The same model and function are used for the articles (when loading the index)
and for the search text (when searching), so the vectors are comparable.
"""

import numpy as np
from sentence_transformers import SentenceTransformer

from usi_compass.es_search.config import MODEL_NAME


def load_model() -> SentenceTransformer:
    """Load the embedding model (downloaded on first use, then cached)."""
    return SentenceTransformer(MODEL_NAME)


def embed(model: SentenceTransformer, texts: list[str]) -> np.ndarray:
    """Return one vector per text.

    Vectors are normalized to length 1, so cosine similarity is a simple dot product.
    Very long texts are truncated by the model; the beginning carries most of the meaning.
    """
    vectors = model.encode(
        texts, batch_size=64, normalize_embeddings=True, show_progress_bar=True
    )
    # The model can return several array types: always hand back a NumPy array.
    return np.asarray(vectors, dtype=np.float32)
