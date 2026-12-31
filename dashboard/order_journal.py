"""Read-only reconciliation and Excel export for the dashboard's MT5 snapshots."""

from datetime import date, datetime, timezone
from io import BytesIO
from math import isfinite
import re
from xml.etree.ElementTree import Element, SubElement, tostring
from zipfile import ZIP_DEFLATED, ZipFile

EA_LABELS = {
    "scalper": "Sniper Scalper",
    "reaction": "Zone Reaction",
    "unknown": "EA belum tercatat",
}

OUTCOMES = {
    "DEAL_REASON_TP": "Kena TP",
    "DEAL_REASON_SL": "Kena SL",
    "DEAL_REASON_SO": "Stop Out",
    "DEAL_REASON_CLIENT": "Ditutup manual · desktop",
    "DEAL_REASON_MOBILE": "Ditutup manual · HP",
    "DEAL_REASON_WEB": "Ditutup manual · web",
    "DEAL_REASON_EXPERT": "Ditutup EA",
    "REVERSAL": "Pembalikan posisi",
}


def order_ea(row):
    evidence = row["evidence"]
    if re.match(r"^(?:NECKLINE (?:BUY|SELL) \||(?:BTCUSD|XAUUSD) M15 .+ \| Sweep dan reclaim M1 \| ref )", evidence):
        return "reaction"
    if re.match(r"^(?:Continuation|Reversal|Transisi) (?:BUY|SELL) · .+ \| M5 ", evidence):
        return "scalper"
    return "unknown"


def journal_date(value):
    """Return a canonical ISO calendar date, or None for an invalid value."""
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return None
    return value if day.isoformat() == value else None


def broker_close_utc(value, broker_zone):
    try:
        wall = datetime.strptime(value, "%Y.%m.%d %H:%M:%S")
    except ValueError:
        return None
    # A repeated or skipped wall-clock hour cannot be resolved from the snapshot alone.
    first = wall.replace(tzinfo=broker_zone, fold=0)
    second = wall.replace(tzinfo=broker_zone, fold=1)
    return first.astimezone(timezone.utc).isoformat() if first.utcoffset() == second.utcoffset() else None


def order_book(*snapshots, broker_zone=None):
    sources = sorted((item for item in snapshots if item.get("available")),
                     key=lambda item: item["written_at"], reverse=True)
    if not sources:
        return {"available": False, "rows": [], "history_pairs": []}

    newest = sources[0]
    sources = [source for source in sources if source["currency"] == newest["currency"]]
    active = {(row["pair"], row["kind"], row["ticket"]): row | {"currency": newest["currency"]}
              for row in newest["orders"] if row["kind"] != "closed"}
    closed = {}
    for source in sources:
        for row in source["orders"]:
            key = (row["pair"], row["kind"], row["ticket"])
            target = closed if row["kind"] == "closed" else active
            if key not in target:
                if target is closed:
                    closed[key] = row | {"currency": source["currency"]}
                continue
            for field in ("entry_risk", "risk_pct", "planned_risk", "evidence", "opened"):
                if target[key].get(field) in (None, "") and row.get(field) not in (None, ""):
                    target[key][field] = row[field]
    history_pairs = sorted({source["snapshot_pair"] for source in sources
                            if source["decision"].get("history_status") == "ok"})
    rows = list(active.values()) + sorted(closed.values(), key=lambda row: row["closed"], reverse=True)
    for row in rows:
        ea = order_ea(row)
        row["ea"] = ea
        row["ea_label"] = (EA_LABELS[ea] + " · " + row["pair"]) if ea == "scalper" else EA_LABELS[ea]
        row["status_label"] = (OUTCOMES.get(row["outcome"], "Ditutup") if row["kind"] == "closed"
                               else "Terbuka" if row["kind"] == "position" else "Pending")
        if row["kind"] == "closed":
            row["closed_date"] = journal_date(row["closed"].split(" ", 1)[0].replace(".", "-"))
            row["closed_utc"] = broker_close_utc(row["closed"], broker_zone) if broker_zone else None
    return {"available": True, "rows": rows, "history_pairs": history_pairs,
            "broker_timezone": broker_zone.key if broker_zone else None}


def _number(value):
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None
    return number if isfinite(number) else None


def journal_workbook(orders, local_timezone=None):
    """Generate formula-free OOXML without an extra dashboard runtime dependency."""
    headers = ("Pair", "EA", "Status", "Arah", "Tiket deal", "Posisi", "Buka · waktu broker",
               "Tutup · waktu broker", "Lot", "Entry", "SL awal", "TP awal", "Exit", "P/L deal keluar",
               "Mata uang", "Risiko awal", "Risiko rencana (%)", "Alasan entry", "Catatan review")
    if local_timezone:
        headers += (f"Tutup · lokal ({local_timezone})",)
    data = [headers]
    for row in orders:
        values = (row["pair"], row["ea_label"], row["status_label"], row["side"], row["ticket"],
                     row["position"], row["opened"], row["closed"], _number(row["lots"]),
                     _number(row["price"]), _number(row["sl"]), _number(row["tp"]),
                     _number(row["exit_price"]), _number(row["profit"]), row["currency"],
                     row["entry_risk"], row["risk_pct"], row["evidence"] or "Belum tercatat", "")
        data.append(values + (row["closed_local"],) if local_timezone else values)
    sheet = Element("worksheet", xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main")
    views = SubElement(sheet, "sheetViews")
    view = SubElement(views, "sheetView", workbookViewId="0")
    SubElement(view, "pane", ySplit="1", topLeftCell="A2", activePane="bottomLeft", state="frozen")
    widths = SubElement(sheet, "cols")
    column_widths = [12, 26, 25, 10, 18, 18, 24, 24, 9, 13, 13, 13, 13, 18, 12, 14, 21, 75, 35]
    if local_timezone:
        column_widths.append(max(32, len(headers[-1]) + 2))
    for i, width in enumerate(column_widths, 1):
        SubElement(widths, "col", min=str(i), max=str(i), width=str(width), customWidth="1")
    content = SubElement(sheet, "sheetData")
    for index, values in enumerate(data, 1):
        line = SubElement(content, "row", r=str(index))
        for i, value in enumerate(values):
            if value is None:
                continue
            cell = SubElement(line, "c", r=f"{chr(65 + i)}{index}")
            if index == 1:
                cell.set("s", "1")
            if isinstance(value, (int, float)):
                SubElement(cell, "v").text = str(value)
            else:
                cell.set("t", "inlineStr")
                SubElement(SubElement(cell, "is"), "t").text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(value))
    SubElement(sheet, "autoFilter", ref=f"A1:{chr(64 + len(headers))}{len(data)}")
    sheets = {
        "[Content_Types].xml": """<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>""",
        "_rels/.rels": """<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>""",
        "xl/workbook.xml": """<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><bookViews><workbookView/></bookViews><sheets>
<sheet name="Jurnal MT5" sheetId="1" r:id="rId1"/></sheets></workbook>""",
        "xl/_rels/workbook.xml.rels": """<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>""",
        "xl/styles.xml": """<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><color rgb="FFFFFFFF"/><sz val="11"/><name val="Calibri"/></font></fonts>
<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FF604327"/><bgColor indexed="64"/></patternFill></fill></fills>
<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/></cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>""",
        "xl/worksheets/sheet1.xml": tostring(sheet, encoding="utf-8", xml_declaration=True),
    }
    target = BytesIO()
    with ZipFile(target, "w", ZIP_DEFLATED) as archive:
        for name, payload in sheets.items():
            archive.writestr(name, payload)
    return target.getvalue()
