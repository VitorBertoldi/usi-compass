"""Fold duplicate portal entries of the same article into one record.

The USI portal sometimes lists one article twice (e.g. once per USI author who registered it).
Two entries are the same article when they share a DOI, or the same title in the same year,
or the same title, type and authors at most one year apart with no conflicting venue
(a book listed twice, or an article listed at its online date and again at its print date).
Otherwise the same title is kept apart: usually a conference paper and its journal version,
or the same work presented at two different venues.
"""

import re
import unicodedata

from usi_compass.ingest.models import PersonRef, Publication


def merge_duplicates(publications: list[Publication]) -> list[Publication]:
    groups = _group_duplicates(publications)
    merged = [_merge(group) for group in groups]
    return sorted(merged, key=lambda publication: _numeric_id(publication.id))


def _group_duplicates(publications: list[Publication]) -> list[list[Publication]]:
    """Union-find over the two keys, so A~B by DOI and B~C by title+year end up in one group."""
    parent = list(range(len(publications)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    first_index_by_key: dict[tuple[str, ...], int] = {}
    for index, publication in enumerate(publications):
        keys = [("title", normalize_title(publication.title), str(publication.year))]
        if publication.doi:
            keys.append(("doi", publication.doi))
        for key in keys:
            if key in first_index_by_key:
                parent[find(index)] = find(first_index_by_key[key])
            else:
                first_index_by_key[key] = index

    indexes_by_title: dict[str, list[int]] = {}
    for index, publication in enumerate(publications):
        indexes_by_title.setdefault(normalize_title(publication.title), []).append(index)
    for indexes in indexes_by_title.values():
        for position, first in enumerate(indexes):
            for second in indexes[position + 1 :]:
                if _same_work_other_year(publications[first], publications[second]):
                    parent[find(second)] = find(first)

    groups: dict[int, list[Publication]] = {}
    for index, publication in enumerate(publications):
        groups.setdefault(find(index), []).append(publication)
    return list(groups.values())


def _same_work_other_year(first: Publication, second: Publication) -> bool:
    """Same title already known; also require same type and authors, close years and no conflicting venue."""
    if first.year is None or second.year is None or abs(first.year - second.year) > 1:
        return False
    venues_conflict = bool(first.venue and second.venue and first.venue != second.venue)
    return (
        first.publication_type == second.publication_type
        and _author_surnames(first) == _author_surnames(second)
        and not venues_conflict
    )


def _author_surnames(publication: Publication) -> list[str]:
    """USI portal names look like "Pezzè M.": the first word is the surname."""
    return sorted(normalize_title(author.name).split()[0] for author in publication.authors if author.name.strip())


def _merge(group: list[Publication]) -> Publication:
    if len(group) == 1:
        return group[0]
    # Keep the entry with the most linked USI authors; ties go to the oldest (lowest) ID.
    canonical = max(group, key=lambda p: (sum(1 for a in p.authors if a.person_id), -_numeric_id(p.id)))
    others = [publication for publication in group if publication is not canonical]

    person_id_by_name = {
        _normalize_name(author.name): author.person_id for other in others for author in other.authors if author.person_id
    }
    authors = [
        author
        if author.person_id
        else PersonRef(person_id=person_id_by_name.get(_normalize_name(author.name)), name=author.name, role=author.role)
        for author in canonical.authors
    ]
    return canonical.model_copy(
        update={
            "authors": authors,
            "doi": canonical.doi or next((p.doi for p in others if p.doi), None),
            "venue": canonical.venue or next((p.venue for p in others if p.venue), None),
            "merged_ids": sorted((p.id for p in others), key=_numeric_id),
        }
    )


def normalize_title(title: str) -> str:
    title = re.sub(r"['’`]", "", title)  # "PMAA'14" and "PMAA’14" must compare equal
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", ascii_title.lower()).strip()


def _normalize_name(name: str) -> str:
    return normalize_title(name)


def _numeric_id(publication_id: str) -> int:
    return int(publication_id.split(":", 1)[1])
