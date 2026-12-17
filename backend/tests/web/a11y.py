"""
A small structural accessibility check for rendered pages.

Not a substitute for testing with real screen readers; it catches the
regressions that matter most and are easy to miss in review:
lang, title, one h1, labelled controls, named buttons and links, distinct
link names, table headers, unique ids.
"""

from collections import Counter
from html.parser import HTMLParser

VOID = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "source",
    "track",
    "wbr",
}


class _Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lang = None
        self.title = ""
        self.h1 = 0
        self.ids = []
        self.label_for = set()
        self.controls = []  # (tag, attrs, inside_label)
        self.tables = 0
        self.table_th = 0
        self.stack = []  # open elements: [tag, attrs, text]
        self.buttons = []  # accessible text
        self.links = []  # (text, href)
        self._in_title = False
        self._label_depth = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "id" in a:
            self.ids.append(a["id"])
        if tag == "html":
            self.lang = a.get("lang")
        elif tag == "title":
            self._in_title = True
        elif tag == "h1":
            self.h1 += 1
        elif tag == "label":
            self._label_depth += 1
            if a.get("for"):
                self.label_for.add(a["for"])
        elif tag in ("input", "select", "textarea"):
            self.controls.append((tag, a, self._label_depth > 0))
        elif tag == "table":
            self.tables += 1
        elif tag == "th":
            self.table_th += 1
        if tag not in VOID:
            self.stack.append([tag, a, ""])

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag == "label":
            self._label_depth -= 1
        while self.stack:
            t, a, text = self.stack.pop()
            if t == "button":
                self.buttons.append((a.get("aria-label") or text).strip())
            elif t == "a" and "href" in a:
                self.links.append(((a.get("aria-label") or text).strip(), a["href"]))
            if self.stack:
                self.stack[-1][2] += " " + text
            if t == tag:
                break

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self.stack:
            self.stack[-1][2] += data


def problems(html: str) -> list[str]:
    p = _Page()
    p.feed(html)
    found = []
    if not p.lang:
        found.append("<html> has no lang")
    if not p.title.strip():
        found.append("empty <title>")
    if p.h1 != 1:
        found.append(f"expected exactly one <h1>, found {p.h1}")
    for id_, n in Counter(p.ids).items():
        if n > 1:
            found.append(f"duplicate id {id_!r}")
    for tag, a, inside_label in p.controls:
        if a.get("type") in ("hidden", "submit", "button"):
            continue
        labelled = (
            inside_label
            or a.get("id") in p.label_for
            or a.get("aria-label")
            or a.get("aria-labelledby")
        )
        if not labelled:
            found.append(f"unlabelled <{tag} name={a.get('name')!r}>")
    for text in p.buttons:
        if not text:
            found.append("button without an accessible name")
    by_name: dict[str, set] = {}
    for text, href in p.links:
        name = " ".join(text.split())
        if not name:
            found.append(f"link without text to {href!r}")
        by_name.setdefault(name.lower(), set()).add(href.split("#")[0])
    for name, hrefs in by_name.items():
        if name and len(hrefs) > 1:
            found.append(
                f"links named {name!r} go to different places: {sorted(hrefs)}"
            )
    if p.tables and not p.table_th:
        found.append("table without header cells")
    return found
