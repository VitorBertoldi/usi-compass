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
        self.all_authors_by_article = defaultdict(set)
        self.articles_by_researcher = defaultdict(set)

        for authorship in read_jsonl(load_directory / "neo4j/rels_authored.jsonl"):
            researcher_id = authorship["researcher_id"]
            if not researcher_id:
                continue

            article_id = authorship["article_id"]
            self.all_authors_by_article[article_id].add(researcher_id)
            self.articles_by_researcher[researcher_id].add(article_id)

            if authorship["is_usi"] is True:
                self.authors_by_article[article_id].add(researcher_id)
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

    def coauthors(self, researcher_id: str, limit: int = 10):
        shared_counts = defaultdict(int)

        for article_id in self.articles_by_researcher.get(researcher_id, ()):
            for coauthor_id in self.all_authors_by_article[article_id]:
                if coauthor_id != researcher_id:
                    shared_counts[coauthor_id] += 1

        return sorted(
            shared_counts.items(),
            key=lambda item: (-item[1], item[0]),
        )[:limit]

    def related_articles(self, article_id: str, exclude_ids, limit: int = 5):
        source = next(
            (article for article in self.articles if article["id"] == article_id),
            None,
        )
        if source is None:
            return []

        source_topics = set(source.get("topics") or [])
        if not source_topics:
            return []

        excluded = set(exclude_ids) | {article_id}
        matches = []

        for article in self.articles:
            if article["id"] in excluded:
                continue

            shared_topics = source_topics.intersection(article.get("topics") or [])
            if shared_topics:
                matches.append((article, sorted(shared_topics)))

        matches.sort(
            key=lambda match: (
                -len(match[1]),
                -(match[0].get("year") or 0),
                match[0]["id"],
            )
        )
        return matches[:limit]


def find_experts(sources, topic: str, article_limit: int = 30):
    """Combine ranked articles, per-article USI authorships, and profiles."""
    return rank_experts(sources, sources.search_articles(topic, article_limit))


def rank_experts(sources, articles, *, authors_for_article=None):
    """Rank USI authors by their contributions to the supplied articles."""
    if authors_for_article is None:
        authors_for_article = sources.usi_authors
    matches = defaultdict(list)
    for article in articles:
        for researcher_id in authors_for_article(article["id"]):
            matches[researcher_id].append(article)

    ranked_ids = sorted(matches, key=lambda researcher_id: (-len(matches[researcher_id]), researcher_id))
    return [
        (researcher_id, sources.researcher_profile(researcher_id), matches[researcher_id])
        for researcher_id in ranked_ids
    ]
