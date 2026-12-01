"""Enrich SNSF-funded projects with the SNSF open data: amount, abstract, keywords, discipline.

Reads:
    data/clean/projects.jsonl                     projects with `snsf_grant_number`
    data/raw/snsf/grants_with_abstracts.csv       https://data.snf.ch/datasets/grants_with_abstracts.csv

Writes:
    data/clean/project_funding.jsonl              one row per project found in the SNSF data

Usage:
    uv run python -m usi_compass.ingest.enrich_snsf
"""

import csv
import sys
from pathlib import Path

from usi_compass.ingest.models import Project, ProjectFunding
from usi_compass.ingest.scrape_usi import CLEAN_DIR, PROJECT_ROOT, write_jsonl

SNSF_CSV = PROJECT_ROOT / "data" / "raw" / "snsf" / "grants_with_abstracts.csv"

SnsfRow = dict[str, str]


def read_grants(path: Path, wanted: set[int]) -> dict[int, SnsfRow]:
    """Stream the large CSV and keep only the wanted grant numbers."""
    csv.field_size_limit(sys.maxsize)  # abstracts can exceed the default 128 KB limit
    grants: dict[int, SnsfRow] = {}
    with path.open(encoding="utf-8-sig", newline="") as file:
        for row in csv.DictReader(file, delimiter=";"):
            grant_number = int(row["GrantNumber"])
            if grant_number in wanted:
                grants[grant_number] = row
    return grants


def to_funding(project_id: str, grant_number: int, row: SnsfRow) -> ProjectFunding:
    return ProjectFunding(
        project_id=project_id,
        grant_number=grant_number,
        amount_chf=float(row["AmountGrantedAllSets"]) if row["AmountGrantedAllSets"] else None,
        abstract=_text_or_none(row["Abstract"]) or _text_or_none(row["LaySummary_En"]),
        keywords=[keyword.strip() for keyword in row["Keywords"].split(",") if keyword.strip()],
        funding_instrument=_text_or_none(row["FundingInstrumentPublished"]),
        main_discipline=_text_or_none(row["MainDiscipline"]),
        discipline_area=_text_or_none(row["MainDiscipline_Level1"]),
        responsible_applicant=_text_or_none(row["ResponsibleApplicantName"]),
    )


def _text_or_none(value: str) -> str | None:
    return value.strip() or None


def _read_projects(path: Path) -> list[Project]:
    with path.open(encoding="utf-8") as file:
        return [Project.model_validate_json(line) for line in file if line.strip()]


def main() -> None:
    projects = [project for project in _read_projects(CLEAN_DIR / "projects.jsonl") if project.snsf_grant_number]
    print(f"Looking up {len(projects)} SNSF grants in {SNSF_CSV.name}…", flush=True)

    grants = read_grants(SNSF_CSV, {project.snsf_grant_number for project in projects if project.snsf_grant_number})
    fundings = [
        to_funding(project.id, project.snsf_grant_number, grants[project.snsf_grant_number])
        for project in projects
        if project.snsf_grant_number in grants
    ]
    write_jsonl(fundings, CLEAN_DIR / "project_funding.jsonl")

    with_amount = sum(1 for funding in fundings if funding.amount_chf)
    with_abstract = sum(1 for funding in fundings if funding.abstract)
    print(
        f"Matched {len(fundings)}/{len(projects)}; {with_amount} with amount; {with_abstract} with abstract; "
        f"total CHF {sum(funding.amount_chf or 0 for funding in fundings):,.0f}"
    )


if __name__ == "__main__":
    main()
