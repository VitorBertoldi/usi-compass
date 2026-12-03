"""Shared settings for the search package: server address, index names, file paths, model."""

import os
from pathlib import Path

# Elasticsearch address; can be overridden with the ES_URL environment variable.
ES_URL = os.getenv("ES_URL", "http://localhost:9200")

# Index names, defined once and imported everywhere else.
ARTICLES_INDEX = "usi_articles"
RESEARCHERS_INDEX = "usi_researchers"

# Project root: three levels above this package (es_search -> usi_compass -> src).
PROJECT_ROOT = Path(__file__).resolve().parents[3]

# Input documents and generated vectors.
DOCUMENTS_DIR = PROJECT_ROOT / "data" / "load" / "elasticsearch"
ARTICLES_FILE = DOCUMENTS_DIR / "articles.jsonl"
RESEARCHERS_FILE = DOCUMENTS_DIR / "researchers.jsonl"
EMBEDDINGS_FILE = PROJECT_ROOT / "data" / "search" / "embeddings.npz"

# Saved outputs of the example searches.
RESULTS_DIR = PROJECT_ROOT / "results" / "elasticsearch"

# Embedding model and the size of the vectors it produces.
# Changing the model may change the size: rebuild vectors and indices afterwards.
MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
VECTOR_SIZE = 384
