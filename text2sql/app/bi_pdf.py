"""PDF of a report of the AI Powered BI Assistant (step 4), built on the server from the same payload the
screen shows (re-run for the viewer). Uses the designer reports' chart drawing (`reporting.chart_panels` / `draw_panel`, which
mirror the browser's chart rules) and fonts. Every page: report title and period in the header; generation time, data
freshness and page numbers in the footer. KPI rows and section headings are never split from what follows; table headings
repeat on every page; the notes and caveats (answers left out, changed columns, warnings) close the report."""
import datetime as dt
import io
import os

from . import bi_map, graph_draw, graphtext, reporting

SYMBOL = {"INR": "₹", "EUR": "€", "USD": "$", "GBP": "£", "JPY": "¥", "CNY": "¥", "AUD": "A$", "CAD": "C$", "SGD": "S$", "HKD": "HK$",
          "NZD": "NZ$", "CHF": "CHF ", "AED": "AED ", "SAR": "SAR ", "ZAR": "R", "BRL": "R$", "MXN": "MX$", "SEK": "SEK ", "NOK": "NOK ",
          "DKK": "DKK ", "MYR": "RM", "IDR": "Rp", "THB": "฿"}
KIND = {"fact": "Fact", "interpretation": "Interpretation", "recommendation": "Recommendation"}
SOURCE = {"computed": "from the data", "ai": "AI", "user": "edited"}


def indian(n: float, decimals: int = 2) -> str:
    """12345678.9 -> '1,23,45,678.90' (Indian grouping: thousands, then pairs of digits)."""
    text = f"{abs(n):.{decimals}f}"
    whole, _, frac = text.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        pairs = []
        while len(head) > 2:
            pairs.insert(0, head[-2:])
            head = head[:-2]
        whole = ",".join(([head] if head else []) + pairs + [tail])
    return ("-" if n < 0 and float(text) != 0 else "") + whole + ("." + frac if frac else "")


def inr(v: float, d: int | None = None, compact: bool = True) -> str:
    """Rupees the Indian way, as the browser's inr(): ₹12,34,567.89 in full; ₹3.21 Cr / ₹45.6 L when compact."""
    a = abs(v)
    if compact and a >= 1e7:
        return "₹" + indian(v / 1e7, 2 if d is None else d).rstrip("0").rstrip(".") + " Cr"
    if compact and a >= 1e5:
        return "₹" + indian(v / 1e5, 1 if d is None else d).rstrip("0").rstrip(".") + " L"
    return "₹" + indian(v, 2 if d is None else d)


def fmt_value(v, meta: dict | None = None, fmt: dict | None = None, currency: str | None = None, full: bool = False) -> str:
    """The same rules as the browser's formatValue: currency, percent, compact or plain."""
    meta, fmt = meta or {}, fmt or {}
    if v is None:
        return "–"
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return str(v).replace(" 00:00:00", "")
    style = fmt.get("number_style") or ("currency" if meta.get("semantic_type") == "currency" else
                                        "percent" if meta.get("semantic_type") == "percentage" else "compact")
    d = fmt.get("decimals")
    if style == "percent":
        text = f"{v:,.{1 if d is None else d}f}"
        if d is None and "." in text:            # automatic: at most one decimal, no trailing zero (22.0 -> 22%)
            text = text.rstrip("0").rstrip(".")
        return text + "%"
    if style == "currency" and currency == "INR":
        return inr(v, d, compact=not full)
    prefix = SYMBOL.get(currency or "", (currency + " ") if currency else "") if style == "currency" and currency else ""
    a = abs(v)
    if not full and style in ("compact", "currency") and a >= 1e4:
        for size, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
            if a >= size:
                return f"{prefix}{v / size:,.{1 if d is None else d}f}{suffix}"
    if style == "currency" or (isinstance(v, float) and not float(v).is_integer()):
        return f"{prefix}{v:,.{2 if d is None else d}f}"
    return f"{prefix}{v:,.{0 if d is None else d}f}"


def _meta(res: dict, name: str) -> dict:
    return next((m for m in (res.get("contract") or {}).get("columns", []) if m["name"] == name), {})


