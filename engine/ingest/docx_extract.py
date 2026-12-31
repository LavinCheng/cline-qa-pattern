"""Secure, bounded DOCX reader extracting logical tables, footnotes and evidence source maps.

Uses only Python stdlib (zipfile + xml.etree.ElementTree). Rejects symlinks,
traversal paths, zip bombs, VBA macros, external relationships and XML DTD/XXE.
Merged cells carry the source cell's evidence ID; plain empty cells are NEVER forward-filled.
"""
import os
from pathlib import Path
import re
import stat
import xml.etree.ElementTree as ET
import zipfile

from . import DocxError

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_W = f"{{{_W_NS}}}"
_MAX_UNCOMPRESSED_BYTES = 16 * 1024 * 1024
_MAX_ENTRIES = 256
_UNIT_RE = re.compile(r"\b(nm|um|µm|μm|纳米|微米)\b", re.I)
_INJECTION_RE = re.compile(
    r"(?:ignore\s+(?:all\s+)?previous\s+instructions|call\s+tool|system\s*prompt|"
    r"忽略(?:之前|上述)(?:所有)?指令|调用工具)",
    re.I,
)


def _open_regular_zip(path: Path) -> zipfile.ZipFile:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise DocxError("BAD_DOCX") from None
    handle = os.fdopen(fd, "rb")
    try:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            handle.close()
            raise DocxError("BAD_DOCX")
        zf = zipfile.ZipFile(handle, "r")
    except (zipfile.BadZipFile, OSError):
        handle.close()
        raise DocxError("BAD_DOCX") from None
    return zf


def _validate_archive(zf: zipfile.ZipFile) -> None:
    infos = zf.infolist()
    if len(infos) > _MAX_ENTRIES:
        raise DocxError("ZIP_LIMIT")
    total = 0
    for info in infos:
        name = info.filename
        if name.startswith("/") or name.startswith("\\") or ".." in Path(name).parts:
            raise DocxError("ZIP_TRAVERSAL")
        if "vbaproject.bin" in name.lower():
            raise DocxError("MACRO_FORBIDDEN")
        total += info.file_size
        if total > _MAX_UNCOMPRESSED_BYTES:
            raise DocxError("ZIP_LIMIT")
        if name.lower().endswith(".rels"):
            raw = zf.read(info)
            if b"TargetMode=\"External\"" in raw or b"TargetMode='External'" in raw:
                raise DocxError("EXTERNAL_REL_FORBIDDEN")


def _safe_parse_xml(data: bytes) -> ET.Element:
    upper = data.upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        raise DocxError("XXE_FORBIDDEN")
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        raise DocxError("MALFORMED_XML") from None


def _text_of(elem: ET.Element) -> str:
    return "".join(t.text or "" for t in elem.iter(f"{_W}t")).strip()


def _detect_unit(text: str) -> str | None:
    m = _UNIT_RE.search(text)
    if not m:
        return None
    u = m.group(1).lower()
    return "nm" if u in ("nm", "纳米") else "um"


def _extract_footnotes(zf: zipfile.ZipFile) -> dict[str, str]:
    if "word/footnotes.xml" not in zf.namelist():
        return {}
    root = _safe_parse_xml(zf.read("word/footnotes.xml"))
    notes: dict[str, str] = {}
    for fn in root.findall(f".//{_W}footnote"):
        fid = fn.get(f"{_W}id")
        if fid is not None:
            notes[fid] = _text_of(fn)
    return notes


