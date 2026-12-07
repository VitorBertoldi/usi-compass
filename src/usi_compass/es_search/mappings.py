"""Settings and field mappings of the search indices.

Field types decide what each field can do:
- text: split into words and searchable by relevance;
- keyword: one exact value, used for filters, sorting and aggregations;
- integer / boolean: numbers and flags, used for ranges and filters;
- dense_vector: a vector compared by similarity (nearest-neighbour search).
"""

from usi_compass.es_search.config import VECTOR_SIZE

# A single shard fits this amount of data; no replicas because there is one node.
INDEX_SETTINGS = {"number_of_shards": 1, "number_of_replicas": 0}

KEYWORD = {"type": "keyword"}
INTEGER = {"type": "integer"}
BOOLEAN = {"type": "boolean"}


def text(analyzer: str, exact_copy: bool = False) -> dict:
    """Full-text field.

    analyzer: "english" for prose (reduces words to their root, drops common words),
              "standard" for names (keeps words as they are).
    exact_copy: also store the whole value as a keyword in the sub-field `<name>.raw`,
                so the field can be both searched and counted.
    """
    if exact_copy:
        return {"type": "text", "analyzer": analyzer, "fields": {"raw": KEYWORD}}
    return {"type": "text", "analyzer": analyzer}


# "strict": documents with fields not listed here are rejected instead of guessed.
ARTICLES_MAPPING = {
    "dynamic": "strict",
    "properties": {
        "id": KEYWORD,
        "title": text("english", exact_copy=True),
        "abstract": text("english"),
        "keywords": text("english", exact_copy=True),
        "topics": text("english", exact_copy=True),
        "fields": KEYWORD,
        "year": INTEGER,
        "type": KEYWORD,
        "venue": text("english", exact_copy=True),
        "author_names": text("standard"),
        "researcher_ids": KEYWORD,
        "usi_researcher_ids": KEYWORD,
        "institute_ids": KEYWORD,
        "institutes": KEYWORD,
        "partners": text("standard", exact_copy=True),
        "cited_by_count": INTEGER,
        # Kept in the stored document but not searchable: it only feeds the vector.
        "embedding_text": {"type": "text", "index": False},
        # Meaning of the article as a vector, indexed for fast nearest-neighbour search.
        "embedding": {
            "type": "dense_vector",
            "dims": VECTOR_SIZE,
            "index": True,
            "similarity": "cosine",
        },
    },
}

RESEARCHERS_MAPPING = {
    "dynamic": "strict",
    "properties": {
        "id": KEYWORD,
        "full_name": text("standard", exact_copy=True),
        "is_usi": BOOLEAN,
        "has_usi_profile": BOOLEAN,
        "role": KEYWORD,
        "institute_ids": KEYWORD,
        "institutes": KEYWORD,
        "affiliations": text("standard", exact_copy=True),
        "research_interests": text("english"),
        "competence_areas": text("english", exact_copy=True),
        "biography": text("english"),
        # Titles of the researcher's articles: gives searchable text to people without a biography.
        "article_titles": text("english"),
        "article_count": INTEGER,
    },
}
