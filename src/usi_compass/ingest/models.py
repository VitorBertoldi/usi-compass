"""The data contract: one model per entity, shared by every loader.

IDs are prefixed strings that stay identical across Neo4j, MongoDB and Elasticsearch:
`unit:<n>` (department), `person:<hash>`, `pub:<n>`, `project:<n>`, `topic:<openalex id>`.
"""

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PersonRef(Record):
    """A person mentioned on another page. `person_id` is None when the person has no USI profile."""

    person_id: str | None
    name: str
    role: str | None = None


class OrgUnitRef(Record):
    unit_id: str
    name: str


class PersonRole(Record):
    unit_id: str
    unit_name: str
    title: str | None


class Person(Record):
    id: str
    name: str
    url: str
    faculty_role: str
    roles: list[PersonRole]
    biography: str | None
    research_interests: str | None
    competence_areas: list[str]


class Department(Record):
    """The Faculty of Informatics (`kind="faculty"`) or one of its institutes (`parent_id` = the faculty)."""

    id: str
    name: str
    acronym: str | None
    kind: Literal["faculty", "institute"]
    parent_id: str | None
    description: str | None
    url: str


class Project(Record):
    id: str
    acronym: str | None
    title: str
    url: str
    people: list[PersonRef]
    start_date: date | None
    end_date: date | None
    funding_sources: str | None
    status: str | None
    category: str | None
    org_units: list[OrgUnitRef]
    snsf_grant_number: int | None


class ProjectFunding(Record):
    """What the SNSF open data adds to a USI project. Joined to `Project` by `project_id`."""

    project_id: str
    grant_number: int
    amount_chf: float | None
    abstract: str | None
    keywords: list[str]
    funding_instrument: str | None
    main_discipline: str | None
    discipline_area: str | None
    responsible_applicant: str | None


class Publication(Record):
    id: str
    title: str
    url: str
    authors: list[PersonRef]
    publication_type: str | None
    year: int | None
    language: str | None
    venue: str | None
    doi: str | None


class Topic(Record):
    """An OpenAlex topic, with its place in the OpenAlex hierarchy (topic → subfield → field)."""

    id: str
    name: str
    subfield: str
    field: str


class PublicationTopic(Record):
    topic_id: str
    score: float


class PublicationEnrichment(Record):
    """What OpenAlex adds to a USI publication. Joined to `Publication` by `pub_id`."""

    pub_id: str
    openalex_id: str
    matched_by: Literal["doi", "title"]
    abstract: str | None
    cited_by_count: int
    keywords: list[str]
    topics: list[PublicationTopic]
    referenced_openalex_ids: list[str]


class Citation(Record):
    """`citing` cites `cited`; both are publications in our dataset."""

    citing_pub_id: str
    cited_pub_id: str


class PartnerInstitution(Record):
    """An institution outside USI that our articles are co-authored with (from OpenAlex)."""

    id: str
    name: str
    country_code: str | None
    type: str | None
    ror: str | None
    openalex_id: str


class Authorship(Record):
    """One author of one article matched in OpenAlex, in author order.

    `person_id` is set when the author is one of our USI researchers.
    `is_usi` also covers USI authors without a profile (affiliated with USI or SUPSI in OpenAlex).
    `partner_ids` are the author's institutions for this article; always empty for USI authors,
    so a USI professor's second affiliation is never counted as a partner.
    """

    pub_id: str
    position: int
    name: str
    person_id: str | None
    openalex_author_id: str | None
    orcid: str | None
    is_usi: bool
    partner_ids: list[str]


class ExternalResearcher(Record):
    """A co-author from outside USI, identified by their OpenAlex author ID."""

    id: str
    name: str
    orcid: str | None
    partner_ids: list[str]