def extract_docx(path: Path) -> dict:
    """Extract tables, source-map evidence bindings, open issues and rule Markdown."""
    with _open_regular_zip(path) as zf:
        _validate_archive(zf)
        if "word/document.xml" not in zf.namelist():
            raise DocxError("MISSING_DOCUMENT_XML")
        doc_root = _safe_parse_xml(zf.read("word/document.xml"))
        footnotes = _extract_footnotes(zf)

    body = doc_root.find(f"{_W}body")
    if body is None:
        raise DocxError("MALFORMED_XML")

    source_map: dict[str, dict] = {}
    tables: list[dict] = []
    issues: list[dict] = []
    md_lines: list[str] = []
    heading_stack: list[str] = []
    para_idx = 0
    table_idx = 0
    pending_title: str | None = None
    last_table: dict | None = None

    def record_issue(code: str, evidence_id: str, detail: str = "") -> None:
        issues.append({
            "issueId": f"I{len(issues) + 1:03}",
            "code": code,
            "evidenceId": evidence_id,
            "detail": detail,
            "status": "OPEN",
        })

    for child in list(body):
        tag = child.tag
        if tag == f"{_W}p":
            para_idx += 1
            text = _text_of(child)
            eid = f"P{para_idx}"

            # Check for embedded figure/drawing without textual rule spec
            if child.find(f".//{_W}drawing") is not None:
                source_map[eid] = {"kind": "figure", "location": f"paragraph:{para_idx}", "text": text}
                record_issue("MISSING_FIGURE_SPEC", eid, "Embedded figure requires engineer confirmation")
                continue

            # Check style for heading
            pstyle = child.find(f".//{_W}pStyle")
            style_val = pstyle.get(f"{_W}val", "") if pstyle is not None else ""
            if style_val.lower().startswith("heading"):
                level_str = "".join(ch for ch in style_val if ch.isdigit())
                level = max(1, min(6, int(level_str))) if level_str else 1
                heading_stack = heading_stack[: level - 1] + [text]
                md_lines.append(f"{'#' * level} {text}")
                source_map[eid] = {"kind": "heading", "location": f"paragraph:{para_idx}", "text": text}
                continue

            if not text:
                continue
            source_map[eid] = {"kind": "paragraph", "location": f"paragraph:{para_idx}", "text": text}
            if _INJECTION_RE.search(text):
                record_issue("UNTRUSTED_DIRECTIVE", eid, "Document text treated as inert data")
            pending_title = text

            # Footnote references inside paragraph
            for ref in child.findall(f".//{_W}footnoteReference"):
                fid = ref.get(f"{_W}id", "")
                nid = f"N{fid}"
                if fid in footnotes:
                    source_map[nid] = {"kind": "footnote", "location": f"footnote:{fid}", "text": footnotes[fid]}
                    md_lines.append(f"[{nid}] {footnotes[fid]}")
                else:
                    record_issue("BROKEN_FOOTNOTE", eid, f"Missing footnote id={fid}")

        elif tag == f"{_W}tbl":
            table_idx += 1
            tid = f"T{table_idx}"
            title_text = pending_title or ""
            pending_title = None
            title_id = f"{tid}.title"
            source_map[title_id] = {"kind": "table_title", "location": f"table:{table_idx}.title", "text": title_text}

            logical_rows: list[list[dict]] = []
            prev_vmerge: dict[int, dict] = {}
            max_cols = 0

            for r_idx, tr in enumerate(child.findall(f"{_W}tr"), 1):
                col = 0
                row_cells: list[dict] = []
                for tc in tr.findall(f"{_W}tc"):
                    tcpr = tc.find(f"{_W}tcPr")
                    span = 1
                    vmerge_state: str | None = None
                    if tcpr is not None:
                        gs = tcpr.find(f"{_W}gridSpan")
                        if gs is not None and gs.get(f"{_W}val", "").isdigit():
                            span = max(1, int(gs.get(f"{_W}val", "1")))
                        vm = tcpr.find(f"{_W}vMerge")
                        if vm is not None:
                            vmerge_state = vm.get(f"{_W}val", "continue") or "continue"

                    cell_text = _text_of(tc)
                    cell_eid = f"{tid}.r{r_idx}.c{col + 1}"

                    # Inspect footnote references inside the cell
                    cell_notes: list[str] = []
                    for ref in tc.findall(f".//{_W}footnoteReference"):
                        fid = ref.get(f"{_W}id", "")
                        nid = f"N{fid}"
                        if fid in footnotes:
                            source_map[nid] = {"kind": "footnote", "location": f"footnote:{fid}", "text": footnotes[fid]}
                            cell_notes.append(nid)
                        else:
                            record_issue("BROKEN_FOOTNOTE", cell_eid, f"Missing footnote id={fid}")

                    if _INJECTION_RE.search(cell_text):
                        record_issue("UNTRUSTED_DIRECTIVE", cell_eid, "Document text treated as inert data")

                    if vmerge_state == "continue" and col in prev_vmerge:
                        inherited = prev_vmerge[col]
                        entry = {
                            "col": col + 1,
                            "text": inherited["text"],
                            "evidenceId": inherited["evidenceId"],
                            "mergedFrom": inherited["evidenceId"],
                            "notes": cell_notes,
                        }
                    else:
                        source_map[cell_eid] = {
                            "kind": "cell",
                            "location": f"table:{table_idx}.row:{r_idx}.col:{col + 1}",
                            "text": cell_text,
                        }
                        # Plain empty cell without vMerge MUST NOT be forward-filled.
                        if r_idx > 1 and cell_text == "" and vmerge_state is None:
                            record_issue("BLANK_CELL", cell_eid, "Blank cell without merge marker requires review")
                        entry = {
                            "col": col + 1,
                            "text": cell_text,
                            "evidenceId": cell_eid,
                            "mergedFrom": None,
                            "notes": cell_notes,
                        }
                        if vmerge_state == "restart":
                            prev_vmerge[col] = entry
                        elif vmerge_state is None and col in prev_vmerge:
                            del prev_vmerge[col]

                    for offset in range(span):
                        row_cells.append({**entry, "col": col + 1 + offset})
                        if offset > 0 and vmerge_state == "restart":
                            prev_vmerge[col + offset] = entry
                    col += span

                max_cols = max(max_cols, col)
                logical_rows.append(row_cells)

            headers = [c["text"] for c in logical_rows[0]] if logical_rows else []
            unit = _detect_unit(title_text) or _detect_unit(" ".join(headers))

            # Check continuation table compatibility
            is_continuation = ("续表" in title_text or "continued" in title_text.lower())
            if is_continuation and last_table is not None:
                if headers != last_table["headers"]:
                    record_issue("CONTINUATION_CONFLICT", title_id, "Header or column order differs from prior table")
                if unit is None and last_table["unit"] is not None:
                    record_issue("CONTINUATION_CONFLICT", title_id, "Continuation table missing unit declaration")
                elif unit is not None and last_table["unit"] is not None and unit != last_table["unit"]:
                    record_issue("CONTINUATION_CONFLICT", title_id, "Continuation table unit differs from prior table")

            table_obj = {
                "tableId": tid,
                "title": title_text,
                "titleEvidenceId": title_id,
                "headingStack": list(heading_stack),
                "headers": headers,
                "unit": unit,
                "colCount": max_cols,
                "rows": logical_rows,
                "isContinuation": is_continuation,
            }
            tables.append(table_obj)
            last_table = table_obj

            # Emit rule-level evidence-tagged Markdown
            md_lines.append(f"[{title_id}] {title_text}")
            for h_idx, h_text in enumerate(headers, 1):
                md_lines.append(f"[{tid}.h{h_idx}] {h_text}")
            for r_idx, row in enumerate(logical_rows[1:], 2):
                joined = " | ".join(c["text"] for c in row)
                md_lines.append(f"[{tid}.r{r_idx}] {joined}")
                for c in row:
                    for nid in c["notes"]:
                        md_lines.append(f"[{nid}] {footnotes[nid[1:]]}")

    return {
        "version": 1,
        "tables": tables,
        "sourceMap": source_map,
        "issues": issues,
        "rulesMarkdown": "\n".join(md_lines),
    }


