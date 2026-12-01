"""Turn search.usi.ch listing and detail pages into model objects."""

import re
from datetime import date, datetime

from selectolax.lexbor import LexborHTMLParser

from usi_compass.ingest.html_page import (
    DetailPage,
    node_text,
    numeric_id_from_url,
    person_id_from_url,
)
from usi_compass.ingest.models import (
    Department,
    OrgUnitRef,
    Person,
    PersonRole,
    Project,
    Publication,
)

VENUE_LABELS = ("Journal", "Conference", "Book title", "Book", "Series", "Publisher", "School")
# "(SYS)" → SYS; "(IDSIA USI-SUPSI)" → IDSIA (the first word is the acronym)
_ACRONYM_SUFFIX = re.compile(r"\(([A-Z][A-Za-z0-9-]*)(?: [^)]*)?\)\s*$")


# ---------- listing pages ----------


def detail_urls(listing_html: str, path_segment: str) -> list[str]:
    """Unique detail-page URLs (e.g. `/en/courses/<n>/…`) in page order."""
    pattern = re.compile(rf"^https://search\.usi\.ch/en/{path_segment}/[0-9a-f]+(/|$)")
    tree = LexborHTMLParser(listing_html)
    urls: list[str] = []
    for link in tree.css("a"):
        href = link.attributes.get("href") or ""
        if pattern.match(href) and href not in urls:
            urls.append(href)
    return urls


def people_with_faculty_role(listing_html: str) -> dict[str, str]:
    """Person URL → role heading it is listed under (Full Professor, Ph.D. Student, …).

    A person listed under several headings keeps the first (most senior) one.
    """
    tree = LexborHTMLParser(listing_html)
    roles: dict[str, str] = {}
    current_heading: str | None = None
    for node in tree.css("h3, a"):
        if node.tag == "h3":
            current_heading = node_text(node)
            continue
        href = node.attributes.get("href") or ""
        if current_heading and person_id_from_url(href) and href not in roles:
            roles[href] = current_heading
    return roles


# ---------- detail pages ----------


def parse_person(html: str, url: str, faculty_role: str) -> Person:
    page = DetailPage(html)
    return Person(
        id=_required(person_id_from_url(url), url),
        name=page.title,
        url=url,
        faculty_role=faculty_role,
        roles=_person_roles(page),
        biography=page.section_text("Biography"),
        research_interests=page.section_text("Research"),
        competence_areas=page.section_list_items("Competence areas"),
    )


def parse_department(html: str, url: str, faculty_id: str) -> Department:
    page = DetailPage(html)
    department_id = unit_id_from_url(url)
    if department_id is None:
        raise ValueError(f"Not a department URL: {url}")
    name, acronym = split_acronym(page.title)
    is_faculty = department_id == faculty_id
    return Department(
        id=department_id,
        name=name,
        acronym=acronym,
        kind="faculty" if is_faculty else "institute",
        parent_id=None if is_faculty else faculty_id,
        description=page.section_text("Description"),
        url=url,
    )


def parse_project(html: str, url: str) -> Project:
    page = DetailPage(html)
    acronym = page.value_text("Acronym")
    title = page.title
    if acronym and title.startswith(f"{acronym} -"):
        title = title.removeprefix(f"{acronym} -").strip()
    return Project(
        id=f"project:{numeric_id_from_url(url, 'projects')}",
        acronym=acronym,
        title=title,
        url=url,
        people=page.people_in_charge(),
        start_date=_to_date(page.value_text("Start date")),
        end_date=_to_date(page.value_text("End date")),
        funding_sources=page.value_text("Funding sources"),
        status=page.value_text("Status"),
        category=_clean_category(page.value_text("Category")),
        org_units=[
            OrgUnitRef(unit_id=unit_id, name=name)
            for href, name in page.section_links("Organizational units")
            if (unit_id := unit_id_from_url(href))
        ],
        snsf_grant_number=_snsf_grant_number(html),
    )


_SNSF_GRANT_URL = re.compile(r"data\.snf\.ch/grants/grant/(\d+)")


def _snsf_grant_number(html: str) -> int | None:
    """SNSF-funded projects link to their grant page on data.snf.ch (once per page)."""
    match = _SNSF_GRANT_URL.search(html)
    return int(match.group(1)) if match else None


def parse_publication(html: str, url: str) -> Publication:
    page = DetailPage(html)
    venue = next((text for label in VENUE_LABELS if (text := page.value_text(label))), None)
    doi = page.value_text("DOI")
    return Publication(
        id=f"pub:{numeric_id_from_url(url, 'publications')}",
        title=page.title,
        url=url,
        authors=page.inline_people("Authors"),
        publication_type=page.value_text("Type"),
        year=_to_int(page.value_text("Year")),
        language=page.value_text("Language"),
        venue=venue,
        doi=doi.lower() if doi else None,
    )


def unit_id_from_url(url: str) -> str | None:
    if match := re.search(r"/faculties/(\d+)/", url):
        return f"unit:faculty-{match.group(1)}"
    if match := re.search(r"/organisational-units/(\d+)/", url):
        return f"unit:{match.group(1)}"
    return None


# ---------- helpers ----------


def _person_roles(page: DetailPage) -> list[PersonRole]:
    section = page.section("Roles")
    if section is None:
        return []
    roles: list[PersonRole] = []
    for item in section.css("div.section_item"):
        link = item.css_first("a")
        if link is None:
            continue
        unit_id = unit_id_from_url(link.attributes.get("href") or "")
        unit_name = node_text(link)
        if unit_id is None or unit_name is None:
            continue
        titles = [
            text for paragraph in item.css("p") if paragraph.css_first("a") is None and (text := node_text(paragraph))
        ]
        roles.append(PersonRole(unit_id=unit_id, unit_name=unit_name, title=", ".join(titles) or None))
    return roles


def split_acronym(name: str) -> tuple[str, str | None]:
    match = _ACRONYM_SUFFIX.search(name)
    if match is None:
        return name, None
    return name[: match.start()].strip(), match.group(1)


def _clean_category(text: str | None) -> str | None:
    if text is None:
        return None
    return " / ".join(part.strip() for part in text.split("/") if part.strip())


def _to_date(text: str | None) -> date | None:
    if not text:
        return None
    return datetime.strptime(text, "%d.%m.%Y").date()


def _to_int(text: str | None) -> int | None:
    if not text:
        return None
    match = re.search(r"\d+", text)
    return int(match.group()) if match else None


def _required(value: str | None, context: str) -> str:
    if value is None:
        raise ValueError(f"Missing required value for {context}")
    return value
