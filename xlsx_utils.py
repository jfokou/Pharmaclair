import csv
import datetime as dt
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from xml.sax.saxutils import escape

_BUILTIN_DATE_NUMFMTS = {14, 15, 16, 17, 18, 19, 20, 21, 22, 45, 46, 47}


def _col_to_idx(ref):
    letters = "".join(ch for ch in ref if ch.isalpha()).upper()
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(0, idx - 1)


def _idx_to_col(idx):
    res = ""
    n = idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


def excel_serial_to_date(serial):
    """Convertit un numéro de série Excel en date calendaire exacte (base 1899-12-30, sans décalage horaire)."""
    n = int(float(serial))
    if n < 60:
        return dt.date(1899, 12, 31) + dt.timedelta(days=n)
    return dt.date(1899, 12, 30) + dt.timedelta(days=n)


def date_to_excel_serial(d):
    return (d - dt.date(1899, 12, 30)).days


def _is_date_format_code(code):
    if not code:
        return False
    cleaned = re.sub(r'"[^"]*"', "", code)
    cleaned = re.sub(r"\[[^\]]*\]", "", cleaned).lower()
    return any(ch in cleaned for ch in ("y", "d")) and "#" not in cleaned


def _parse_styles_date_xfs(zf):
    date_xfs = set()
    if "xl/styles.xml" not in zf.namelist():
        return date_xfs
    root = ET.fromstring(zf.read("xl/styles.xml"))
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    custom_fmts = {}
    for nf in root.findall(".//s:numFmts/s:numFmt", ns):
        try:
            fid = int(nf.attrib.get("numFmtId", -1))
            custom_fmts[fid] = nf.attrib.get("formatCode", "")
        except Exception:
            pass
    for idx, xf in enumerate(root.findall(".//s:cellXfs/s:xf", ns)):
        try:
            fid = int(xf.attrib.get("numFmtId", 0))
            if fid in _BUILTIN_DATE_NUMFMTS or _is_date_format_code(custom_fmts.get(fid, "")):
                date_xfs.add(idx)
        except Exception:
            pass
    return date_xfs


def _parse_shared_strings(zf):
    if "xl/sharedStrings.xml" not in zf.namelist():
        return []
    root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    strings = []
    for si in root.findall("s:si", ns):
        t_el = si.find("s:t", ns)
        if t_el is not None:
            strings.append(t_el.text or "")
        else:
            parts = [el.text or "" for el in si.findall(".//s:t", ns)]
            strings.append("".join(parts))
    return strings


def _first_sheet_path(zf):
    names = set(zf.namelist())
    if "xl/worksheets/sheet1.xml" in names:
        return "xl/worksheets/sheet1.xml"
    sheets = sorted(n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
    if not sheets:
        raise ValueError("Aucune feuille trouvée dans le fichier Excel.")
    return sheets[0]


def read_xlsx_bytes(raw_bytes):
    """Lit un fichier .xlsx (bytes) et retourne (headers, data_rows)."""
    with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
        shared = _parse_shared_strings(zf)
        date_xfs = _parse_styles_date_xfs(zf)
        sheet_path = _first_sheet_path(zf)
        root = ET.fromstring(zf.read(sheet_path))

    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    all_rows = []
    max_col = 0
    for row_el in root.findall(".//s:sheetData/s:row", ns):
        row_dict = {}
        fallback_col = 0
        for c_el in row_el.findall("s:c", ns):
            ref = c_el.attrib.get("r", "")
            col_idx = _col_to_idx(ref) if ref else fallback_col
            fallback_col = col_idx + 1
            max_col = max(max_col, col_idx + 1)
            ctype = c_el.attrib.get("t", "")
            s_idx = int(c_el.attrib["s"]) if c_el.attrib.get("s", "").isdigit() else -1
            v_el = c_el.find("s:v", ns)
            val = ""
            if ctype == "s" and v_el is not None and v_el.text is not None:
                si = int(v_el.text)
                val = shared[si] if 0 <= si < len(shared) else ""
            elif ctype == "inlineStr":
                parts = [el.text or "" for el in c_el.findall(".//s:is//s:t", ns)]
                val = "".join(parts)
            elif ctype == "b" and v_el is not None:
                val = "1" if v_el.text == "1" else "0"
            elif v_el is not None and v_el.text is not None:
                raw_v = v_el.text
                if ctype in ("str", "e"):
                    val = raw_v
                elif s_idx in date_xfs:
                    try:
                        val = excel_serial_to_date(raw_v)
                    except Exception:
                        val = raw_v
                else:
                    val = raw_v
            row_dict[col_idx] = val
        if any(str(v).strip() != "" for v in row_dict.values()):
            all_rows.append(row_dict)

    if not all_rows:
        return [], []
    headers = [str(all_rows[0].get(i, "")).strip() for i in range(max_col)]
    data_rows = []
    for rdict in all_rows[1:]:
        row_list = [rdict.get(i, "") for i in range(max_col)]
        if any(str(x).strip() != "" for x in row_list):
            data_rows.append(row_list)
    return headers, data_rows


def read_csv_bytes(raw_bytes):
    """Lit un fichier .csv (UTF-8/BOM/Latin-1, ; ou ,) et retourne (headers, data_rows)."""
    text = None
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("Encodage CSV non supporté.")
    first_line = text.splitlines()[0] if text.splitlines() else ""
    delim = ";" if first_line.count(";") >= first_line.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    rows = [r for r in reader if any(str(x).strip() != "" for x in r)]
    if not rows:
        return [], []
    return [str(h).strip() for h in rows[0]], rows[1:]


def write_xlsx_bytes(headers, rows):
    """Génère un fichier .xlsx valide (bytes) avec en-têtes en gras."""
    def _cell_xml(col_idx, row_idx, val, is_header=False):
        ref = f"{_idx_to_col(col_idx)}{row_idx}"
        s_attr = ' s="1"' if is_header else ""
        if isinstance(val, dt.date) and not isinstance(val, dt.datetime):
            serial = date_to_excel_serial(val)
            return f'<c r="{ref}" s="2"><v>{serial}</v></c>'
        if isinstance(val, (int, float)) and not isinstance(val, bool) and not is_header:
            return f'<c r="{ref}"{s_attr}><v>{val}</v></c>'
        txt = escape("" if val is None else str(val))
        return f'<c r="{ref}" t="inlineStr"{s_attr}><is><t>{txt}</t></is></c>'

    sheet_rows = []
    hdr_cells = "".join(_cell_xml(ci, 1, h, is_header=True) for ci, h in enumerate(headers))
    sheet_rows.append(f'<row r="1">{hdr_cells}</row>')
    for ri, row in enumerate(rows, start=2):
        cells = "".join(_cell_xml(ci, ri, row[ci] if ci < len(row) else "") for ci in range(len(headers)))
        sheet_rows.append(f'<row r="{ri}">{cells}</row>')

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(sheet_rows)}</sheetData>'
        '</worksheet>'
    )
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
        '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="3">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
        '<xf numFmtId="14" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
        '</cellXfs>'
        '</styleSheet>'
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Stock" sheetId="1" r:id="rId1"/></sheets>'
        '</workbook>'
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '</Relationships>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '</Types>'
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/styles.xml", styles_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buf.getvalue()