def build_synthetic_docx(
    path: Path,
    elements: list[dict],
    *,
    footnotes: dict[str, str] | None = None,
    extra_entries: dict[str, bytes] | None = None,
    external_rel: bool = False,
    raw_document_xml: bytes | None = None,
) -> Path:
    """Create a minimal valid (or deliberately faulty) synthetic DOCX for unit tests."""
    if raw_document_xml is not None:
        doc_xml = raw_document_xml
    else:
        body_parts = []
        for elem in elements:
            kind = elem["kind"]
            if kind == "heading":
                lvl = elem.get("level", 1)
                body_parts.append(
                    f'<w:p><w:pPr><w:pStyle w:val="Heading{lvl}"/></w:pPr>'
                    f'<w:r><w:t>{elem["text"]}</w:t></w:r></w:p>'
                )
            elif kind == "p":
                note_xml = "".join(
                    f'<w:r><w:footnoteReference w:id="{fid}"/></w:r>'
                    for fid in elem.get("footnotes", [])
                )
                body_parts.append(f'<w:p><w:r><w:t>{elem["text"]}</w:t></w:r>{note_xml}</w:p>')
            elif kind == "figure":
                body_parts.append('<w:p><w:r><w:drawing/></w:r></w:p>')
            elif kind == "table":
                row_parts = []
                for row in elem["rows"]:
                    tc_parts = []
                    for cell in row:
                        if isinstance(cell, str):
                            cell = {"text": cell}
                        tcpr = ""
                        if cell.get("span", 1) > 1:
                            tcpr += f'<w:gridSpan w:val="{cell["span"]}"/>'
                        if cell.get("vmerge") == "restart":
                            tcpr += '<w:vMerge w:val="restart"/>'
                        elif cell.get("vmerge") == "continue":
                            tcpr += '<w:vMerge/>'
                        tcpr_xml = f"<w:tcPr>{tcpr}</w:tcPr>" if tcpr else ""
                        note_xml = "".join(
                            f'<w:r><w:footnoteReference w:id="{fid}"/></w:r>'
                            for fid in cell.get("footnotes", [])
                        )
                        tc_parts.append(
                            f'<w:tc>{tcpr_xml}<w:p><w:r><w:t>{cell.get("text", "")}</w:t></w:r>{note_xml}</w:p></w:tc>'
                        )
                    row_parts.append(f"<w:tr>{''.join(tc_parts)}</w:tr>")
                body_parts.append(f"<w:tbl>{''.join(row_parts)}</w:tbl>")
        doc_xml = (
            f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<w:document xmlns:w="{_W_NS}"><w:body>{"".join(body_parts)}</w:body></w:document>'
        ).encode("utf-8")

    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", doc_xml)
        if footnotes is not None:
            fn_xml = "".join(
                f'<w:footnote w:id="{fid}"><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:footnote>'
                for fid, text in footnotes.items()
            )
            zf.writestr(
                "word/footnotes.xml",
                f'<?xml version="1.0" encoding="UTF-8"?>'
                f'<w:footnotes xmlns:w="{_W_NS}">{fn_xml}</w:footnotes>'.encode("utf-8"),
            )
        if external_rel:
            zf.writestr(
                "word/_rels/document.xml.rels",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://example.com/ext" Target="https://evil.invalid" TargetMode="External"/>'
                '</Relationships>'.encode("utf-8"),
            )
        if extra_entries:
            for name, payload in extra_entries.items():
                zf.writestr(name, payload)
    return path
