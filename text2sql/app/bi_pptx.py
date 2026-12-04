"""A report of the AI Powered BI Assistant as a PowerPoint deck (16:9), on the same design and company
template as the report designer's decks (pptx_export.Deck). Built from the same payload as the screen and the PDF - the
viewer's own refreshed figures - with the PDF's formatting (bi_pdf.kpi_text / table_cells / chart_cfg), so the three agree.

    build(payload, viewer, company, logo=None, template=None) -> bytes

Slides: title; per section a slide with its KPI cards and statements, one slide per chart (with the statements that are
based on it beside it), tables split over as many slides as needed; then "Notes and caveats". Figures are never written
by the AI; statements keep their label (fact / interpretation / recommendation, from the data / AI / edited).
"""
import io

from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Inches

from . import bi_map, graph_draw, reporting
from .bi import ILLUSTRATIVE, illustrative
from .bi_pdf import KIND, SOURCE, chart_cfg, kpi_text, source_text, table_cells
from .pptx_export import LINE, MUTED, PALE, Deck, M

GOOD, BAD, WARN = RGBColor(0x1E, 0x7B, 0x3C), RGBColor(0xB4, 0x23, 0x18), RGBColor(0x8A, 0x55, 0x00)
NARRATIVE = ("executive_summary", "text_insight", "recommendations")
ROWS_PER_SLIDE = 14


def _statement(it: dict) -> str:
    return f"[{KIND.get(it.get('kind'), 'Note')} · {SOURCE.get(it.get('source'), 'edited')}] {it['text']}"


def _items(c: dict) -> list[dict]:
    if c["type"] == "text_insight":
        return c.get("items") or ([{"text": c["text"], "kind": c.get("kind"), "source": c.get("source"), "evidence": c.get("evidence", [])}] if c.get("text") else [])
    return c.get("items") or []


