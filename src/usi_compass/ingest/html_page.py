"""Generic reading of search.usi.ch pages.

Every detail page shares one layout:
- `<h1>` holds the title;
- `<section><h2>Heading</h2>…</section>` blocks hold free text and lists;
- `<div class="rowinfo">Label</div>` followed by a sibling column holds label/value pairs.
"""

import re

from selectolax.lexbor import LexborHTMLParser, LexborNode

from usi_compass.ingest.models import PersonRef

PERSON_URL = re.compile(r"/en/people/([0-9a-f]+)/")
_WHITESPACE = re.compile(r"\s+")


def normalize_space(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()


def node_text(node: LexborNode | None) -> str | None:
    if node is None:
        return None
    text = normalize_space(node.text(separator=" "))
    return text or None


def person_id_from_url(url: str) -> str | None:
    match = PERSON_URL.search(url)
    return f"person:{match.group(1)}" if match else None


def numeric_id_from_url(url: str, path_segment: str) -> str:
    """`…/en/courses/35278334/data-management` with segment `courses` → `35278334`."""
    match = re.search(rf"/{path_segment}/(\d+)", url)
    if match is None:
        raise ValueError(f"No numeric id after /{path_segment}/ in {url}")
    return match.group(1)


class DetailPage:
    def __init__(self, html: str) -> None:
        self._tree = LexborHTMLParser(html)
        self._sections = self._index_sections()
        self._labeled_values = self._index_labeled_values()

    @property
    def title(self) -> str:
        heading = node_text(self._tree.css_first("h1"))
        if heading is None:
            raise ValueError("Page has no <h1> title")
        return heading

    def section(self, heading: str) -> LexborNode | None:
        return self._sections.get(heading)

    def section_text(self, heading: str) -> str | None:
        section = self.section(heading)
        if section is None:
            return None
        body = [node_text(child) for child in section.iter() if child.tag != "h2"]
        return normalize_space(" ".join(text for text in body if text)) or None

    def section_list_items(self, heading: str) -> list[str]:
        section = self.section(heading)
        if section is None:
            return []
        return [text for item in section.css("li") if (text := node_text(item))]

    def section_links(self, heading: str) -> list[tuple[str, str]]:
        """(href, text) for every link inside a section."""
        section = self.section(heading)
        if section is None:
            return []
        return [(link.attributes.get("href") or "", text) for link in section.css("a") if (text := node_text(link))]

    def value(self, label: str) -> LexborNode | None:
        return self._labeled_values.get(label)

    def value_text(self, label: str) -> str | None:
        return node_text(self.value(label))

    def people_in_charge(self, heading: str = "People") -> list[PersonRef]:
        """People blocks: a name (linked when the person has a profile) followed by a role line."""
        section = self.section(heading)
        if section is None:
            return []
        people: list[PersonRef] = []
        for block in section.css("div.person_in_charge"):
            paragraphs = block.css("p")
            link = block.css_first("a")
            name = node_text(link) or node_text(paragraphs[0] if paragraphs else None)
            if name is None:
                continue
            role_text = node_text(paragraphs[1]) if len(paragraphs) > 1 else None
            people.append(
                PersonRef(
                    person_id=person_id_from_url(link.attributes.get("href") or "") if link else None,
                    name=name,
                    role=role_text.strip("()") if role_text else None,
                )
            )
        return people

    def inline_people(self, label: str) -> list[PersonRef]:
        """A comma-separated list mixing linked USI people and plain-text external names."""
        value = self.value(label)
        if value is None:
            return []
        container = value.css_first("strong") or value
        people: list[PersonRef] = []
        for child in container.iter(include_text=True):
            if child.tag == "a":
                name = node_text(child)
                if name:
                    href = child.attributes.get("href") or ""
                    people.append(PersonRef(person_id=person_id_from_url(href), name=name))
            elif child.is_text_node:
                for name in (part.strip() for part in (child.text_content or "").split(",")):
                    if name:
                        people.append(PersonRef(person_id=None, name=name))
        return people

    def _index_sections(self) -> dict[str, LexborNode]:
        sections: dict[str, LexborNode] = {}
        for heading in self._tree.css("section > h2"):
            title = node_text(heading)
            if title and title not in sections and heading.parent is not None:
                sections[title] = heading.parent
        return sections

    def _index_labeled_values(self) -> dict[str, LexborNode]:
        values: dict[str, LexborNode] = {}
        for label_node in self._tree.css("div.rowinfo"):
            label = node_text(label_node)
            label_column = label_node.parent
            if not label or label in values or label_column is None:
                continue
            value_column = _next_element(label_column)
            if value_column is not None:
                values[label] = value_column
        return values


def _next_element(node: LexborNode) -> LexborNode | None:
    sibling = node.next
    while sibling is not None and not sibling.is_element_node:
        sibling = sibling.next
    return sibling
