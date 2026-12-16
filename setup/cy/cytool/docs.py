"""Links from make folders and commands to sections of the Chipyard docs.

Read from docs/**/*.rst, nothing listed by hand:
  - a command links to the section whose text shows `make ... <command>`,
    preferring pages that talk about the command's folder;
  - a folder links to the page that names its path (`sims/verilator`,
    `cd vlsi`, ...) and shows the most make commands, or to its chapter's
    overview when several pages of one chapter tie (one tutorial per board).

URLs follow the published site (Astro Starlight, built from the same rst by
docs/scripts/sphinx_to_starlight.py): the page route is the rst path,
lowercased, without `.rst` (`index` maps to its folder); a section anchor is
its heading run through github-slugger, as Starlight does. The base URL is
the `docs-url` setting (default: the latest docs on Read the Docs).
"""
from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Dict, List, Optional, Tuple

DEFAULT_URL = "https://chipyard.readthedocs.io/en/latest/"

_UNDERLINE = re.compile(r"^([=\-~^\"'`#*+_.:<>])\1{2,}\s*$")
# `make ...` as a command: a code line starting with it, or an inline ``make ...``.
_MAKE_LINE = re.compile(r"^\s*(?:\$\s+)?(make(?:\s.*)?)$")
_MAKE_INLINE = re.compile(r"``(make(?:\s[^`]*)?)``")
_TARGET = re.compile(r"^[a-z][A-Za-z0-9_.-]*$")
_SEPARATORS = {";", "&&", "||", "|", "&", "#", ">", "2>&1"}
_ROLE = re.compile(r":[a-z:]+:`([^`<]*?)(?:\s*<[^>]*>)?`")


def slugify(text: str, seen: Dict[str, int]) -> str:
    """github-slugger: lowercase, drop punctuation, spaces to '-', dedupe with -N."""
    s = text.lower()
    s = re.sub(r"[^\w\- ]", "", s)
    s = s.replace(" ", "-")
    if s in seen:
        seen[s] += 1
        s = f"{s}-{seen[s]}"
    else:
        seen[s] = 0
    return s


def _plain(heading: str) -> str:
    t = _ROLE.sub(r"\1", heading)
    t = t.replace("``", "").replace("`", "").replace("**", "").replace("*", "")
    return t.replace("\\", "").strip()


@dataclass
class Section:
    page: str            # rst path relative to docs/, e.g. Simulation/Software-RTL-Simulation.rst
    title: str           # section heading (page title for the page itself)
    anchor: str          # "" for the page top
    page_title: str


@dataclass
class DocIndex:
    pages: Dict[str, str] = field(default_factory=dict)                      # page -> title
    text: Dict[str, str] = field(default_factory=dict)                       # page -> raw text
    commands: Dict[str, List[Tuple[Section, str]]] = field(default_factory=dict)  # name -> [(section, text)]


def route(page: str) -> str:
    p = page[:-4] if page.endswith(".rst") else page
    if p == "index":
        return ""
    if p.endswith("/index"):
        p = p[: -len("/index")]
    return p.lower() + "/"


def url(base: str, section: Section) -> str:
    base = base if base.endswith("/") else base + "/"
    return base + route(section.page) + (f"#{section.anchor}" if section.anchor else "")


@lru_cache(maxsize=None)
def index(root: str) -> DocIndex:
    idx = DocIndex()
    docs = os.path.join(root, "docs")
    for dirpath, dirnames, filenames in os.walk(docs):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(("_", ".")) and d not in ("node_modules", "src", "public"))
        for fn in sorted(filenames):
            if fn.endswith(".rst"):
                _read_page(idx, docs, os.path.relpath(os.path.join(dirpath, fn), docs).replace(os.sep, "/"))
    return idx


def _read_page(idx: DocIndex, docs: str, page: str) -> None:
    with open(os.path.join(docs, page), encoding="utf-8", errors="replace") as fh:
        lines = fh.read().splitlines()
    idx.text[page] = "\n".join(lines)
    seen: Dict[str, int] = {}
    title = ""
    section: Optional[Section] = None
    body: List[str] = []

    def flush():
        if section is None:
            return
        chunk = "\n".join(body)
        for name in sorted(set(_make_targets(body))):
            idx.commands.setdefault(name, []).append((section, chunk))

    i = 0
    while i < len(lines):
        line = lines[i]
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if line.strip() and not line[0].isspace() and _UNDERLINE.match(nxt) \
                and len(nxt.strip()) >= len(line.strip()) - 1 and not _UNDERLINE.match(line):
            flush()
            text = _plain(line)
            anchor = slugify(text, seen)
            if not title:
                title = text
                idx.pages[page] = title
                anchor = ""
            section = Section(page, text, anchor, title)
            body = []
            i += 2
            continue
        body.append(line)
        i += 1
    flush()


