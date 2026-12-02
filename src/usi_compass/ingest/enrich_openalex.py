"""Enrich `data/clean/publications.jsonl` with OpenAlex: abstract, citations, topics, authors' institutions.

Writes:
    data/clean/publication_enrichment.jsonl   one row per matched publication
    data/clean/topics.jsonl                   every topic used by those publications
    data/clean/citations.jsonl                citations between publications of our dataset
    data/clean/authorships.jsonl              every author of every matched publication, in order
    data/clean/partner_institutions.jsonl     institutions outside USI that co-authored with us
    data/clean/openalex_authors.jsonl         authors without a USI profile (by OpenAlex author ID)

A publication is matched by DOI, or, without a DOI, by exact (normalized) title among USI works.

Needs a free OpenAlex API key (https://openalex.org/settings/api) in `.env`:
    OPENALEX_API_KEY=...

Usage:
    uv run python -m usi_compass.ingest.enrich_openalex
"""

import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import quote

from dotenv import load_dotenv

from usi_compass.ingest.fetcher import CachedFetcher, PageNotFoundError
from usi_compass.ingest.models import (
    Citation,
    Person,
    Publication,
    PublicationEnrichment,
    PublicationTopic,
    Topic,
)
from usi_compass.ingest.partners import PartnerData
from usi_compass.ingest.scrape_usi import CLEAN_DIR, PROJECT_ROOT, write_jsonl

OPENALEX_API = "https://api.openalex.org"
USI_INSTITUTION_ID = "I57201433"
WORK_FIELDS = "id,display_name,cited_by_count,referenced_works,topics,keywords,abstract_inverted_index,authorships"
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "openalex"

Work = dict[str, Any]


class Match(NamedTuple):
    publication: Publication
    work: Work
    matched_by: str


class OpenAlexClient:
    def __init__(self, fetcher: CachedFetcher) -> None:
        self._fetcher = fetcher

    def work_by_doi(self, doi: str) -> Work | None:
        url = f"{OPENALEX_API}/works/doi:{quote(doi, safe='/')}?select={WORK_FIELDS}"
        try:
            return json.loads(self._fetcher.get_text(url))
        except PageNotFoundError:
            return None

    def usi_work_by_title(self, title: str) -> Work | None:
        query = re.sub(r"[^\w\s]", " ", title)  # commas and colons would break the filter syntax
        url = (
            f"{OPENALEX_API}/works?per-page=5&select={WORK_FIELDS}"
            f"&filter=institutions.id:{USI_INSTITUTION_ID},title.search:{quote(query)}"
        )
        wanted = _normalize_title(title)
        for work in json.loads(self._fetcher.get_text(url)).get("results", []):
            if _normalize_title(work.get("display_name") or "") == wanted:
                return work
        return None


def match_works(publications: list[Publication], client: OpenAlexClient) -> list[Match]:
    matches: list[Match] = []
    matched_work_ids: set[str] = set()
    for index, publication in enumerate(publications, start=1):
        work, matched_by = None, None
        if publication.doi:
            work, matched_by = client.work_by_doi(publication.doi), "doi"
        if work is None:
            work, matched_by = client.usi_work_by_title(publication.title), "title"
        if work is not None and work["id"] not in matched_work_ids:  # one OpenAlex work → one article
            matched_work_ids.add(work["id"])
            matches.append(Match(publication, work, matched_by))
        if index % 100 == 0 or index == len(publications):
            print(f"  {index}/{len(publications)} publications, {len(matches)} matched", flush=True)
    return matches


def topics_of(matches: list[Match]) -> list[Topic]:
    topics: dict[str, Topic] = {}
    for match in matches:
        for raw_topic in match.work.get("topics") or []:
            topic = _to_topic(raw_topic)
            topics.setdefault(topic.id, topic)
    return sorted(topics.values(), key=lambda topic: topic.id)


def citations_within(enrichments: list[PublicationEnrichment]) -> list[Citation]:
    pub_id_by_openalex_id = {enrichment.openalex_id: enrichment.pub_id for enrichment in enrichments}
    citations: set[tuple[str, str]] = set()
    for enrichment in enrichments:
        for referenced in enrichment.referenced_openalex_ids:
            cited_pub_id = pub_id_by_openalex_id.get(referenced)
            if cited_pub_id and cited_pub_id != enrichment.pub_id:
                citations.add((enrichment.pub_id, cited_pub_id))
    return [Citation(citing_pub_id=citing, cited_pub_id=cited) for citing, cited in sorted(citations)]


