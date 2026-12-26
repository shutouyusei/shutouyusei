"""Tests for scripts/update_publications.py."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import update_publications as up

PREPRINT = """<r><article publtype="informal" key="journals/corr/abs-2608-23983">
<author>Yusei Shuto</author><author>Wei Wang 0001</author><title>Old title.</title>
<year>2026</year><volume>abs/2608.23983</volume><journal>CoRR</journal>
<ee>https://doi.org/10.48550/arXiv.2608.23983</ee></article></r>"""
PUBLISHED = """<r><article key="journals/ras/Shuto27"><author>Yusei Shuto</author>
<title>New title.</title><year>2027</year><journal>Robotics Auton. Syst.</journal>
<ee>https://doi.org/10.1/x</ee></article></r>"""
ENTRY = {"arxiv": "2608.23983", "title": "New title", "code": "https://c.example", "note": "under review"}
README = f"top\n{up.START}\nold\n{up.END}\nbottom\n"


def person(*records: str) -> str:
    return f"<dblpperson>{''.join(records)}</dblpperson>"


def test_parse_preprint() -> None:
    (paper,) = up.parse_dblp(person(PREPRINT))
    assert paper.title == "Old title"
    assert paper.authors == ("Yusei Shuto", "Wei Wang")
    assert (paper.venue, paper.arxiv) == ("arXiv", "2608.23983")
    assert paper.paper_url == "https://arxiv.org/abs/2608.23983"


def test_entry_overrides_dblp_by_arxiv_id() -> None:
    (paper,) = up.merge(up.parse_dblp(person(PREPRINT)), [ENTRY])
    assert (paper.title, paper.code, paper.note) == ("New title", "https://c.example", "under review")


def test_published_version_replaces_preprint() -> None:
    (paper,) = up.merge(up.parse_dblp(person(PREPRINT, PUBLISHED)), [ENTRY])
    assert paper.venue == "Robotics Auton. Syst."
    assert paper.paper_url == "https://doi.org/10.1/x"
    assert paper.code == "https://c.example"
    assert paper.note == ""


def test_manual_entry_without_code_shows_paper_only() -> None:
    entry = {"arxiv": "2612.00001", "title": "A <b>", "authors": ["Yusei Shuto"], "year": 2026}
    papers = up.merge(up.parse_dblp(person(PREPRINT)), [entry])
    assert [p.arxiv for p in papers] == ["2612.00001", "2608.23983"]
    rendered = up.render_one(papers[0], "Yusei Shuto")
    assert "Paper</a>" in rendered and "Code" not in rendered
    assert "A &lt;b&gt;" in rendered


def test_hide_and_incomplete_entries() -> None:
    papers = up.parse_dblp(person(PREPRINT))
    assert up.merge(papers, [{"arxiv": "2608.23983", "hide": True}]) == []
    with pytest.raises(ValueError):
        up.merge(papers, [{"title": "Only a title"}])


def test_link_rejects_other_schemes() -> None:
    with pytest.raises(ValueError):
        up.link("javascript:alert(1)", "Paper")


@pytest.mark.parametrize("bad", [person(), "<html>not a bot"])
def test_readme_is_kept_when_dblp_fails(tmp_path: Path, bad: str) -> None:
    (tmp_path / "README.md").write_text(README)
    (tmp_path / "publications.yml").write_text("dblp_pid: x\nme: Yusei Shuto\n")
    assert up.main(tmp_path, bad) == 1
    assert (tmp_path / "README.md").read_text() == README


def test_update_is_stable(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text(README)
    (tmp_path / "publications.yml").write_text("dblp_pid: x\nme: Yusei Shuto\n")
    assert up.main(tmp_path, person(PREPRINT)) == 0
    first = (tmp_path / "README.md").read_text()
    assert first.startswith("top\n") and first.endswith("\nbottom\n") and "Old title" in first
    assert up.main(tmp_path, person(PREPRINT)) == 0
    assert (tmp_path / "README.md").read_text() == first
