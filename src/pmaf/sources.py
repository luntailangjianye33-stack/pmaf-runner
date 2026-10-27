"""Local JSON-stat decoding and HTML table inspection; no forecast API calls."""

import itertools, json, re
from html.parser import HTMLParser
from decimal import Decimal

from .configuration import read_json as read


def history_stride(j, key):
    rows = []
    for t in sorted(j["dimension"]["time"]["category"]["index"]):
        ix = 0
        for d, n in zip(j["id"], j["size"]):
            ix = (
                ix * n
                + j["dimension"][d]["category"]["index"][t if d == "time" else key[d]]
            )
        v = j.get("value", {}).get(str(ix))
        if v is not None:
            rows.append(
                {
                    "period": t,
                    "value": v,
                    "status_flag": j.get("status", {}).get(str(ix), ""),
                }
            )
    return rows


def history_independent(j, key):
    """Separate Cartesian decoder for validation, not the builder's stride calculation."""
    axes = [
        [
            k
            for k, v in sorted(
                j["dimension"][d]["category"]["index"].items(), key=lambda kv: kv[1]
            )
        ]
        for d in j["id"]
    ]
    result = {}
    for ix, coords in enumerate(itertools.product(*axes)):
        dims = dict(zip(j["id"], coords))
        if all(dims[d] == k for d, k in key.items()):
            v = j.get("value", {}).get(str(ix))
            if v is not None:
                result[dims["time"]] = (v, j.get("status", {}).get(str(ix), ""))
    return result


class Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables = []
        self.table = None
        self.row = None
        self.cell = None
        self.title = ""
        self.intitle = False

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.intitle = True
        if tag == "table":
            self.table = []
        if tag == "tr" and self.table is not None:
            self.row = []
        if tag in ("td", "th") and self.row is not None:
            self.cell = []

    def handle_data(self, data):
        if self.intitle:
            self.title += data
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag == "title":
            self.intitle = False
        if tag in ("td", "th") and self.cell is not None:
            self.row.append(re.sub(r"\s+", " ", " ".join(self.cell)).strip())
            self.cell = None
        if tag == "tr" and self.row is not None:
            self.table.append(self.row)
            self.row = None
        if tag == "table" and self.table is not None:
            self.tables.append(self.table)
            self.table = None


def inspect_html(path):
    x = Tables()
    x.feed(path.read_text(encoding="utf-8"))
    return x


def decimal_value(text):
    text = text.replace("−", "-").replace("–", "-").replace("%", "").strip()
    if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", text):
        raise ValueError("not a plain numeric cell: " + text)
    return Decimal(text)