def kpi_text(c: dict, res: dict, value: dict) -> dict:
    """A KPI card's texts (PDF and PowerPoint): label, value, change against the previous period, caution, blanks."""
    v = value or {}
    hide = set((c.get("format") or {}).get("hide") or [])
    if hide:                                              # details the report's editor chose to leave off this card
        v = {**v, "previous": {} if "change" in hide else v.get("previous"), "caution": None if "notes" in hide else v.get("caution"),
             "blanks": 0 if "notes" in hide else v.get("blanks")}
    m = _meta(res, c["data"]["value_column"])
    cur = m.get("currency") or (res.get("contract") or {}).get("reporting_context", {}).get("currency")
    prev = v.get("previous") or {}
    return {"label": c.get("title") or m.get("label") or c["data"]["value_column"],
            "value": fmt_value(v.get("value"), m, c.get("format"), cur),
            "change": (f"{'▲' if prev['change_pct'] >= 0 else '▼'} {abs(prev['change_pct'])}% vs {str(prev['period'])[:10]}"
                       if prev.get("change_pct") is not None else ""),
            "up": (prev.get("change_pct") or 0) >= 0,
            "caution": ("⚠ " + v["caution"]) if v.get("caution") else "",
            "blanks": f"{v['blanks']} blank value(s) left out" if v.get("blanks") else ""}


def blank_text(meta: dict) -> str:
    """A missing value: 'n/a' for a ratio or percentage (nothing to work it out from), else '(blank)' - never 0.
    Keep identical to bireport.js::blankText."""
    ratio = meta.get("semantic_type") == "percentage" or (meta.get("measure") or {}).get("aggregation") in ("ratio", "non_additive")
    return "n/a" if ratio else "(blank)"


MAX_PDF_COLUMNS = 12      # beyond this a portrait page cannot be read; the Excel export always has every column


def table_cells(c: dict, res: dict, value: dict) -> dict:
    """A table part as text (PDF and PowerPoint): headings, right-aligned flags, formatted rows, a totals row and notes."""
    d = c["data"]
    names = [col["name"] for col in res["columns"]]
    idx = [names.index(n) for n in d["columns"]]
    rows = [[r[i] for i in idx] for r in res["rows"]]
    if d.get("sort_column"):
        si = d["columns"].index(d["sort_column"])
        rows.sort(key=lambda r: (r[si] is None, r[si] if r[si] is not None else 0), reverse=d.get("sort") != "asc")
    shown = rows[:d.get("max_rows") or 25]
    cols = d["columns"][:MAX_PDF_COLUMNS]
    metas = [_meta(res, n) for n in cols]
    cur = (res.get("contract") or {}).get("reporting_context", {}).get("currency")
    numeric = [m.get("semantic_type") in ("currency", "quantity", "percentage", "number") for m in metas]
    style = lambda m: "currency" if m.get("semantic_type") == "currency" else "percent" if m.get("semantic_type") == "percentage" else "plain"   # noqa: E731
    out_rows = [[blank_text(metas[i]) if v is None else fmt_value(v, metas[i], {**c.get("format", {}), "number_style": c.get("format", {}).get("number_style") or style(metas[i])},
                                                       metas[i].get("currency") or cur, full=True) if numeric[i] else str(graphtext.text(v)).replace(" 00:00:00", "")[:60]
                 for i, v in enumerate(r[:len(cols)])] for r in shown]
    totals = (value or {}).get("totals")
    total = ["Total" if i == 0 else fmt_value(totals[n], metas[i], {"number_style": "currency" if metas[i].get("semantic_type") == "currency" else "plain"},
                                              metas[i].get("currency") or cur, full=True) if n in totals else "" for i, n in enumerate(cols)] if totals else None
    notes = ([f"First {len(shown)} of {len(rows)} rows shown."] if len(shown) < len(rows) else []) + \
            ([f"First {len(cols)} of {len(d['columns'])} columns shown."] if len(d["columns"]) > len(cols) else [])
    return {"headings": [(m.get("label") or n)[:30] for m, n in zip(metas, cols)], "numeric": numeric, "rows": out_rows, "total": total, "notes": notes}


