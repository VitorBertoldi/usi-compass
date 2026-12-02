"""Scrape the Faculty of Informatics from search.usi.ch into `data/clean/*.jsonl`.

Usage:
    uv run python -m usi_compass.ingest.scrape_usi            # everything
    uv run python -m usi_compass.ingest.scrape_usi --limit 5  # quick smoke test
    uv run python -m usi_compass.ingest.scrape_usi --only departments projects
"""

import argparse
from collections.abc import Callable, Iterable
from pathlib import Path

from pydantic import BaseModel

from usi_compass.ingest import usi_parsers
from usi_compass.ingest.dedupe import merge_duplicates
from usi_compass.ingest.fetcher import CachedFetcher
from usi_compass.ingest.models import Department, Person, Project, Publication

FACULTY_URL = "https://search.usi.ch/en/faculties/3/faculty-of-informatics"
FACULTY_ID = "unit:faculty-3"
# Cross-faculty Law Institute: listed under Informatics but no Informatics people, articles or projects.
EXCLUDED_DEPARTMENT_IDS = {"unit:50"}
# people last: it also scrapes USI profiles linked from publications but missing from the Informatics listing
ENTITIES = ("departments", "projects", "publications", "people")
LINKED_PERSON_ROLE = "Not listed in the Faculty of Informatics"

PROJECT_ROOT = Path(__file__).resolve().parents[3]
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "usi"
CLEAN_DIR = PROJECT_ROOT / "data" / "clean"


class Scraper:
    def __init__(self, fetcher: CachedFetcher, limit: int | None) -> None:
        self._fetcher = fetcher
        self._limit = limit
        self.failures: list[tuple[str, str]] = []

    def departments(self) -> list[Department]:
        institute_urls = usi_parsers.detail_urls(self._listing("organisational-units"), "organisational-units")
        departments = self._parse_all(
            [FACULTY_URL, *institute_urls],
            lambda html, url: usi_parsers.parse_department(html, url, FACULTY_ID),
            "departments",
        )
        return [department for department in departments if department.id not in EXCLUDED_DEPARTMENT_IDS]

    def people(self) -> list[Person]:
        roles_by_url = usi_parsers.people_with_faculty_role(self._listing("people"))
        listed = self._parse_all(
            list(roles_by_url),
            lambda html, url: usi_parsers.parse_person(html, url, roles_by_url[url]),
            "people",
        )
        listed_ids = {person.id for person in listed}
        linked_urls = [
            f"https://search.usi.ch/en/people/{person_id.removeprefix('person:')}/"
            for person_id in sorted(_person_ids_in_publications() - listed_ids)
        ]
        linked = self._parse_all(
            linked_urls,
            lambda html, url: usi_parsers.parse_person(html, url, LINKED_PERSON_ROLE),
            "linked people",
        )
        return listed + linked

    def projects(self) -> list[Project]:
        urls = usi_parsers.detail_urls(self._listing("projects"), "projects")
        return self._parse_all(urls, usi_parsers.parse_project, "projects")

    def publications(self) -> list[Publication]:
        urls = usi_parsers.detail_urls(self._listing("publications"), "publications")
        publications = self._parse_all(urls, usi_parsers.parse_publication, "publications")
        merged = merge_duplicates(publications)
        print(f"  merged {len(publications) - len(merged)} duplicate entries", flush=True)
        return merged

    def _listing(self, tab: str) -> str:
        return self._fetcher.get_text(f"{FACULTY_URL}/{tab}")

    def _parse_all[T](self, urls: list[str], parse: Callable[[str, str], T], label: str) -> list[T]:
        selected = urls[: self._limit] if self._limit else urls
        records: list[T] = []
        for index, url in enumerate(selected, start=1):
            try:
                records.append(parse(self._fetcher.get_text(url), url))
            except Exception as error:  # noqa: BLE001 — one broken page must not stop the crawl
                self.failures.append((url, f"{type(error).__name__}: {error}"))
            if index % 50 == 0 or index == len(selected):
                print(f"  {label}: {index}/{len(selected)}", flush=True)
        return records


def _person_ids_in_publications() -> set[str]:
    path = CLEAN_DIR / "publications.jsonl"
    if not path.exists():
        return set()
    with path.open(encoding="utf-8") as file:
        publications = [Publication.model_validate_json(line) for line in file if line.strip()]
    return {author.person_id for publication in publications for author in publication.authors if author.person_id}


def write_jsonl(records: Iterable[BaseModel], path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8") as file:
        for record in records:
            file.write(record.model_dump_json() + "\n")
            count += 1
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", nargs="+", choices=ENTITIES, default=list(ENTITIES))
    parser.add_argument("--limit", type=int, default=None, help="max detail pages per entity")
    args = parser.parse_args()

    fetcher = CachedFetcher(RAW_DIR)
    scraper = Scraper(fetcher, args.limit)
    try:
        for entity in args.only:
            print(f"Scraping {entity}…", flush=True)
            records = getattr(scraper, entity)()
            written = write_jsonl(records, CLEAN_DIR / f"{entity}.jsonl")
            print(f"  wrote {written} {entity}", flush=True)
    finally:
        fetcher.close()

    print(f"\nNetwork requests: {fetcher.network_requests}. Failures: {len(scraper.failures)}")
    for url, reason in scraper.failures[:20]:
        print(f"  FAILED {url}\n    {reason}")


if __name__ == "__main__":
    main()
