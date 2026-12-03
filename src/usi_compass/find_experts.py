"""Find Experts using the database exports as local data sources."""

import json
import re
from collections import defaultdict
from pathlib import Path


def read_jsonl(path):
    with path.open(encoding="utf-8") as records:
        return [json.loads(line) for line in records if line.strip()]


class ExportSources:
    """Local stand-in for search, authorship lookup, and profile lookup."""

    def __init__(self, load_directory: Path):
        self.articles = read_jsonl(load_directory / "elasticsearch/articles.jsonl")
        self.authors_by_article = defaultdict(set)
        for authorship in read_jsonl(load_directory / "neo4j/rels_authored.jsonl"):
            if authorship["is_usi"] is True and authorship["researcher_id"]:
                self.authors_by_article[authorship["article_id"]].add(
                    authorship["researcher_id"]
                )
        self.profiles = {
            row["id"]: row
            for row in read_jsonl(load_directory / "mongodb/researchers.jsonl")
        }

    def search_articles(self, topic: str, limit: int):
        terms = set(re.findall(r"\w+", topic.casefold()))
        if not terms:
            return []

        matches = []
        for article in self.articles:
            title = article["title"].casefold()
            text = " ".join(
                [title, article.get("abstract") or "", *article.get("topics", [])]
            ).casefold()
            words = set(re.findall(r"\w+", text))
            if terms <= words:
                title_words = set(re.findall(r"\w+", title))
                matches.append((len(terms & title_words), article))
        matches.sort(key=lambda match: (-match[0], match[1]["id"]))
        return [article for _, article in matches[:limit]]

    def usi_authors(self, article_id: str):
        return self.authors_by_article.get(article_id, ())

    def researcher_profile(self, researcher_id: str):
        return self.profiles.get(researcher_id)


def find_experts(sources, topic: str, article_limit: int = 30):
    """Combine ranked articles, per-article USI authorships, and profiles."""
    matches = defaultdict(list)
    for article in sources.search_articles(topic, article_limit):
        for researcher_id in sources.usi_authors(article["id"]):
            matches[researcher_id].append(article)

    ranked_ids = sorted(matches, key=lambda researcher_id: (-len(matches[researcher_id]), researcher_id))
    return [
        (researcher_id, sources.researcher_profile(researcher_id), matches[researcher_id])
        for researcher_id in ranked_ids
    ]