def source_text(res: dict) -> str:
    k = res.get("contract")
    if not k:
        return ""
    rc = k["reporting_context"]
    return (f"Source: “{k['question']}” · {k['data_source']['source_name']}" + (f" · {rc['start']} – {rc['end']}" if rc.get("start") else "")
            + (" · first rows only (row limit)" if k["truncated"] else ""))


def map_note(mv: dict) -> str:
    """The lowest and highest figure on a map, and any rows that could not be placed on it."""
    parts = []
    if mv.get("countries"):
        lo = min(mv["countries"], key=mv["countries"].get)
        hi = max(mv["countries"], key=mv["countries"].get)
        parts.append(f"Darker = higher. Highest: {hi}; lowest: {lo}." if lo != hi else f"Only {hi} has a figure.")
    else:
        parts.append("No row could be placed on the map.")
    if mv.get("unmatched"):
        parts.append("Not on the map: " + ", ".join(mv["unmatched"][:8]) + ("…" if len(mv["unmatched"]) > 8 else "") + ".")
    return " ".join(parts)


def chart_cfg(c: dict, res: dict) -> tuple[dict, list]:
    """Component -> (chart settings, rows), exactly as bireport.js maps it."""
    d, rows = c["data"], res["rows"]
    if c["type"] in ("line_chart", "area_chart"):        # an area chart prints as its line
        return {"type": "line", "x": d["x_column"], "y": [s["column"] for s in d["series"]], "series": d.get("split_column")}, rows
    if c["type"] == "bar_chart":
        names = [col["name"] for col in res["columns"]]
        xi, yi = names.index(d["x_column"]), names.index(d["series"][0]["column"])
        if len({str(r[xi]) for r in rows}) == len(rows):
            if d.get("sort") in ("asc", "desc"):
                rows = sorted(rows, key=lambda r: (r[yi] is None, r[yi] if r[yi] is not None else 0), reverse=d["sort"] == "desc")
            if d.get("limit"):
                rows = rows[:d["limit"]]
        return {"type": "hbar" if d.get("orientation") == "horizontal" else "bar", "x": d["x_column"], "y": [s["column"] for s in d["series"]]}, rows
    if c["type"] == "stacked_bar_chart":
        return {"type": "stacked", "x": d["x_column"], "y": [d["value_column"]], "series": d["split_column"]}, rows
    cat = next((m for m in res.get("contract", {}).get("columns", []) if m["name"] == d["category_column"]), {})
    return {"type": "doughnut", "x": d["category_column"], "y": [d["value_column"]], "keepOrder": bool(cat.get("ranges"))}, rows


def build(payload: dict, viewer: str, logo: str | None = None, appendix: bool = False) -> bytes:
    """The report as PDF bytes. Rupee reports use lakh and crore on chart axes too."""
    from .summarize import INDIAN_UNITS
    curs = {r["contract"]["reporting_context"].get("currency") for r in payload["results"].values()}
    token = INDIAN_UNITS.set(curs == {"INR"})
    try:
        return _build(payload, viewer, logo, appendix)
    finally:
        INDIAN_UNITS.reset(token)