def _make_targets(lines: List[str]):
    """Targets of the make commands shown in these lines (not prose like "make sure")."""
    for line in lines:
        cmds = [m.group(1) for m in _MAKE_INLINE.finditer(line)]
        m = _MAKE_LINE.match(line)
        if m and line[:1].isspace():   # code blocks are indented
            cmds.append(m.group(1))
        for cmd in cmds:
            try:
                words = shlex.split(cmd, comments=True)
            except ValueError:
                words = cmd.split()
            for w in words[1:]:
                if w in _SEPARATORS or w.startswith((">", "<")):
                    break
                if w.startswith("-") or "=" in w:
                    continue
                if _TARGET.match(w) and not w.endswith("."):
                    yield w
                else:
                    break


def folder_mentions(text: str, folder: str) -> int:
    """How often text names the folder as a path: sims/verilator, cd vlsi, vlsi/..., chipyard/fpga."""
    name = re.escape(folder)
    if "/" in folder:
        pat = rf"(?<![\w/.-]){name}(?![\w-])"
    else:
        pat = rf"(?:(?<=\bcd )|(?<=chipyard/)){name}(?![\w-])|(?<![\w/.-]){name}/"
    return len(re.findall(pat, text, flags=re.M))


@lru_cache(maxsize=None)
def folder_page(root: str, folder: str) -> Optional[Section]:
    idx = index(root)
    shown: Dict[str, set] = {}
    for name, hits in idx.commands.items():
        for sec, _ in hits:
            shown.setdefault(sec.page, set()).add(name)
    ranked = []
    for page, text in idx.text.items():
        n = folder_mentions(text, folder)
        if n:   # pages that name the folder, ranked by how much of it they walk through
            ranked.append((n + len(shown.get(page, ())), page))
    if not ranked:
        return None
    ranked.sort(key=lambda x: (-x[0], x[1]))
    best = ranked[0][1]
    # No clear winner among pages of one docs chapter (one tutorial per board or
    # per technology): link the chapter's overview page instead.
    if len(ranked) > 1 and ranked[1][0] * 2 > ranked[0][0]:
        chapter = os.path.dirname(best)
        overview = f"{chapter}/index.rst" if chapter else ""
        if overview in idx.pages and os.path.dirname(ranked[1][1]) == chapter:
            best = overview
    return Section(best, idx.pages.get(best, best), "", idx.pages.get(best, best))


def command_section(root: str, folder: str, command: str, shared: bool = True) -> Optional[Section]:
    """The section that shows `make <command>`, from a page about `folder` if possible.

    shared: the command comes from Chipyard's common makefiles (it is in
    `make help`), so a page showing it from another folder still applies.
    Otherwise only pages that name this folder count.
    """
    idx = index(root)
    hits = idx.commands.get(command)
    if not hits:
        return None
    home = folder_page(root, folder)

    def at_home(page: str) -> bool:
        # The folder's page, or any page of its chapter when that page is the chapter overview.
        return home is not None and (page == home.page or (home.page.endswith("index.rst") and
                                                            os.path.dirname(page) == os.path.dirname(home.page)))
    if not shared:
        hits = [h for h in hits if folder_mentions(idx.text[h[0].page], folder) or at_home(h[0].page)]
        if not hits:
            return None

    def score(hit):
        sec, chunk = hit
        return (at_home(sec.page),
                folder_mentions(chunk, folder) > 0,
                folder_mentions(idx.text[sec.page], folder))
    return max(hits, key=score)[0]


def documented_commands(root: str, folder: str) -> List[str]:
    """Commands the docs run in this folder (`make X` on pages mainly about it)."""
    idx = index(root)
    out = []
    for name, hits in idx.commands.items():
        for sec, chunk in hits:
            home = folder_page(root, folder)
            if folder_mentions(chunk, folder) or (home and sec.page == home.page):
                out.append(name)
                break
    return out
