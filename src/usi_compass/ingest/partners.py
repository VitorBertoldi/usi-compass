"""Turn OpenAlex authorships into authorships, partner institutions and OpenAlex authors.

The hard step is recognising our own researchers in the OpenAlex author list, so that their
affiliations (e.g. a USI professor also at Politecnico di Milano) are not counted as partners.
It only compares names within one article: the USI site's "Lanza M." or the profile's full
"Michele Lanza" against OpenAlex's "Michele Lanza", among the few authors of that article.

Institutions are cleaned with OpenAlex's hierarchy ("lineage", the institution and its parents):
- anything under USI or IDSIA (e.g. the Institute for Research in Biomedicine), IRSOL and SUPSI
  is USI's side, never a partner;
- a sub-unit is rolled up into its parent when exactly one parent is itself a partner in our data
  (ETH's "Seminar for Applied Mathematics" → ETH Zurich). Joint units with several parents stay as they are.
"""

import re
import unicodedata
from typing import Any

from usi_compass.ingest.models import (
    Authorship,
    OpenAlexAuthor,
    PartnerInstitution,
    Person,
    Publication,
)

Work = dict[str, Any]

USI_ID, IDSIA_ID, IRSOL_ID = "I57201433", "I2614128279", "I4210154335"
INTERNAL_INSTITUTION_IDS = {USI_ID, IDSIA_ID, IRSOL_ID}
_INTERNAL_NAME = re.compile(r"Southern Switzerland|SUPSI", re.IGNORECASE)


class PartnerData:
    """Collect every article first, then `finish()` resolves institutions and builds the records."""

    def __init__(self) -> None:
        self._articles: list[tuple[Publication, list[Work], dict[int, str]]] = []
        self._raw_institutions: dict[str, Work] = {}
        self.authorships: list[Authorship] = []
        self.institutions: dict[str, PartnerInstitution] = {}
        self.openalex_authors: dict[str, OpenAlexAuthor] = {}
        self._usi_votes: dict[str, list[bool]] = {}
        self._authorship_by_key: dict[tuple[str, str], Authorship] = {}
        self.duplicate_authors = 0
        self.usi_authors_total = 0
        self.usi_authors_matched = 0
        self.rolled_up = 0

    def add_article(self, publication: Publication, work: Work, people: dict[str, Person]) -> None:
        raw_authorships = work.get("authorships") or []
        matched = _match_usi_authors(publication, raw_authorships, people)
        self.usi_authors_total += sum(1 for author in publication.authors if author.person_id)
        self.usi_authors_matched += len(matched)
        self._articles.append((publication, raw_authorships, matched))
        for raw in raw_authorships:
            for institution in raw.get("institutions") or []:
                self._raw_institutions.setdefault(_short_id(institution["id"]), institution)

    def finish(self) -> None:
        partner_of = self._resolve_partners()
        for publication, raw_authorships, matched in self._articles:
            for position, raw in enumerate(raw_authorships, start=1):
                self._add_authorship(publication, position, raw, matched.get(position - 1), partner_of)

    def _resolve_partners(self) -> dict[str, str | None]:
        """OpenAlex institution ID → our partner ID, or None when it is USI's side."""
        external = {oa_id for oa_id, raw in self._raw_institutions.items() if not _is_internal(raw)}
        partner_of: dict[str, str | None] = {}
        for oa_id, raw in self._raw_institutions.items():
            if oa_id not in external:
                partner_of[oa_id] = None
                continue
            parents_in_data = [p for p in _lineage(raw) if p != oa_id and p in external]
            target = parents_in_data[0] if len(parents_in_data) == 1 else oa_id
            self.rolled_up += target != oa_id
            partner_of[oa_id] = self._add_institution(self._raw_institutions[target])
        return partner_of

    def _add_authorship(
        self, publication: Publication, position: int, raw: Work, person_id: str | None, partner_of: dict[str, str | None]
    ) -> None:
        author = raw.get("author") or {}
        institution_ids = [_short_id(institution["id"]) for institution in raw.get("institutions") or []]
        is_usi = person_id is not None or any(partner_of[oa_id] is None for oa_id in institution_ids)
        partner_ids = [] if is_usi else list(dict.fromkeys(pid for oa_id in institution_ids if (pid := partner_of[oa_id])))
        openalex_author_id = _short_id(author["id"]) if author.get("id") else None
        researcher_id = person_id or (f"oa:{openalex_author_id}" if openalex_author_id else None)
        name = author.get("display_name") or ""

        previous = self._authorship_by_key.get((publication.id, researcher_id)) if researcher_id else None
        if previous is not None:
            # OpenAlex sometimes lists one person twice on an article: keep one authorship (first position).
            previous.is_usi = previous.is_usi or is_usi
            previous.partner_ids = [] if previous.is_usi else list(dict.fromkeys(previous.partner_ids + partner_ids))
            self.duplicate_authors += 1
            return

        authorship = Authorship(
            pub_id=publication.id,
            position=position,
            name=name,
            researcher_id=researcher_id,
            person_id=person_id,
            openalex_author_id=openalex_author_id,
            orcid=author.get("orcid"),
            is_usi=is_usi,
            partner_ids=partner_ids,
        )
        self.authorships.append(authorship)
        if researcher_id:
            self._authorship_by_key[(publication.id, researcher_id)] = authorship
        if person_id is None and researcher_id:
            self._add_openalex_author(researcher_id, name, author.get("orcid"), is_usi, partner_ids)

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

    def _add_openalex_author(
        self, researcher_id: str, name: str, orcid: str | None, is_usi: bool, partner_ids: list[str]
    ) -> None:
        votes = self._usi_votes.setdefault(researcher_id, [])
        votes.append(is_usi)
        existing = self.openalex_authors.get(researcher_id)
        if existing is None:
            existing = OpenAlexAuthor(id=researcher_id, name=name, orcid=orcid, is_usi=is_usi, partner_ids=[])
            self.openalex_authors[researcher_id] = existing
        existing.is_usi = sum(votes) > len(votes) / 2  # USI on most of their articles with us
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
    return bool(INTERNAL_INSTITUTION_IDS & set(_lineage(raw_institution))) or bool(
        _INTERNAL_NAME.search(raw_institution.get("display_name") or "")
    )


def _lineage(raw_institution: Work) -> list[str]:
    return [_short_id(url) for url in raw_institution.get("lineage") or [raw_institution["id"]]]


def _tokens(name: str) -> list[str]:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.findall(r"[a-z]+", ascii_name)


def _short_id(openalex_url: str) -> str:
    return openalex_url.rsplit("/", 1)[-1]
