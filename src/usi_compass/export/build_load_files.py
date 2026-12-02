"""Build ready-to-load files for each database from `data/clean/`, following the proposal's data model.

Writes `data/load/`:
    mongodb/        departments, researchers, articles, partner_institutions   (one document per line)
    neo4j/          nodes_*.jsonl and rels_*.jsonl                             (one node / relationship per line)
    elasticsearch/  articles, researchers                                      (search documents)

Every file uses the same IDs: `unit:…`, `person:…` / `oa:…`, `pub:…`, `inst:…`, `topic:…`.

Usage:
    uv run python -m usi_compass.export.build_load_files
"""

import json
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[3]
CLEAN_DIR = PROJECT_ROOT / "data" / "clean"
LOAD_DIR = PROJECT_ROOT / "data" / "load"

Doc = dict[str, Any]


def read(name: str) -> list[Doc]:
    with (CLEAN_DIR / f"{name}.jsonl").open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


def write(docs: Iterable[Doc], *parts: str) -> int:
    path = LOAD_DIR.joinpath(*parts)
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8") as file:
        for doc in docs:
            file.write(json.dumps(doc, ensure_ascii=False) + "\n")
            count += 1
    return count


class Corpus:
    """All clean data, indexed for joining."""

    def __init__(self) -> None:
        self.departments = read("departments")
        self.people = read("people")
        self.publications = read("publications")
        self.enrichment = {row["pub_id"]: row for row in read("publication_enrichment")}
        self.authorships = read("authorships")
        self.institutions = {row["id"]: row for row in read("partner_institutions")}
        self.openalex_authors = read("openalex_authors")
        self.topics = {row["id"]: row for row in read("topics")}
        self.citations = read("citations")

        self.institute_ids = {d["id"] for d in self.departments if d["kind"] == "institute"}
        self.department_names = {d["id"]: d["name"] for d in self.departments}
        self.authorships_by_pub: dict[str, list[Doc]] = defaultdict(list)
        for authorship in self.authorships:
            self.authorships_by_pub[authorship["pub_id"]].append(authorship)
        self.references: dict[str, list[str]] = defaultdict(list)
        self.cited_by: dict[str, list[str]] = defaultdict(list)
        for citation in self.citations:
            self.references[citation["citing_pub_id"]].append(citation["cited_pub_id"])
            self.cited_by[citation["cited_pub_id"]].append(citation["citing_pub_id"])
        self.person_institutes = {
            person["id"]: [role["unit_id"] for role in person["roles"] if role["unit_id"] in self.institute_ids]
            for person in self.people
        }

    def article_authors(self, publication: Doc) -> tuple[list[Doc], str]:
        """Ordered authors: from OpenAlex when matched (with affiliations), else from the USI portal."""
        if publication["id"] in self.authorships_by_pub:
            authors = [
                {
                    "position": a["position"],
                    "researcher_id": a["researcher_id"],
                    "name": a["name"],
                    "is_usi": a["is_usi"],
                    "partner_ids": a["partner_ids"],
                }
                for a in sorted(self.authorships_by_pub[publication["id"]], key=lambda a: a["position"])
            ]
            return authors, "openalex"
        authors = [
            {
                "position": position,
                "researcher_id": a["person_id"],
                "name": a["name"],
                "is_usi": True if a["person_id"] else None,  # unknown without OpenAlex affiliations
                "partner_ids": [],
            }
            for position, a in enumerate(publication["authors"], start=1)
        ]
        return authors, "usi_portal"


# ---------------------------------------------------------------- shared entity documents (MongoDB shape)


def department_docs(corpus: Corpus) -> list[Doc]:
    return [
        {
            "id": d["id"],
            "name": d["name"],
            "acronym": d["acronym"],
            "type": d["kind"],
            "parent_id": d["parent_id"],
            "description": d["description"],
            "website": d["url"],
        }
        for d in corpus.departments
    ]


