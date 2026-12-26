"""Update the publication list in README.md from DBLP and publications.yml."""

import html
import logging
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
API_URL = "https://api.dblp.org/v1/pid/{pid}.xml?app=profile-readme_1.0"
START = "<!-- PUBLICATIONS:START -->"
END = "<!-- PUBLICATIONS:END -->"
ARXIV_ID = re.compile(r"(?:abs/|arxiv\.)(\d{4}\.\d{4,5})", re.IGNORECASE)
OVERRIDABLE = ("title", "year", "venue", "paper", "code", "note")


@dataclass(frozen=True)
class Publication:
    """One paper as it is shown in the README."""

    title: str
    authors: tuple[str, ...]
    year: int
    venue: str = ""
    arxiv: str = ""
    paper: str = ""
    code: str = ""
    note: str = ""

    @property
    def is_preprint(self) -> bool:
        """Whether only an arXiv version is known."""
        return self.venue in ("", "arXiv")

    @property
    def paper_url(self) -> str:
        """Link to the paper, falling back to arXiv."""
        if self.paper:
            return self.paper
        return f"https://arxiv.org/abs/{self.arxiv}" if self.arxiv else ""


def normalize(title: str) -> str:
    """Reduce a title to lower-case letters and digits for comparison."""
    return re.sub(r"\W+", "", title).lower()


def parse_dblp(xml_text: str) -> list[Publication]:
    """Read the publications from a DBLP person record."""
    publications = []
    for record in ET.fromstring(xml_text).findall("./r/*"):
        if "withdrawn" in record.get("publtype", ""):
            continue
        title = record.find("title")
        if title is None:
            continue
        links = [ee.text or "" for ee in record.findall("ee")]
        venue = record.findtext("journal") or record.findtext("booktitle") or ""
        match = ARXIV_ID.search(" ".join([record.findtext("volume") or "", *links]))
        is_arxiv = venue == "CoRR"
        publications.append(
            Publication(
                title="".join(title.itertext()).strip().rstrip("."),
                # DBLP numbers people who share a name: "Wei Wang 0001".
                authors=tuple(
                    re.sub(r" \d{4}$", "", a.text or "") for a in record.findall("author")
                ),
                year=int(record.findtext("year") or 0),
                venue="arXiv" if is_arxiv else venue,
                arxiv=match.group(1) if match else "",
                paper="" if is_arxiv or not links else links[0],
            )
        )
    return publications


def from_entry(entry: dict[str, Any]) -> Publication:
    """Build a publication from an entry that DBLP does not have."""
    missing = [key for key in ("title", "authors", "year") if key not in entry]
    if missing:
        raise ValueError(f"publications.yml: {missing} missing in {entry}")
    return Publication(
        title=entry["title"],
        authors=tuple(entry["authors"]),
        year=int(entry["year"]),
        venue=entry.get("venue", "arXiv" if entry.get("arxiv") else ""),
        arxiv=str(entry.get("arxiv", "")),
        paper=entry.get("paper", ""),
        code=entry.get("code", ""),
        note=entry.get("note", ""),
    )


def matches(publication: Publication, entry: dict[str, Any]) -> bool:
    """Whether a config entry describes this publication."""
    if entry.get("arxiv") and str(entry["arxiv"]) == publication.arxiv:
        return True
    return normalize(entry.get("title", "")) == normalize(publication.title)


def override(publication: Publication, entry: dict[str, Any]) -> Publication:
    """Replace the fields that the config entry sets."""
    changes = {key: entry[key] for key in OVERRIDABLE if key in entry}
    if "authors" in entry:
        changes["authors"] = tuple(entry["authors"])
    if not publication.is_preprint:
        changes.pop("note", None)
    return replace(publication, **changes)


def drop_preprints(publications: list[Publication]) -> list[Publication]:
    """Merge the arXiv version of a paper into its published version."""
    published = {normalize(p.title) for p in publications if not p.is_preprint}
    preprints = {normalize(p.title): p for p in publications if p.is_preprint}
    result = []
    for publication in publications:
        key = normalize(publication.title)
        if publication.is_preprint:
            if key not in published:
                result.append(publication)
            continue
        preprint = preprints.get(key)
        if preprint:
            publication = replace(
                publication,
                arxiv=publication.arxiv or preprint.arxiv,
                code=publication.code or preprint.code,
            )
        result.append(publication)
    return result


def merge(publications: list[Publication], entries: list[dict[str, Any]]) -> list[Publication]:
    """Combine DBLP with the config entries, newest first."""
    result = list(publications)
    for entry in entries:
        found = [p for p in result if matches(p, entry)]
        if entry.get("hide"):
            result = [p for p in result if p not in found]
        elif found:
            result = [override(p, entry) if p in found else p for p in result]
        else:
            result.append(from_entry(entry))
    return sorted(drop_preprints(result), key=lambda p: (p.year, p.arxiv), reverse=True)


def link(url: str, label: str) -> str:
    """Render an HTML link, accepting web addresses only."""
    if not url.startswith(("https://", "http://")):
        raise ValueError(f"Not a web address: {url!r}")
    return f'<a href="{html.escape(url)}">{label}</a>'


def render_one(publication: Publication, me: str) -> str:
    """Render one publication as HTML that GitHub accepts."""
    title = f"<b>{html.escape(publication.title)}</b>"
    url = publication.paper_url
    names = [
        f"<b>{html.escape(a)}</b>" if a == me else html.escape(a) for a in publication.authors
    ]
    details = [*names, html.escape(publication.venue), str(publication.year)]
    if publication.note:
        details.append(html.escape(publication.note))
    links = [link(u, t) for u, t in ((url, "Paper"), (publication.code, "Code")) if u]
    heading = link(url, title) if url else title
    line = " &nbsp; ".join([", ".join(d for d in details if d), *links])
    return f"<p>{heading}<br>\n{line}</p>"


def replace_section(readme: str, body: str) -> str:
    """Put the list between the two markers in the README."""
    if readme.count(START) != 1 or readme.count(END) != 1:
        raise ValueError("README.md needs exactly one pair of PUBLICATIONS markers")
    before, rest = readme.split(START)
    after = rest.split(END)[1]
    return f"{before}{START}\n{body}\n{END}{after}"


def fetch(pid: str) -> str:
    """Download a person record from the DBLP API."""
    with urllib.request.urlopen(API_URL.format(pid=pid), timeout=30) as response:
        return response.read().decode("utf-8")


def main(root: Path = ROOT, xml_text: str | None = None) -> int:
    """Update the README. It stays untouched when anything goes wrong."""
    config = yaml.safe_load((root / "publications.yml").read_text(encoding="utf-8"))
    readme_path = root / "README.md"
    try:
        found = parse_dblp(xml_text if xml_text is not None else fetch(config["dblp_pid"]))
    except (OSError, ET.ParseError) as error:
        logger.error("Could not read DBLP, README.md is unchanged: %s", error)
        return 1
    if not found:
        logger.error("DBLP returned no publications, README.md is unchanged")
        return 1
    publications = merge(found, config.get("publications") or [])
    body = "\n\n".join(render_one(p, config["me"]) for p in publications)
    readme = readme_path.read_text(encoding="utf-8")
    readme_path.write_text(replace_section(readme, body), encoding="utf-8")
    logger.info("Listed %d publications (%d from DBLP)", len(publications), len(found))
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    sys.exit(main())
