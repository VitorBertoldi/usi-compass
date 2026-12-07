"""Run every search function with example inputs and save the results as JSON.

The saved files show what each search returns and can be compared between runs.
Elasticsearch must be running with both indices loaded.

Run from the project root:
    uv run python -m usi_compass.es_search.run_queries
"""

import json

from elasticsearch import ConnectionError as ESConnectionError

from usi_compass.es_search import queries
from usi_compass.es_search.config import ES_URL, RESULTS_DIR

# (search function, example parameters), chosen to show what each search does best.
EXAMPLES = [
    # Words + filters: recent journal articles only.
    (
        queries.search_articles,
        {"text": "neural networks", "year_from": 2015, "types": ["Journal Article"]},
    ),
    # Deliberate typos: still finds machine learning researchers.
    (queries.find_researchers, {"text": "machne lerning"}),
    # Articles similar to a networks-on-chip paper.
    (queries.similar_articles, {"article_id": "pub:16275"}),
    # A question that shares almost no words with the article titles.
    (
        queries.semantic_search,
        {"question": "how can computers understand human language?"},
    ),
    # Words and meaning together.
    (queries.hybrid_search, {"text": "testing software with machine learning"}),
    # Who works most on a topic.
    (queries.experts_for_topic, {"text": "reinforcement learning"}),
    # How a topic grows over the years.
    (queries.topic_trend, {"text": "deep learning"}),
]


def main() -> None:
    try:
        queries.client().info()
    except ESConnectionError:
        raise SystemExit(
            f"Elasticsearch is not reachable at {ES_URL}. Is the container running?"
        ) from None

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    for function, parameters in EXAMPLES:
        results = function(**parameters)
        output = {
            "function": function.__name__,
            "parameters": parameters,
            "results": results,
        }
        path = RESULTS_DIR / f"{function.__name__}.json"
        path.write_text(
            json.dumps(output, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(f"{function.__name__}: {len(results)} results -> {path.name}")


if __name__ == "__main__":
    main()
