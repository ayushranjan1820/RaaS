"""Deterministic XLSX inspector (stdlib only) - the `spreadsheet-structure` skill script.

Prints JSON: sheets (name, state, dimension), merged ranges, data validations
(including cross-sheet list sources) and header candidates per sheet.
Production version: defusedxml + zip-bomb limits; this spike version enforces
basic size limits only.
"""

from __future__ import annotations

import json
import re
import sys
import zipfile
import xml.etree.ElementTree as ET

MAX_UNCOMPRESSED = 50 * 1024 * 1024
NS = {
    "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
}
REF = re.compile(r"([A-Z]+)(\d+)")


def read(z: zipfile.ZipFile, name: str) -> ET.Element:
    data = z.read(name)
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise ValueError(f"DTDs are not allowed: {name}")
    return ET.fromstring(data)


def inspect(path: str) -> dict[str, object]:
    with zipfile.ZipFile(path) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_UNCOMPRESSED:
            raise ValueError("workbook too large when decompressed")
        strings = [
            "".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t"))
            for si in read(z, "xl/sharedStrings.xml").findall("m:si", NS)
        ] if "xl/sharedStrings.xml" in z.namelist() else []
        rels = {
            r.get("Id"): r.get("Target")
            for r in read(z, "xl/_rels/workbook.xml.rels").findall("pr:Relationship", NS)
        }
        sheets = []
        sheets_el = read(z, "xl/workbook.xml").find("m:sheets", NS)
        for sh in list(sheets_el) if sheets_el is not None else []:
            target = rels[sh.get(f"{{{NS['r']}}}id")].lstrip("/")
            ws = read(z, target if target.startswith("xl/") else f"xl/{target}")
            rows: dict[int, dict[str, str]] = {}
            for c in ws.iter(f"{{{NS['m']}}}c"):
                v = c.find("m:v", NS)
                if v is None or v.text is None:
                    continue
                col, r = REF.fullmatch(c.get("r", "")).groups()  # type: ignore[union-attr]
                text = strings[int(v.text)] if c.get("t") == "s" else v.text
                rows.setdefault(int(r), {})[col] = text
            merged = [m.get("ref") for m in ws.iter(f"{{{NS['m']}}}mergeCell")]
            validations = [
                {
                    "type": dv.get("type"),
                    "sqref": dv.get("sqref"),
                    "formula1": (dv.findtext("m:formula1", default="", namespaces=NS)),
                }
                for dv in ws.iter(f"{{{NS['m']}}}dataValidation")
            ]
            header_candidates = [
                {"row": n, "cells": cells}
                for n, cells in sorted(rows.items())
                if len(cells) >= 3 and all(not x.replace(".", "").isdigit() for x in cells.values())
            ][:3]
            sheets.append(
                {
                    "name": sh.get("name"),
                    "state": sh.get("state", "visible"),
                    "rows": len(rows),
                    "merged": merged,
                    "validations": validations,
                    "header_candidates": header_candidates,
                    "sample_rows": [
                        {"row": n, "cells": cells} for n, cells in sorted(rows.items())[:8]
                    ],
                }
            )
    return {"sheets": sheets}


if __name__ == "__main__":
    print(json.dumps(inspect(sys.argv[1])))