def article_docs(corpus: Corpus) -> list[Doc]:
    docs = []
    for publication in corpus.publications:
        pub_id = publication["id"]
        enrichment = corpus.enrichment.get(pub_id)
        authors, source = corpus.article_authors(publication)
        usi_person_ids = [a["researcher_id"] for a in authors if a["researcher_id"] in corpus.person_institutes]
        institute_ids = sorted({unit for pid in usi_person_ids for unit in corpus.person_institutes[pid]})
        partner_ids = sorted({pid for a in authors for pid in a["partner_ids"]})
        docs.append(
            {
                "id": pub_id,
                "title": publication["title"],
                "year": publication["year"],
                "type": publication["publication_type"],
                "venue": publication["venue"],
                "doi": publication["doi"],
                "language": publication["language"],
                "url": publication["url"],
                "abstract": enrichment["abstract"] if enrichment else None,
                "keywords": enrichment["keywords"] if enrichment else [],
                "topics": [
                    {
                        "id": t["topic_id"],
                        "name": corpus.topics[t["topic_id"]]["name"],
                        "field": corpus.topics[t["topic_id"]]["field"],
                        "score": t["score"],
                    }
                    for t in (enrichment["topics"] if enrichment else [])
                ],
                "authors": authors,
                "authors_source": source,
                "author_count": len(authors),
                "institute_ids": institute_ids,
                "partner_ids": partner_ids,
                "partner_countries": sorted(
                    {c for pid in partner_ids if (c := corpus.institutions[pid]["country_code"])}
                ),
                "has_openalex": enrichment is not None,
                "openalex_id": enrichment["openalex_id"] if enrichment else None,
                "cited_by_count": enrichment["cited_by_count"] if enrichment else None,
                "references": sorted(corpus.references.get(pub_id, [])),
                "cited_by": sorted(corpus.cited_by.get(pub_id, [])),
                "merged_ids": publication["merged_ids"],
            }
        )
    return docs


def researcher_docs(corpus: Corpus, articles: list[Doc]) -> list[Doc]:
    article_ids: dict[str, list[str]] = defaultdict(list)
    for article in articles:
        for author in article["authors"]:
            if author["researcher_id"]:
                article_ids[author["researcher_id"]].append(article["id"])
    orcids: dict[str, Counter[str]] = defaultdict(Counter)
    openalex_ids: dict[str, set[str]] = defaultdict(set)
    for a in corpus.authorships:
        if a["person_id"]:
            if a["orcid"]:
                orcids[a["person_id"]][a["orcid"]] += 1
            if a["openalex_author_id"]:
                openalex_ids[a["person_id"]].add(a["openalex_author_id"])

    docs = []
    for person in corpus.people:
        institutes = corpus.person_institutes[person["id"]]
        docs.append(
            {
                "id": person["id"],
                "full_name": person["name"],
                "is_usi": True,
                "has_usi_profile": True,
                "role": person["faculty_role"],
                "institute_id": institutes[0] if institutes else None,
                "institute_ids": institutes,
                "affiliations": [role["unit_name"] for role in person["roles"]],
                "country": "CH",
                "orcid": orcids[person["id"]].most_common(1)[0][0] if orcids[person["id"]] else None,
                "research_interests": person["research_interests"],
                "biography": person["biography"],
                "competence_areas": person["competence_areas"],
                "profile_url": person["url"],
                "openalex_author_ids": sorted(openalex_ids[person["id"]]),
                "article_ids": article_ids[person["id"]],
                "article_count": len(article_ids[person["id"]]),
            }
        )
    for author in corpus.openalex_authors:
        countries = Counter(
            c for pid in author["partner_ids"] if (c := corpus.institutions[pid]["country_code"])
        )
        docs.append(
            {
                "id": author["id"],
                "full_name": author["name"],
                "is_usi": author["is_usi"],
                "has_usi_profile": False,
                "role": None,
                "institute_id": None,
                "institute_ids": [],
                "affiliations": [corpus.institutions[pid]["name"] for pid in author["partner_ids"]],
                "affiliation_ids": author["partner_ids"],
                "country": "CH" if author["is_usi"] else (countries.most_common(1)[0][0] if countries else None),
                "orcid": author["orcid"],
                "research_interests": None,
                "biography": None,
                "competence_areas": [],
                "profile_url": None,
                "openalex_author_ids": [author["id"].removeprefix("oa:")],
                "article_ids": article_ids[author["id"]],
                "article_count": len(article_ids[author["id"]]),
            }
        )
    return docs


def partner_docs(corpus: Corpus) -> list[Doc]:
    return [
        {
            "id": i["id"],
            "name": i["name"],
            "country": i["country_code"],
            "type": i["type"],
            "ror": i["ror"],
            "openalex_id": i["openalex_id"],
            "is_international": i["country_code"] not in (None, "CH"),
        }
        for i in corpus.institutions.values()
    ]


# ---------------------------------------------------------------- Neo4j: flat nodes + relationships


