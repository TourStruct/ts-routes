"""The public documents link to files and headings that exist, and the documentation map lists every document."""

import re
from pathlib import Path

import pytest

from conftest import ROOT

PUBLIC_DOCS = [ROOT / "README.md", ROOT / "CONTRIBUTING.md", *sorted((ROOT / "docs").glob("*.md"))]
LINK = re.compile(r"\]\(([^)\s]+)\)")


def anchors(doc: Path) -> set[str]:
    """Heading anchors the way GitHub makes them: lower case, punctuation dropped, spaces to hyphens."""
    found, in_code = set(), False
    for line in doc.read_text().splitlines():
        if line.lstrip().startswith("```"):
            in_code = not in_code
        elif not in_code and line.startswith("#"):
            text = line.lstrip("#").strip().lower()
            found.add(re.sub(r"[^\w\- ]", "", text).replace(" ", "-"))
    return found


@pytest.mark.parametrize("doc", PUBLIC_DOCS, ids=lambda path: str(path.relative_to(ROOT)))
def test_links_reach_a_file_and_heading_that_exist(doc):
    in_code, broken = False, []
    for number, line in enumerate(doc.read_text().splitlines(), 1):
        if line.lstrip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        for link in LINK.findall(line):
            if "://" in link or link.startswith("mailto:"):
                continue
            path, _, anchor = link.partition("#")
            target = (doc.parent / path).resolve() if path else doc
            if not target.exists():
                broken.append(f"{number}: {link} (no such file)")
            elif anchor and target.suffix == ".md" and anchor not in anchors(target):
                broken.append(f"{number}: {link} (no such heading)")
    assert not broken, "\n".join(broken)


def test_the_documentation_map_lists_every_public_document():
    listing = (ROOT / "docs" / "README.md").read_text()
    for doc in PUBLIC_DOCS:
        if doc.name != "README.md" or doc.parent != ROOT / "docs":
            name = "../" + doc.name if doc.parent == ROOT else doc.name
            assert f"]({name})" in listing, f"{doc.relative_to(ROOT)} is missing from docs/README.md"
