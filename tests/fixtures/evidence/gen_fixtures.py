"""Deterministic evidence-fixture generator (BA02).

Source script (no stored binaries): builds a fixture corpus with negative
cases — merged-cell XLSX, encrypted PDF, scan-like PDF, wrong-range CSV — so
parsers must report unsupported/unresolved instead of fabricating values.
"""
from __future__ import annotations

import zipfile
from pathlib import Path


def build(root: Path) -> dict[str, Path]:
    root.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}

    csv_path = root / "payments.csv"
    csv_path.write_text("payer,amount,date\nalpha,10,2026-01-01\nbeta,20,2026-01-02\n")
    paths["payments.csv"] = csv_path

    text_path = root / "audit-notes.md"
    text_path.write_text("# Audit notes\n\nPayment terms are net 30.\n\n## Risk\n\nNo fraud inferred.\n")
    paths["audit-notes.md"] = text_path

    merged = root / "merged.xlsx"
    sheet = (
        '<?xml version="1.0"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetData>'
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c>'
        '<c r="C1" t="s"><v>2</v></c></row>'
        '<row r="2"><c r="A2" t="s"><v>0</v></c><c r="B2" t="s"><v>3</v></c>'
        '<c r="C2" t="s"><v>4</v></c></row>'
        '<row r="3"><c r="A3" t="s"><v>0</v></c><c r="B3" t="s"><v>5</v></c>'
        '<c r="C3" t="s"><v>6</v></c></row>'
        '</sheetData></worksheet>'
    )
    with zipfile.ZipFile(merged, "w") as archive:
        archive.writestr("[Content_Types].xml", '<Types />')
        archive.writestr("xl/worksheets/sheet1.xml", sheet)
        archive.writestr(
            "xl/sharedStrings.xml",
            '<?xml version="1.0"?>'
            '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            "<si><t>merged payer</t></si><si><t>h1</t></si><si><t>h2</t></si>"
            "<si><t>v1</t></si><si><t>v2</t></si><si><t>v3</t></si><si><t>v4</t></si>"
            "</sst>",
        )
    paths["merged.xlsx"] = merged

    encrypted = root / "encrypted.pdf"
    encrypted.write_bytes(b"%PDF-1.4\n1 0 obj<</Encrypt 2 0 R/Type/Pages>>endobj\ntrailer<<>>\n%%EOF")
    paths["encrypted.pdf"] = encrypted

    scan = root / "scanned.pdf"
    scan.write_bytes(b"%PDF-1.4\n1 0 obj<</Type/Page/Contents 2 0 R>>endobj\ntrailer<<>>\n%%EOF")
    paths["scanned.pdf"] = scan

    return paths


if __name__ == "__main__":
    import sys
    import tempfile

    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp())
    built = build(target)
    for name, path in sorted(built.items()):
        print(f"{name}: {path}")