def _build(payload: dict, viewer: str, logo: str | None = None, include_appendix: bool = False) -> bytes:
    import matplotlib
    from fpdf import FPDF
    from fpdf.enums import XPos, YPos
    from fpdf.fonts import FontFace

    spec, results, values = payload["spec"], payload["results"], payload["values"]
    fonts = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
    generated = dt.datetime.now().strftime("%d %b %Y %H:%M")
    refreshed = payload.get("refreshed_at", "")[:16].replace("T", " ") + " UTC" if payload.get("refreshed_at") else generated
    rp = spec.get("reporting_period") or {}
    starts = [r["contract"]["reporting_context"].get("start") for r in results.values() if r["contract"]["reporting_context"].get("start")]
    ends = [r["contract"]["reporting_context"].get("end") for r in results.values() if r["contract"]["reporting_context"].get("end")]
    period = f"{rp['start']} – {rp['end']}" if rp.get("start") else (f"{min(starts)} – {max(ends)}" if starts and ends else "")
    title = spec.get("title") or "Report"
    from .bi import ILLUSTRATIVE, illustrative
    sample = illustrative(results)

    class PDF(FPDF):
        def header(self):
            if self.page_no() == 1:
                if logo:
                    try:
                        self.image(logo, x=self.w - self.r_margin - 30, y=6, h=9, keep_aspect_ratio=True, w=30)
                    except Exception:
                        pass
                return
            self.set_font("dv", "", 7.5)
            self.set_text_color(120)
            right = " · ".join(b for b in ("Illustrative data" if sample else "", "Period " + period if period else "") if b)
            room_for_title = self.w - self.l_margin - self.r_margin - self.get_string_width(right) - 6
            t = title
            while t and self.get_string_width(t) > room_for_title:
                t = t[:-2]
            self.cell(room_for_title, 5, t if t == title else t.rstrip() + "…", new_x=XPos.LMARGIN, new_y=YPos.TOP)
            if right:
                self.cell(0, 5, right, align="R", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            else:
                self.ln(5)
            self.set_draw_color(220)
            self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
            self.ln(3)

        def footer(self):
            self.set_y(-12)
            self.set_font("dv", "", 7.5)
            self.set_text_color(120)
            w = self.w - self.l_margin - self.r_margin
            self.cell(w - 26, 6, f"Generated {generated} for {viewer[:40]} · data refreshed {refreshed}")
            self.cell(26, 6, f"Page {self.page_no()} of {{nb}}", align="R")

    pdf = PDF(format="A4")
    pdf.add_font("dv", "", os.path.join(fonts, "DejaVuSans.ttf"))
    pdf.add_font("dv", "B", os.path.join(fonts, "DejaVuSans-Bold.ttf"))
    pdf.set_auto_page_break(True, margin=16)
    pdf.set_margins(15, 14, 15)
    pdf.add_page()
    W = pdf.w - pdf.l_margin - pdf.r_margin
    gap = 5

    def para(x, w, text, size=10, style="", color=30, after=2.0):
        pdf.set_font("dv", style, size)
        pdf.set_text_color(color)
        pdf.set_x(x)
        pdf.multi_cell(w, size * 0.5, text, new_x=XPos.LEFT, new_y=YPos.NEXT, align="L")
        pdf.ln(after)

    def text_h(text, size, w):
        pdf.set_font("dv", "", size)
        return len(pdf.multi_cell(w, size * 0.5, text, dry_run=True, output="LINES")) * size * 0.5 + 2

    def room(h):
        if pdf.get_y() + h > pdf.h - 18:
            pdf.add_page()

    # ---- title block
    para(pdf.l_margin, W, title, 19, "B", 15, 1.5)
    if spec.get("description"):
        para(pdf.l_margin, W, spec["description"], 10, "", 90, 1.5)
    bits = [f"For {spec['audience']}" if spec.get("audience") else "", f"Period {period}" if period else "",
            f"Currency {spec['currency']}" if spec.get("currency") else "",
            f"Live data, refreshed {refreshed} with the access of {viewer}"]
    para(pdf.l_margin, W, " · ".join(b for b in bits if b), 8.5, "", 120, 5 if not sample else 2)
    from .bi import filters_text
    click = payload.get("click") or {}
    picked = {**(payload.get("selection") or {}), **({"click": {"values": click.get("values") or []}} if click.get("applied") else {})}
    chosen = filters_text(spec, picked) if spec.get("layout") == "dashboard" else ""
    if spec.get("layout") == "dashboard":                 # a dashboard says which filters it was printed with
        para(pdf.l_margin, W, "Filters: " + (chosen or "none - everything you may see"), 9, "B", 40, 3)
    if sample:
        pdf.set_fill_color(253, 243, 220)
        pdf.set_text_color(130, 80, 0)
        pdf.set_font("dv", "B", 8.5)
        pdf.multi_cell(W, 5.5, "  " + ILLUSTRATIVE, fill=True, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.ln(4)

    contract = lambda c: results.get((c.get("data") or {}).get("result_id"), {}).get("contract")      # noqa: E731

    def meta_of(c, name):
        k = contract(c)
        return next((m for m in k["columns"] if m["name"] == name), {}) if k else {}

    def source_line(x, w, c):
        text = source_text(results.get((c.get("data") or {}).get("result_id"), {}))
        if text:
            para(x, w, text, 7, "", 140, 1.5)

    def kpi_height(c, w):
        """The card's height for its content (a caution can take several lines), so nothing spills out of the box."""
        v = values.get(c["component_id"]) or {}
        hide = set((c.get("format") or {}).get("hide") or [])
        if hide:
            v = {**v, "previous": {} if "change" in hide else v.get("previous"), "caution": None if "notes" in hide else v.get("caution"),
                 "blanks": 0 if "notes" in hide else v.get("blanks")}
        h = 6 + text_h(c.get("title") or "x", 8.5, w - 6) + 9
        if (v.get("previous") or {}).get("change_pct") is not None:
            h += text_h("▲ 100% vs 2025-01-01", 7.5, w - 6)
        if v.get("caution"):
            h += text_h("⚠ " + v["caution"], 6.8, w - 6)
        if v.get("blanks"):
            h += text_h("0 blank value(s) left out", 6.8, w - 6)
        return max(26, h + 2)

    def kpi_box(c, x, w, h):
        k = kpi_text(c, results[c["data"]["result_id"]], values.get(c["component_id"]))
        pdf.set_draw_color(220)
        pdf.set_fill_color(250, 250, 248)
        pdf.rect(x, pdf.get_y(), w, h, style="DF")
        top = pdf.get_y()
        pdf.set_y(top + 3)
        para(x + 3, w - 6, k["label"], 8.5, "", 90, 0.5)
        para(x + 3, w - 6, k["value"], 15, "B", 20, 0.5)
        if k["change"]:
            para(x + 3, w - 6, k["change"], 7.5, "B", 30 if k["up"] else 160, 0.5)
        if k["caution"]:
            para(x + 3, w - 6, k["caution"], 6.8, "", 130, 0.5)
        if k["blanks"]:
            para(x + 3, w - 6, k["blanks"], 6.8, "", 130, 0.5)
        pdf.set_y(top + h)

    def chart(c, x, w, narrow):
        res = results[c["data"]["result_id"]]
        if c["type"] == "graph_chart":
            if c.get("title"):
                para(x, w, c["title"], 11, "B", 25, 1)
            gv = (values.get(c["component_id"]) or {}).get("graph")
            if gv:
                data = graph_draw.png(gv, c["data"].get("layout") or "force", width_in=w / 25.4)
                gw, gh = graph_draw.size(data)
                h = w * gh / gw
                pdf.image(io.BytesIO(data), x=x, y=pdf.get_y(), w=w, h=h)
                pdf.set_y(pdf.get_y() + h + 1)
                if gv.get("truncated"):
                    para(x, w, "The answer was larger than the picture, so only the first part is drawn.", 7, "", 110, 0.5)
            source_line(x, w, c)
            return
        if c["type"] == "map_chart":
            if c.get("title"):
                para(x, w, c["title"], 11, "B", 25, 1)
            mv = values.get(c["component_id"]) or {}
            h = w * 150 / 360
            pdf.image(io.BytesIO(bi_map.png(mv)), x=x, y=pdf.get_y(), w=w, h=h, keep_aspect_ratio=True)
            pdf.set_y(pdf.get_y() + h + 1)
            note = map_note(mv)
            if note:
                para(x, w, note, 7, "", 110, 0.5)
            source_line(x, w, c)
            return
        cfg, rows = chart_cfg(c, res)
        panels = reporting.chart_panels([dict(col) for col in res["columns"]], rows, cfg)
        if c.get("title"):
            para(x, w, c["title"], 11, "B", 25, 1)
        for p in panels:
            png = reporting.draw_panel(p, tall=len(panels) == 1, narrow=narrow)
            if not png:
                continue
            h = w * (0.58 if narrow else 0.45 if len(panels) == 1 else 0.34)
            if len(panels) > 1:
                para(x, w, p.get("y_title", ""), 9, "B", 60, 0.5)
            pdf.image(io.BytesIO(png), x=x, y=pdf.get_y(), w=w, h=h, keep_aspect_ratio=True)
            pdf.set_y(pdf.get_y() + h + 2)
        source_line(x, w, c)

    def table(c):
        t_ = table_cells(c, results[c["data"]["result_id"]], values.get(c["component_id"]))
        shown, numeric, cols = t_["rows"], t_["numeric"], t_["headings"]
        room(min(14 + (len(shown) + 2) * 5.2, 110) if len(shown) <= 18 else 30)     # a short table is never split
        if c.get("title"):
            para(pdf.l_margin, W, c["title"], 11, "B", 25, 1)
        pdf.set_font("dv", "", 7.5)
        pdf.set_text_color(40)
        pdf.set_draw_color(225)
        with pdf.table(headings_style=FontFace(emphasis="BOLD", color=255, fill_color=(42, 120, 214)), line_height=5, width=W,
                       cell_fill_color=(246, 246, 244), cell_fill_mode="ROWS", align="LEFT", borders_layout="HORIZONTAL_LINES",
                       text_align=["RIGHT" if numeric[i] else "LEFT" for i in range(len(cols))], repeat_headings=1) as t:
            t.row(cols)
            for r in shown:
                t.row(r)
            if t_["total"]:
                t.row(t_["total"])
        notes = t_["notes"]
        pdf.ln(1)
        if notes:
            para(pdf.l_margin, W, " ".join(notes), 7, "", 130, 1)
        source_line(pdf.l_margin, W, c)
        pdf.ln(2)

    def statements(c, x, w):
        if c.get("title"):
            para(x, w, c["title"], 11, "B", 25, 1)
        for it in c["items"]:
            label = f"[{KIND[it['kind']]} · {SOURCE.get(it.get('source'), 'edited')}] "
            para(x, w, "•  " + label + it["text"], 9, "", 40, 1)
        pdf.ln(2)

    def est(c, w):
        if c["type"] == "kpi":
            return kpi_height(c, w)
        if c["type"] == "graph_chart":
            return w * 0.62 + 18
        if c["type"].endswith("_chart"):
            return w * (0.58 if w < W - 1 else 0.45) + 18
        if c["type"] in ("text_insight", "executive_summary", "recommendations"):
            return sum(text_h("•  [Recommendation · from the data] " + it["text"], 9, w) for it in c["items"]) + 10
        if c["type"] == "section_heading":
            return 14
        return 12

    def pdf_span(c):                         # a 1/6 KPI card is too narrow on paper: four to a row there
        return 12 if c["type"] == "table" else max(c["layout"]["column_span"], 3)

    def draw_section(s):
        comps = [c for c in s["components"] if c["type"] != "filter_bar"]
        if not comps:
            return
        row, used = [], 0
        rows = []
        for c in comps:
            span = pdf_span(c)
            if row and used + span > 12:
                rows.append(row)
                row, used = [], 0
            row.append(c)
            used += span
            if used >= 12:
                rows.append(row)
                row, used = [], 0
        if row:
            rows.append(row)

        def widths_of(row):
            if len(row) == 1 and row[0]["layout"]["column_span"] >= 8:
                return [W]                         # wide parts use the whole width; half-width ones keep theirs
            return [(W + gap) * pdf_span(c) / 12 - gap for c in row]
        first = rows[0]
        first_h = 40 if first[0]["type"] == "table" else max(est(c, w) for c, w in zip(first, widths_of(first)))
        room(14 + min(first_h, 150))                    # a section heading stays with its first row of parts
        if s.get("title"):
            para(pdf.l_margin, W, s["title"], 14, "B", 20, 1.5)
        if s.get("description"):
            para(pdf.l_margin, W, s["description"], 9, "", 100, 2)
        for row in rows:
            if row[0]["type"] == "table":
                table(row[0])
                continue
            widths = widths_of(row)
            h = max(est(c, w) for c, w in zip(row, widths))
            room(h)                                    # a row of KPI cards (or charts) stays on one page
            top, x, bottom = pdf.get_y(), pdf.l_margin, pdf.get_y()
            pdf.set_auto_page_break(False)
            kpi_h = max((kpi_height(c, w) for c, w in zip(row, widths) if c["type"] == "kpi"), default=0)
            for c, w in zip(row, widths):
                pdf.set_y(top)
                if c["type"] == "kpi":
                    kpi_box(c, x, w, kpi_h)           # cards in one row share the tallest card's height
                elif c["type"].endswith("_chart"):
                    chart(c, x, w, w < W - 1)
                elif c["type"] in ("text_insight", "executive_summary", "recommendations"):
                    statements(c, x, w)
                elif c["type"] == "section_heading":
                    para(x, w, c.get("title") or "", 12, "B", 25, 1)
                    if c.get("text"):
                        para(x, w, c["text"], 9, "", 90, 1)
                bottom = max(bottom, pdf.get_y())
                x += w + gap
            pdf.set_auto_page_break(True, margin=16)
            pdf.set_y(min(bottom + 3, pdf.h - 18))
        pdf.ln(2)

    executive = spec.get("layout") == "executive"
    pages = {p["page_id"]: p["title"] for p in spec.get("pages") or []}
    page = None
    for s in spec.get("sections", []):
        if s.get("role") != "appendix":
            if pages and s.get("page") != page:          # a dashboard prints its pages one after another
                page = s.get("page")
                room(30)
                para(pdf.l_margin, W, pages.get(page, ""), 14, "B", 25, 2)
            draw_section(s)

    notes = payload.get("warnings") or []
    defs = definitions_used(payload)

    def definitions():
        if not defs:
            return
        room(18)
        para(pdf.l_margin, W, "Definitions used", 11, "B", 25, 1)
        for m in defs:
            room(12)
            para(pdf.l_margin, W, f"•  {m['name']} (definition v{m['version']}, approved{' ' + str(m['approved_at'])[:10] if m.get('approved_at') else ''}): {m['formula']}"
                 + (f" Date basis: {m['date_basis']}." if m.get("date_basis") else "") + (f" Excludes: {m['exclusions']}" if m.get("exclusions") else ""),
                 8.5, "", 70, 0.5)
            for a in m.get("assumptions", []):
                para(pdf.l_margin + 4, W - 4, f"Not yet decided: {a['text']}", 7.5, "", 130, 0.5)

    room(22 + 5 * min(len(notes), 4))
    para(pdf.l_margin, W, "Definitions and caveats" if executive else "Notes and caveats", 12, "B", 25, 1.5)
    if executive:                                  # definitions first, then source, as-of and known gaps
        definitions()
        names = sorted({r["contract"]["data_source"]["source_name"] for r in results.values()})
        room(14)
        para(pdf.l_margin, W, "Source and as-of", 11, "B", 25, 1)
        para(pdf.l_margin, W, f"Data model{'s' if len(names) > 1 else ''}: {', '.join(names)}. Period {period or 'as in each answer'}. Re-run on {refreshed} with the access of {viewer}.", 8.5, "", 70, 1)
        room(14)
        para(pdf.l_margin, W, "How to read this report", 11, "B", 25, 1)
    para(pdf.l_margin, W, f"Made with AskData - An AI Powered BI Assistant. Every figure was computed from the data, re-run on {refreshed} with the access of {viewer}; the AI "
         "wrote no numbers. Statements are marked as computed from the data, written by the AI, or edited by a person.", 8.5, "", 70, 1.5)
    if sample:
        para(pdf.l_margin, W, "•  " + ILLUSTRATIVE, 8.5, "", 70, 1)
    if executive and notes:
        para(pdf.l_margin, W, "Known gaps and changes:", 8.5, "B", 70, 0.5)
    for n in notes:
        para(pdf.l_margin, W, "•  " + n, 8.5, "", 70, 1)
    if not notes:
        para(pdf.l_margin, W, "No answers were left out and no columns changed.", 8.5, "", 70, 1)
    if not executive:
        definitions()
    appendix = [s for s in spec.get("sections", []) if s.get("role") == "appendix"]
    if appendix and include_appendix:
        pdf.add_page()
        para(pdf.l_margin, W, "Appendix", 16, "B", 20, 1)
        para(pdf.l_margin, W, "Supporting detail for the report above.", 9, "", 100, 3)
        for s in appendix:
            draw_section(s)
    return bytes(pdf.output())


def definitions_used(payload: dict) -> list[dict]:
    """The approved business measures behind the report's columns, once each."""
    out, seen = [], set()
    for r in payload.get("results", {}).values():
        for col in (r.get("contract") or {}).get("columns", []):
            m = col.get("measure")
            if m and m["key"] not in seen:
                seen.add(m["key"])
                out.append(m)
    return out