def neo4j_files(corpus: Corpus, departments: list[Doc], researchers: list[Doc], articles: list[Doc], partners: list[Doc]) -> dict[str, list[Doc]]:
    flat = lambda doc, keys: {k: doc[k] for k in keys}
    affiliated: dict[tuple[str, str], list[str]] = defaultdict(list)
    for a in corpus.authorships:
        for pid in a["partner_ids"]:
            if a["researcher_id"]:
                affiliated[(a["researcher_id"], pid)].append(a["pub_id"])
    return {
        "nodes_departments": [flat(d, ["id", "name", "acronym", "type"]) for d in departments],
        "nodes_researchers": [
            flat(r, ["id", "full_name", "is_usi", "has_usi_profile", "role", "country", "orcid"]) for r in researchers
        ],
        "nodes_articles": [
            flat(a, ["id", "title", "year", "type", "venue", "doi", "cited_by_count", "author_count", "has_openalex"])
            for a in articles
        ],
        "nodes_partner_institutions": [flat(p, ["id", "name", "country", "type", "is_international"]) for p in partners],
        "nodes_topics": list(corpus.topics.values()),
        "rels_contains": [
            {"department_id": d["parent_id"], "institute_id": d["id"]} for d in departments if d["parent_id"]
        ],
        "rels_works_in": [
            {"researcher_id": p["id"], "department_id": role["unit_id"], "title": role["title"]}
            for p in corpus.people
            for role in p["roles"]
            if role["unit_id"] in corpus.department_names
        ],
        "rels_authored": [
            {
                "researcher_id": author["researcher_id"],
                "article_id": article["id"],
                "position": author["position"],
                "is_usi": author["is_usi"],
                "partner_ids": author["partner_ids"],  # affiliations on this article
            }
            for article in articles
            for author in article["authors"]
            if author["researcher_id"]
        ],
        "rels_affiliated_with": [
            {"researcher_id": rid, "institution_id": pid, "article_ids": pub_ids, "article_count": len(pub_ids)}
            for (rid, pid), pub_ids in sorted(affiliated.items())
        ],
        "rels_cites": corpus.citations,
        "rels_about": [
            {"article_id": a["id"], "topic_id": t["id"], "score": t["score"]} for a in articles for t in a["topics"]
        ],
    }


# ---------------------------------------------------------------- Elasticsearch: search documents


def elasticsearch_files(corpus: Corpus, researchers: list[Doc], articles: list[Doc]) -> dict[str, list[Doc]]:
    article_titles = {a["id"]: a["title"] for a in articles}
    return {
        "articles": [
            {
                "id": a["id"],
                "title": a["title"],
                "abstract": a["abstract"],
                "keywords": a["keywords"],
                "topics": [t["name"] for t in a["topics"]],
                "fields": sorted({t["field"] for t in a["topics"]}),
                "year": a["year"],
                "type": a["type"],
                "venue": a["venue"],
                "author_names": [author["name"] for author in a["authors"]],
                "researcher_ids": [author["researcher_id"] for author in a["authors"] if author["researcher_id"]],
                "usi_researcher_ids": [
                    author["researcher_id"] for author in a["authors"] if author["is_usi"] and author["researcher_id"]
                ],
                "institute_ids": a["institute_ids"],
                "institutes": [corpus.department_names[i] for i in a["institute_ids"]],
                "partners": [corpus.institutions[p]["name"] for p in a["partner_ids"]],
                "cited_by_count": a["cited_by_count"],
                # Text to embed (all-MiniLM-L6-v2, 384 dims) into a dense_vector field.
                "embedding_text": a["title"] + (". " + a["abstract"] if a["abstract"] else ""),
            }
            for a in articles
        ],
        "researchers": [
            {
                "id": r["id"],
                "full_name": r["full_name"],
                "is_usi": r["is_usi"],
                "has_usi_profile": r["has_usi_profile"],
                "role": r["role"],
                "institute_ids": r["institute_ids"],
                "institutes": [corpus.department_names[i] for i in r["institute_ids"]],
                "affiliations": r["affiliations"],
                "research_interests": r["research_interests"],
                "competence_areas": r["competence_areas"],
                "biography": r["biography"],
                "article_titles": [article_titles[i] for i in r["article_ids"]],
                "article_count": r["article_count"],
            }
            for r in researchers
        ],
    }


def main() -> None:
    corpus = Corpus()
    departments = department_docs(corpus)
    articles = article_docs(corpus)
    researchers = researcher_docs(corpus, articles)
    partners = partner_docs(corpus)

    outputs: dict[str, dict[str, list[Doc]]] = {
        "mongodb": {
            "departments": departments,
            "researchers": researchers,
            "articles": articles,
            "partner_institutions": partners,
        },
        "neo4j": neo4j_files(corpus, departments, researchers, articles, partners),
        "elasticsearch": elasticsearch_files(corpus, researchers, articles),
    }
    for database, files in outputs.items():
        for name, docs in files.items():
            count = write(docs, database, f"{name}.jsonl")
            print(f"  {database}/{name}.jsonl: {count}")


if __name__ == "__main__":
    main()
