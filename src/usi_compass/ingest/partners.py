"""Turn OpenAlex authorships into authorships, partner institutions and external researchers.

The hard step is recognising our own researchers in the OpenAlex author list, so that their
affiliations (e.g. a USI professor also at Politecnico di Milano) are not counted as partners.
It only compares names within one article: the USI site's "Lanza M." or the profile's full
"Michele Lanza" against OpenAlex's "Michele Lanza", among the few authors of that article.
"""

import re
import unicodedata
from typing import Any

from usi_compass.ingest.models import (
    Authorship,
    ExternalResearcher,
    PartnerInstitution,
    Person,
    Publication,
)

Work = dict[str, Any]

# USI and its joint institute IDSIA (USI-SUPSI) are the home side, never partners.
INTERNAL_INSTITUTION_IDS = {"I57201433", "I2614128279"}
_INTERNAL_NAME = re.compile(r"Southern Switzerland|SUPSI", re.IGNORECASE)


class PartnerData:
    def __init__(self) -> None:
        self.authorships: list[Authorship] = []
        self.institutions: dict[str, PartnerInstitution] = {}
        self.external_researchers: dict[str, ExternalResearcher] = {}
        self.usi_authors_total = 0
        self.usi_authors_matched = 0

    def add_article(self, publication: Publication, work: Work, people: dict[str, Person]) -> None:
        raw_authorships = work.get("authorships") or []
        matched = _match_usi_authors(publication, raw_authorships, people)
        self.usi_authors_total += sum(1 for author in publication.authors if author.person_id)
        self.usi_authors_matched += len(matched)

        for position, raw in enumerate(raw_authorships, start=1):
            author = raw.get("author") or {}
            institutions = raw.get("institutions") or []
            person_id = matched.get(position - 1)
            is_usi = person_id is not None or any(_is_internal(institution) for institution in institutions)
            partner_ids = [] if is_usi else [self._add_institution(institution) for institution in institutions]
            openalex_author_id = _short_id(author["id"]) if author.get("id") else None
            orcid = author.get("orcid")
            name = author.get("display_name") or ""

            self.authorships.append(
                Authorship(
                    pub_id=publication.id,
                    position=position,
                    name=name,
                    person_id=person_id,
                    openalex_author_id=openalex_author_id,
                    orcid=orcid,
                    is_usi=is_usi,
                    partner_ids=partner_ids,
                )
            )
            if not is_usi and openalex_author_id:
                self._add_external_researcher(openalex_author_id, name, orcid, partner_ids)

    def _add_institution(self, raw: Work) -> str:
        openalex_id = _short_id(raw["id"])
        institution_id = f"inst:{openalex_id}"
        self.institutions.setdefault(
            institution_id,
            PartnerInstitution(
                id=institution_id,
                name=raw["display_name"],
                country_code=raw.get("country_code"),
                type=raw.get("type"),
                ror=raw.get("ror"),
                openalex_id=openalex_id,
            ),
        )
        return institution_id

    def _add_external_researcher(self, openalex_author_id: str, name: str, orcid: str | None, partner_ids: list[str]) -> None:
        researcher_id = f"ext:{openalex_author_id}"
        existing = self.external_researchers.get(researcher_id)
        if existing is None:
            self.external_researchers[researcher_id] = ExternalResearcher(
                id=researcher_id, name=name, orcid=orcid, partner_ids=partner_ids
            )
        else:
            existing.partner_ids.extend(pid for pid in partner_ids if pid not in existing.partner_ids)


def _match_usi_authors(publication: Publication, raw_authorships: list[Work], people: dict[str, Person]) -> dict[int, str]:
    """Map OpenAlex author index → our person_id, for the USI authors of this article."""
    openalex_names = [_tokens((raw.get("author") or {}).get("display_name") or "") for raw in raw_authorships]
    matched: dict[int, str] = {}
    for usi_position, author in enumerate(publication.authors):
        if author.person_id is None:
            continue
        profile = people.get(author.person_id)
        candidates = [
            index
            for index, tokens in enumerate(openalex_names)
            if index not in matched
            and (_same_full_name(profile, tokens) or _same_surname_and_initial(author.name, tokens))
        ]
        if candidates:
            best = min(candidates, key=lambda index: abs(index - usi_position))  # prefer the same author position
            matched[best] = author.person_id
    return matched


def _same_full_name(profile: Person | None, openalex_tokens: list[str]) -> bool:
    return profile is not None and set(_tokens(profile.name)) == set(openalex_tokens)


def _same_surname_and_initial(usi_site_name: str, openalex_tokens: list[str]) -> bool:
    """USI site names look like "Riva F. M." or "Di Nitto E.": surname words, then initials."""
    words = usi_site_name.replace(".", ". ").split()
    surname = _tokens(" ".join(word for word in words if not word.endswith(".")))
    initials = [word[0].lower() for word in words if word.endswith(".")]
    if not surname or not openalex_tokens:
        return False
    surname_found = all(token in openalex_tokens for token in surname)
    first_name_tokens = [token for token in openalex_tokens if token not in surname]
    initial_ok = not initials or not first_name_tokens or first_name_tokens[0][0] == initials[0]
    return surname_found and initial_ok


def _is_internal(raw_institution: Work) -> bool:
    return (
        _short_id(raw_institution["id"]) in INTERNAL_INSTITUTION_IDS
        or bool(_INTERNAL_NAME.search(raw_institution.get("display_name") or ""))
    )


def _tokens(name: str) -> list[str]:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.findall(r"[a-z]+", ascii_name)


def _short_id(openalex_url: str) -> str:
    return openalex_url.rsplit("/", 1)[-1]