def _to_enrichment(pub_id: str, work: Work, matched_by: str) -> PublicationEnrichment:
    return PublicationEnrichment(
        pub_id=pub_id,
        openalex_id=_short_id(work["id"]),
        matched_by=matched_by,
        abstract=_abstract_from_inverted_index(work.get("abstract_inverted_index")),
        cited_by_count=work.get("cited_by_count") or 0,
        author_count=len(work.get("authorships") or []),
        keywords=[keyword["display_name"] for keyword in work.get("keywords") or []],
        topics=[
            PublicationTopic(topic_id=_topic_id(topic["id"]), score=topic.get("score") or 0.0)
            for topic in work.get("topics") or []
        ],
        referenced_openalex_ids=[_short_id(reference) for reference in work.get("referenced_works") or []],
    )


def _to_topic(raw_topic: Work) -> Topic:
    return Topic(
        id=_topic_id(raw_topic["id"]),
        name=raw_topic["display_name"],
        subfield=raw_topic["subfield"]["display_name"],
        field=raw_topic["field"]["display_name"],
    )


def _abstract_from_inverted_index(inverted_index: dict[str, list[int]] | None) -> str | None:
    """OpenAlex stores abstracts as {word: [positions]}; rebuild the running text."""
    if not inverted_index:
        return None
    positioned_words = [(position, word) for word, positions in inverted_index.items() for position in positions]
    return " ".join(word for _, word in sorted(positioned_words))


def _short_id(openalex_url: str) -> str:
    return openalex_url.rsplit("/", 1)[-1]


def _topic_id(openalex_url: str) -> str:
    return f"topic:{_short_id(openalex_url)}"


def _normalize_title(title: str) -> str:
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", ascii_title.lower()).strip()


def _read_publications(path: Path) -> list[Publication]:
    with path.open(encoding="utf-8") as file:
        return [Publication.model_validate_json(line) for line in file if line.strip()]


def _read_people(path: Path) -> dict[str, Person]:
    with path.open(encoding="utf-8") as file:
        people = [Person.model_validate_json(line) for line in file if line.strip()]
    return {person.id: person for person in people}


def main() -> None:
    publications = _read_publications(CLEAN_DIR / "publications.jsonl")
    print(f"Enriching {len(publications)} publications from OpenAlex…", flush=True)

    load_dotenv(PROJECT_ROOT / ".env")
    api_key = os.environ.get("OPENALEX_API_KEY")
    if not api_key:
        print("Warning: no OPENALEX_API_KEY in .env; the shared anonymous budget allows ~1,000 requests/day.")
    fetcher = CachedFetcher(
        RAW_DIR,
        min_interval_seconds=0.15,
        max_retries=6,
        secret_params={"api_key": api_key} if api_key else None,
    )
    try:
        matches = match_works(publications, OpenAlexClient(fetcher))
    finally:
        fetcher.close()
    enrichments = [_to_enrichment(match.publication.id, match.work, match.matched_by) for match in matches]
    topics = topics_of(matches)
    citations = citations_within(enrichments)
    people = _read_people(CLEAN_DIR / "people.jsonl")
    partners = PartnerData()
    for match in matches:
        partners.add_article(match.publication, match.work, people)
    partners.finish()

    write_jsonl(enrichments, CLEAN_DIR / "publication_enrichment.jsonl")
    write_jsonl(topics, CLEAN_DIR / "topics.jsonl")
    write_jsonl(citations, CLEAN_DIR / "citations.jsonl")
    write_jsonl(partners.authorships, CLEAN_DIR / "authorships.jsonl")
    write_jsonl(sorted(partners.institutions.values(), key=lambda i: i.id), CLEAN_DIR / "partner_institutions.jsonl")
    write_jsonl(sorted(partners.openalex_authors.values(), key=lambda r: r.id), CLEAN_DIR / "openalex_authors.jsonl")

    by_doi = sum(1 for enrichment in enrichments if enrichment.matched_by == "doi")
    with_abstract = sum(1 for enrichment in enrichments if enrichment.abstract)
    print(
        f"\nMatched {len(enrichments)}/{len(publications)} ({by_doi} by DOI, {len(enrichments) - by_doi} by title); "
        f"{with_abstract} with abstract; {len(topics)} topics; {len(citations)} internal citations; "
        f"{fetcher.network_requests} network requests"
    )
    print(
        f"Authorships: {len(partners.authorships)}; USI authors recognised in OpenAlex: "
        f"{partners.usi_authors_matched}/{partners.usi_authors_total}; "
        f"partner institutions: {len(partners.institutions)} ({partners.rolled_up} sub-units rolled up); "
        f"OpenAlex authors: {len(partners.openalex_authors)}"
    )


if __name__ == "__main__":
    main()
