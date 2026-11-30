#!/usr/bin/env python3
"""Combine every scheduled lecture's readable page into one long page.

Reads the course schedule (content/cse312.json -> weekN.json) and, in schedule
order, takes each released Quarto lecture's rendered index.html and stitches
its content into static_files/lectures/all_lectures/index.html.

Runs on the already-rendered output, so it does not need Quarto. Re-run it
after re-rendering any lecture (tools/render-lectures.sh does this for you).

To keep the combined page valid and accessible:
- Every id is prefixed with the lecture name so anchors from different
  lectures (e.g. "#further-reading", code line "#cb1-1") don't collide.
- Headings are shifted down one level: the page has a single h1, each lecture
  title is an h2, and the lecture's own sections follow beneath it.
- Relative image and link paths are rewritten to point into the lecture's
  own output folder.

Requires beautifulsoup4 (pip install beautifulsoup4).

Usage:
  python3 tools/build_all_lectures.py
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import yaml
from bs4 import BeautifulSoup, Tag

REPO_ROOT = Path(__file__).resolve().parent.parent
CONTENT_DIR = REPO_ROOT / "content"
LECTURES_SRC = CONTENT_DIR / "lectures"
LECTURES_OUT = REPO_ROOT / "static_files" / "lectures"
OUT_NAME = "all_lectures"

PAGE_TITLE = "CSE312 — All Lectures"
GENERIC_SUBTITLE = "CSE312 — Web Development"
PAGE_DESCRIPTION = (
    "Every lecture from the course in one page, in schedule order. "
    "Use your browser's find (Ctrl+F) to search across the whole course."
)

# Headings are shifted down a level for document structure, but keep the look
# they have on each lecture's own page by carrying Bootstrap's .h1/.h2 classes
# (see shift_headings). This only undoes the h3/h4-specific rules those classes
# don't override, and styles the lecture titles to match a page title.
#
# Selectors use main.content, not #quarto-document-content: the skip-link
# script in accessibility-header.html renames that id to "main-content".
HEADING_CSS = """
main.content section.lecture h3.h1,
main.content section.lecture h4.h2 {
  opacity: 1;
  margin-top: 2rem;
}
main.content section.lecture > h2.lecture-title {
  font-size: calc(1.4rem + 1.2vw);
  font-weight: 700;
  color: var(--cse-navy);
  letter-spacing: -0.02em;
  margin-top: 4rem;
  padding-bottom: 0.35rem;
  border-bottom: 3px solid #3d8bfd;
}
@media (min-width: 1200px) {
  main.content section.lecture > h2.lecture-title { font-size: 2.5rem; }
}
"""

ID_ATTRS =("id", "data-anchor-id")
HASH_REF_ATTRS = ("href", "data-scroll-target")
IDREF_LIST_ATTRS = ("aria-labelledby", "aria-describedby", "aria-controls", "for")
URL_ATTRS = {"img": "src", "source": "src", "video": "src", "audio": "src",
             "a": "href", "object": "data", "embed": "src", "iframe": "src"}


def read_front_matter(qmd_path: Path) -> dict:
    with qmd_path.open() as qmd_file:
        if qmd_file.readline().strip() != "---":
            return {}
        lines = []
        for line in qmd_file:
            if line.strip() == "---":
                break
            lines.append(line)
    return yaml.safe_load("".join(lines)) or {}


def scheduled_lectures() -> list[str]:
    """Released Quarto lectures, in the order they appear on the schedule."""
    names: list[str] = []
    weeks = json.loads((CONTENT_DIR / "cse312.json").read_text())
    for week in weeks:
        week_content = json.loads((CONTENT_DIR / week).read_text())
        for item in week_content["content"]:
            name = item.get("lecture")
            if not name or name.endswith(".json") or name in names:
                continue
            qmd = LECTURES_SRC / name / f"{name}.qmd"
            if not qmd.is_file() or not read_front_matter(qmd).get("released", False):
                continue
            if not (LECTURES_OUT / name / "index.html").is_file():
                print(f"warning: {name} is not rendered; skipping", file=sys.stderr)
                continue
            names.append(name)
    return names


def is_relative_url(url: str) -> bool:
    return bool(url) and not url.startswith(("#", "/", "../", "http:", "https:",
                                             "mailto:", "tel:", "data:", "javascript:"))


def rewrite(root: Tag, prefix: str) -> None:
    """Prefix ids/anchors with the lecture name and fix relative paths."""
    def pid(value: str) -> str:
        return f"{prefix}--{value}"

    for el in root.find_all(True):
        for attr in ID_ATTRS:
            if el.get(attr):
                el[attr] = pid(el[attr])
        for attr in HASH_REF_ATTRS:
            value = el.get(attr)
            if isinstance(value, str) and value.startswith("#") and len(value) > 1:
                el[attr] = "#" + pid(value[1:])
        for attr in IDREF_LIST_ATTRS:
            value = el.get(attr)
            if value:
                ids = value if isinstance(value, list) else value.split()
                el[attr] = " ".join(pid(v) for v in ids)
        url_attr = URL_ATTRS.get(el.name)
        if url_attr and is_relative_url(el.get(url_attr, "")):
            el[url_attr] = f"../{prefix}/{el[url_attr]}"


def shift_headings(root: Tag, soup: BeautifulSoup) -> None:
    """h1 -> h3, h2 -> h4, ... (the lecture title itself becomes the h2).

    Each shifted heading keeps its original size and weight via Bootstrap's
    matching heading class (e.g. <h4 class="h2">).
    """
    for heading in root.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]):
        original = int(heading.name[1])
        heading["class"] = list(heading.get("class", [])) + [f"h{original}"]
        level = original + 2
        if level > 6:
            heading.name = "div"
            heading["role"] = "heading"
            heading["aria-level"] = str(level)
        else:
            heading.name = f"h{level}"


def build() -> Path:
    names = scheduled_lectures()
    if not names:
        sys.exit("No released, rendered lectures found on the schedule.")

    # Use a lecture page as the shell so we inherit Quarto's head, scripts,
    # theme, and the shared after-body scripts.
    shell_source = (LECTURES_OUT / names[0] / "index.html").read_text()
    soup = BeautifulSoup(shell_source, "html.parser")

    soup.title.string = PAGE_TITLE
    style = soup.new_tag("style")
    style.string = HEADING_CSS
    soup.head.append(style)
    description = soup.find("meta", attrs={"name": "description"})
    if description:
        description["content"] = PAGE_DESCRIPTION

    # Any page that uses Mermaid needs its scripts on the combined page too.
    body = soup.body
    if not soup.find("script", src=lambda s: s and "mermaid.min.js" in s):
        for name in names:
            page = BeautifulSoup((LECTURES_OUT / name / "index.html").read_text(), "html.parser")
            mermaid_tags = [t for t in page.find_all(["script", "link"])
                            if "quarto-diagram/" in (t.get("src") or t.get("href") or "")]
            if mermaid_tags:
                anchor = soup.find(id="quarto-search-results") or body.contents[0]
                for tag in mermaid_tags:
                    anchor.insert_before(copy.copy(tag))
                break

    main = soup.find("main", id="quarto-document-content")
    toc = soup.find("nav", id="TOC")
    main.clear()

    header = soup.new_tag("header", id="title-block-header",
                          attrs={"class": "quarto-title-block default"})
    title_div = soup.new_tag("div", attrs={"class": "quarto-title"})
    h1 = soup.new_tag("h1", attrs={"class": "title"})
    h1.string = PAGE_TITLE
    title_div.append(h1)
    header.append(title_div)
    desc_div = soup.new_tag("div", attrs={"class": "description"})
    desc_div.string = PAGE_DESCRIPTION
    header.append(desc_div)
    main.append(header)

    # Lecture index at the top of the page (also useful on narrow screens where
    # the margin table of contents is hidden).
    index_nav = soup.new_tag("nav", attrs={"aria-label": "Lectures on this page"})
    index_heading = soup.new_tag("h2", id="lecture-index")
    index_heading.string = "Lectures"
    index_nav.append(index_heading)
    index_list = soup.new_tag("ol")
    index_nav.append(index_list)
    main.append(index_nav)

    toc_list = soup.new_tag("ul")

    for name in names:
        page = BeautifulSoup((LECTURES_OUT / name / "index.html").read_text(), "html.parser")
        lecture_main = page.find("main", id="quarto-document-content")
        title_el = lecture_main.find("h1", class_="title")
        title = title_el.get_text(strip=True) if title_el else name
        lecture_header = lecture_main.find("header", id="title-block-header")
        subtitle = description = ""
        if lecture_header:
            subtitle_el = lecture_header.find(class_="subtitle")
            desc_el = lecture_header.find("div", class_="description")
            subtitle = subtitle_el.get_text(" ", strip=True) if subtitle_el else ""
            description = desc_el.get_text(" ", strip=True) if desc_el else ""
            lecture_header.decompose()
        if subtitle == GENERIC_SUBTITLE:
            subtitle = ""  # same on every lecture; just noise on the combined page

        rewrite(lecture_main, name)
        shift_headings(lecture_main, soup)

        section = soup.new_tag("section", id=name, attrs={"class": "level1 lecture"})
        heading = soup.new_tag("h2", attrs={"class": "anchored lecture-title",
                                            "data-anchor-id": name})
        heading.string = title
        section.append(heading)

        # Same order and classes as the lecture page's own title block.
        if subtitle:
            sub = soup.new_tag("p", attrs={"class": "subtitle lead"})
            sub.string = subtitle
            section.append(sub)
        if description:
            desc = soup.new_tag("p", attrs={"class": "description"})
            desc.string = description
            section.append(desc)

        links = soup.new_tag("p", attrs={"class": "lecture-links"})
        for label, target in (("Slides", "slides.html"), ("Single Page", "index.html")):
            if label != "Slides":
                links.append(" | ")
            link = soup.new_tag("a", href=f"../{name}/{target}",
                                attrs={"aria-label": f"{label} for {title}"})
            link.string = label
            links.append(link)
        section.append(links)

        for child in list(lecture_main.contents):
            section.append(child.extract())
        main.append(section)

        index_item = soup.new_tag("li")
        index_link = soup.new_tag("a", href=f"#{name}")
        index_link.string = title
        index_item.append(index_link)
        index_list.append(index_item)

        toc_item = soup.new_tag("li")
        toc_link = soup.new_tag("a", href=f"#{name}", id=f"toc-{name}",
                                attrs={"class": "nav-link", "data-scroll-target": f"#{name}"})
        toc_link.string = title
        toc_item.append(toc_link)
        toc_list.append(toc_item)

    if toc:
        for child in list(toc.contents):
            if isinstance(child, Tag) and child.name == "ul":
                child.replace_with(toc_list)
                break
        else:
            toc.append(toc_list)

    out_dir = LECTURES_OUT / OUT_NAME
    out_dir.mkdir(exist_ok=True)
    out_path = out_dir / "index.html"
    out_path.write_text(str(soup))
    print(f"Combined {len(names)} lectures into {out_path.relative_to(REPO_ROOT)}")
    return out_path


if __name__ == "__main__":
    build()