class BIDeck(Deck):
    def __init__(self, payload: dict, viewer: str, company: str, logo: str | None, template: str | None):
        spec, self.results, self.values = payload["spec"], payload["results"], payload["values"]
        self.payload, self.sample = payload, illustrative(payload["results"])
        ctx = [r["contract"]["reporting_context"] for r in self.results.values()]
        starts, ends = sorted(c["start"] for c in ctx if c.get("start")), sorted(c["end"] for c in ctx if c.get("end"))
        self.period = f"{starts[0]} – {ends[-1]}" if starts and ends else ""
        head = " · ".join(x for x in ("Illustrative data" if self.sample else "", f"Period {self.period}" if self.period else "") if x)
        rendered = {"title": spec.get("title") or "Report", "description": spec.get("description") or "", "viewer": viewer,
                    "refreshed_at": payload.get("refreshed_at", ""), "header_text": head,
                    "footer_text": "AI Powered BI Assistant" + (" · illustrative data" if self.sample else "")}
        if logo:
            rendered["logo"] = str(logo)
        self.outline = []
        super().__init__(rendered, company, template)
        self.spec = spec

    # ---- parts ------------------------------------------------------------------------------------
    def kpi_cards(self, s, kpis, y, h):
        gap = Inches(0.25)
        per = 4                                            # cards keep a quarter of the width, even alone
        w = (self.W - 2 * M - gap * (per - 1)) / per
        for i, c in enumerate(kpis[:8]):
            row, col = divmod(i, per)
            x, top = int(M + col * (w + gap)), int(y + row * (h + gap))
            k = kpi_text(c, self.results.get(c["data"]["result_id"], {}), self.values.get(c["component_id"]))
            self.rect(s, x, top, int(w), int(h), PALE)
            self.rect(s, x, top, Inches(0.06), int(h), self.accent)
            self.text(s, x + Inches(0.2), top + Inches(0.1), int(w - Inches(0.3)), Inches(0.35), k["label"], 12, color=MUTED)
            self.text(s, x + Inches(0.2), top + Inches(0.42), int(w - Inches(0.3)), Inches(0.6), k["value"], 26, True)
            line = top + Inches(1.05)
            if k["change"]:
                self.text(s, x + Inches(0.2), line, int(w - Inches(0.3)), Inches(0.3), k["change"], 11, True, GOOD if k["up"] else BAD)
                line += Inches(0.3)
            extra = " ".join(x for x in (k["caution"], k["blanks"]) if x)
            if extra:
                self.text(s, x + Inches(0.2), line, int(w - Inches(0.3)), int(top + h - line - Inches(0.05)), extra, 9, color=WARN)
        return int(y + ((len(kpis[:8]) - 1) // per + 1) * (h + gap))

    def chart_pngs(self, c) -> list[tuple[str, bytes]]:
        res = self.results.get(c["data"]["result_id"])
        if not res:
            return []
        if c["type"] == "graph_chart":
            gv = (self.values.get(c["component_id"]) or {}).get("graph")
            return [("", graph_draw.png(gv, c["data"].get("layout") or "force", width_in=10, height_in=5.4))] if gv else []
        if c["type"] == "map_chart":
            return [("", bi_map.png(self.values.get(c["component_id"]) or {}, width_in=10))]
        cfg, rows = chart_cfg(c, res)
        panels = reporting.chart_panels([dict(col) for col in res["columns"]], rows, cfg)
        out = []
        for p in panels:
            png = reporting.draw_panel(p, tall=len(panels) == 1)
            if png:
                out.append((p.get("y_title", "") if len(panels) > 1 else "", png))
        return out

    def chart_slide(self, c, title_prefix, statements):
        pngs = self.chart_pngs(c)
        if not pngs:
            return
        res = self.results[c["data"]["result_id"]]
        s = self.content_slide(c.get("title") or title_prefix, source_text(res))
        donut = c["type"] == "donut_chart"
        if statements:                                         # chart left, what is said about it on the right
            cw = (self.W - 2 * M) * 0.62
            self._charts(s, pngs, M, self.TOP, cw, self.BOTTOM - self.TOP)
            self.rect(s, M + cw + Inches(0.25), self.TOP, Emu(19050), self.BOTTOM - self.TOP - Inches(0.1), LINE)
            self.bullets(s, int(M + cw + Inches(0.45)), self.TOP, int(self.W - 2 * M - cw - Inches(0.45)), int(self.BOTTOM - self.TOP), statements, 14)
        else:
            w = (self.W - 2 * M) * (0.6 if donut else 1)
            self._charts(s, pngs, int(M + (self.W - 2 * M - w) / 2), self.TOP, w, self.BOTTOM - self.TOP)

    def table_slides_bi(self, c, title):
        res = self.results.get(c["data"]["result_id"])
        if not res:
            return
        t = table_cells(c, res, self.values.get(c["component_id"]))
        rows = t["rows"] + ([t["total"]] if t["total"] else [])
        if not rows:
            return
        cols = [{"name": h, "type": "number" if n else "text"} for h, n in zip(t["headings"], t["numeric"])]
        pages = [rows[i:i + ROWS_PER_SLIDE] for i in range(0, len(rows), ROWS_PER_SLIDE)]
        for k, page in enumerate(pages):
            name = (c.get("title") if c.get("title") and c.get("title") != "Detail" else title) or "Table"
            s = self.content_slide(name + ("" if k == 0 else f" (continued {k + 1}/{len(pages)})"), source_text(res) if k == 0 else "")
            note = " ".join(t["notes"]) if k == len(pages) - 1 else ""
            self.table(s, cols, page, M, self.TOP, self.W - 2 * M, min(self.BOTTOM - self.TOP - Inches(0.4), Inches(0.36) * (len(page) + 1)), note)

    # ---- the deck ---------------------------------------------------------------------------------
    def title_slide(self):
        self.outline.append({"n": 1, "title": self.spec.get("title") or "Report", "subtitle": "Title slide"})
        super().title_slide()
        if self.sample:                                        # say it on the first slide, not only in the footers
            s = self.prs.slides[len(self.prs.slides) - 1]
            self.text(s, Inches(1.1), Inches(5.3), Inches(11), Inches(0.4), "🧪 " + ILLUSTRATIVE, 13, True, WARN)

    # ---- the executive deck: a handful of slides for the main part, the detail only on request -----------------------
    EXEC_ROWS = 8

    def _table_on(self, s, c, x, y, w, h, rows_max, narrow=False):
        res = self.results.get(c["data"]["result_id"])
        if not res:
            return
        if narrow:                    # half a slide: the name, the figure the question is about and one more figure
            from .bi_layout import _main_measure
            meta = {m["name"]: m for m in res["contract"]["columns"]}
            cols = c["data"].get("columns") or list(meta)
            name = next((n for n in cols if meta.get(n, {}).get("semantic_type") in ("category", "identifier")), None)
            main = (_main_measure(res["contract"]) or {}).get("name")
            other = next((n for n in cols if n not in (name, main) and meta.get(n, {}).get("semantic_type") in ("currency", "quantity", "number", "percentage")), None)
            keep = [n for n in cols if n in (name, main, other)]
            c = {**c, "data": {**c["data"], "columns": keep}}
        t = table_cells(c, res, self.values.get(c["component_id"]))
        rows = t["rows"][:rows_max]
        if not rows:
            return
        cols = [{"name": hd, "type": "number" if n else "text"} for hd, n in zip(t["headings"], t["numeric"])]
        more = len(t["rows"]) > len(rows) or (res["contract"].get("limit") and len(res["rows"]) > len(rows))
        note = f"First {len(rows)} of {len(res['rows'])} rows; the full list is in the appendix." if more else " ".join(t["notes"])
        self.table(s, cols, rows, x, y, w, min(h, Inches(0.38) * (len(rows) + 1)), note)

    def _visual_slide(self, title, first, second=None):
        res = self.results.get(first["data"]["result_id"])
        src = source_text(res) if res else ""
        name = (first.get("title") or "") if first["type"] == "table" else ""
        sub = " · ".join(x for x in ("" if name and name in src else name, src) if x)
        s = self.content_slide(title, sub if not second else "")
        y, h, full = self.TOP, self.BOTTOM - self.TOP, self.W - 2 * M
        if second is None:
            if first["type"] == "table":
                self._table_on(s, first, M, y, full, h, self.EXEC_ROWS)
            else:
                self._charts(s, self.chart_pngs(first), M, y, full, h)
            return
        half = (full - Inches(0.4)) / 2
        for c, x in ((first, M), (second, M + half + Inches(0.4))):
            self.text(s, int(x), int(y), int(half), Inches(0.35), c.get("title") or "", 13, True)
            if c["type"] == "table":
                self._table_on(s, c, int(x), int(y + Inches(0.45)), int(half), int(h - Inches(0.5)), self.EXEC_ROWS, narrow=True)
            else:
                self._charts(s, self.chart_pngs(c), int(x), int(y + Inches(0.45)), half, h - Inches(0.5))

    def content_slide(self, title: str, subtitle: str = ""):
        self.outline.append({"n": len(self.outline) + 1, "title": title, "subtitle": subtitle})
        return super().content_slide(title, subtitle)

    def section_slide(self, title: str):
        self.outline.append({"n": len(self.outline) + 1, "title": title, "subtitle": ""})
        return super().section_slide(title)

    def executive_build(self, appendix: bool) -> bytes:
        self.title_slide()
        secs = [x for x in self.spec.get("sections", []) if x.get("role") != "appendix"]
        kpis = [c for x in secs for c in x["components"] if c["type"] == "kpi"]
        summary = next((x for x in secs if x["section_id"] == "computed_summary"), None)
        if summary or kpis:                                     # one slide: the key figures and what needs attention
            s = self.content_slide("Executive summary", f"Period {self.period}" if self.period else "")
            y = self.kpi_cards(s, kpis[:4], self.TOP, Inches(1.6)) if kpis else self.TOP
            items = [_statement(it) for c in (summary or {}).get("components", []) for it in _items(c)]
            if items:
                self.bullets(s, M, int(y), self.W - 2 * M, int(self.BOTTOM - y), items[:7], 14)
        for x in secs:
            if x["section_id"] == "computed_summary":
                continue
            visuals = [c for c in x["components"] if c["type"].endswith("_chart") or c["type"] == "table"]
            words = [_statement(it) for c in x["components"] if c["type"] in NARRATIVE for it in _items(c)]
            title = x.get("title") or "Section"
            i = 0
            while i < len(visuals):                             # two charts, or a chart and a short table, share a slide
                a, b = visuals[i], visuals[i + 1] if i + 1 < len(visuals) else None
                pair = b is not None and not (a["type"] == "table" and b["type"] == "table")
                self._visual_slide(title, a, b if pair else None)
                i += 2 if pair else 1
            if words:
                s = self.content_slide(title, x.get("description") or "")
                self.bullets(s, M, self.TOP, self.W - 2 * M, self.BOTTOM - self.TOP, words[:8], 15)
        self.definitions_slide()
        if appendix:
            self.section_slide("Appendix")
            for x in self.spec.get("sections", []):
                if x.get("role") == "appendix":
                    for c in x["components"]:
                        if c["type"] == "table":
                            self.table_slides_bi(c, x.get("title") or "Appendix")
                        elif c["type"].endswith("_chart"):
                            self.chart_slide(c, x.get("title") or "Appendix", [])
        buf = io.BytesIO()
        self.prs.save(buf)
        return buf.getvalue()

    def definitions_slide(self):
        from .bi_pdf import definitions_used
        s = self.content_slide("Definitions and caveats", f"Period {self.period}" if self.period else "")
        refreshed = (self.payload.get("refreshed_at") or "")[:16].replace("T", " ")
        items = [f"{m['name']} (v{m['version']}): {m['formula'][:180]}" for m in definitions_used(self.payload)][:6]
        items.append(f"Every figure was computed by AskData from the data, re-run on {refreshed} UTC with the access of {self.r['viewer']}; "
                     "the AI wrote no numbers. AI statements are interpretations.")
        if self.sample:
            items.append(ILLUSTRATIVE)
        items += (self.payload.get("warnings") or [])[:3]
        self.bullets(s, M, self.TOP, self.W - 2 * M, self.BOTTOM - self.TOP, items[:11], 12)

    def build(self, appendix: bool = False) -> bytes:
        if self.spec.get("layout") == "executive":
            return self.executive_build(appendix)
        self.title_slide()
        for sec in self.spec.get("sections", []):
            comps = [c for c in sec["components"] if c["type"] != "filter_bar"]
            if not comps:
                continue
            title = sec.get("title") or "Section"
            kpis = [c for c in comps if c["type"] == "kpi"]
            charts = [c for c in comps if c["type"].endswith("_chart")]
            tables = [c for c in comps if c["type"] == "table"]
            texts = [c for c in comps if c["type"] in NARRATIVE]
            heading = next((c.get("title") or c.get("text") for c in comps if c["type"] == "section_heading"), "")
            by_part: dict = {}
            loose = []
            chart_ids = {c["component_id"] for c in charts}
            for c in texts:
                for it in _items(c):
                    on = next((e for e in it.get("evidence", []) if e in chart_ids), None)
                    (by_part.setdefault(on, []) if on else loose).append(_statement(it))
            if heading:
                self.kicker = heading
            if kpis or loose:
                per = 4 if kpis else 7                             # at most 7 statements a slide; the rest continue
                chunks = [loose[:per]] + [loose[i:i + 7] for i in range(per, len(loose), 7)]
                for n, chunk in enumerate(chunks):
                    s = self.content_slide(title + ("" if n == 0 else f" (continued {n + 1}/{len(chunks)})"), (sec.get("description") or "") if n == 0 else "")
                    y = self.TOP
                    if kpis and n == 0:
                        warned = any((self.values.get(k["component_id"]) or {}).get("caution") for k in kpis)
                        y = self.kpi_cards(s, kpis, y, Inches(2.45 if warned else 1.75))      # room for a caution inside the card
                    if chunk:
                        self.bullets(s, M, int(y), self.W - 2 * M, int(self.BOTTOM - y), chunk, 18 if not (kpis and n == 0) else 15)
            for c in charts:
                self.chart_slide(c, title, by_part.get(c["component_id"], []))
            for c in tables:
                self.table_slides_bi(c, title)
        self.notes_slide()
        buf = io.BytesIO()
        self.prs.save(buf)
        return buf.getvalue()

    def notes_slide(self):
        s = self.content_slide("Notes and caveats")
        refreshed = (self.payload.get("refreshed_at") or "")[:16].replace("T", " ")
        notes = [f"Made with AskData - An AI Powered BI Assistant. Every figure was computed from the data, re-run on "
                 f"{refreshed} UTC with the access of {self.r['viewer']}; the AI wrote no numbers. Statements are marked as computed from "
                 "the data, written by the AI, or edited by a person."]
        if self.sample:
            notes.append(ILLUSTRATIVE)
        notes += self.payload.get("warnings") or ["No answers were left out and no columns changed."]
        self.bullets(s, M, self.TOP, self.W - 2 * M, self.BOTTOM - self.TOP, notes[:12], 14)
        self.text(s, M, self.BOTTOM - Inches(0.3), self.W - 2 * M, Inches(0.3), f"Period {self.period}" if self.period else "", 10,
                  color=MUTED, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.BOTTOM)


def build(payload: dict, viewer: str, company: str = "", logo: str | None = None, template: str | None = None, appendix: bool = False) -> bytes:
    from .summarize import INDIAN_UNITS
    curs = {r["contract"]["reporting_context"].get("currency") for r in payload["results"].values()}
    token = INDIAN_UNITS.set(curs == {"INR"})            # lakh and crore on chart axes, as in the PDF
    try:
        return BIDeck(payload, viewer, company, logo, template).build(appendix)
    finally:
        INDIAN_UNITS.reset(token)



def outline(payload: dict, viewer: str, company: str = "", logo: str | None = None, template: str | None = None, appendix: bool = False) -> list[dict]:
    """The slides of exactly this deck, for the preview before downloading: number, title and what is on them."""
    from .summarize import INDIAN_UNITS
    curs = {r["contract"]["reporting_context"].get("currency") for r in payload["results"].values()}
    token = INDIAN_UNITS.set(curs == {"INR"})
    try:
        deck = BIDeck(payload, viewer, company, logo, template)
        deck.build(appendix)
        return deck.outline
    finally:
        INDIAN_UNITS.reset(token)
