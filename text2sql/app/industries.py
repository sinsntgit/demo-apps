"""Report industries: how the executive report (bi_layout.py) is arranged for a kind of business.

An industry is a list of sections. Each section has a title and description, the words that place an answer in it (matched
against the question and the answer's column names), who it is in the main part for (audience groups; the others find it in
the appendix), and whether totals of a list are allowed in it (balances such as outstanding amounts or open claims: a list of
customers with their balance adds up to the whole balance; a "top 15" never does). One section takes whatever no other one
matches. The key-figure section's title and the words that put a key figure first are per industry too.

The built-in library is here, in code; a company's administrators can change a built-in industry (their copy is stored in
ReportIndustry and wins) or add their own, and go back to the built-in one at any time. Everything is names and words - no data."""
import re

AUDIENCE_GROUPS = {"CFO": "finance", "Finance controller": "finance", "Business owner": "leadership", "CEO": "leadership",
                   "Sales leader": "sales", "Operations leader": "operations", "Supply-chain manager": "operations"}
GROUPS = ("finance", "leadership", "sales", "operations")
ALL = list(GROUPS)
DEFAULT = "general"
KEY = re.compile(r"^[a-z][a-z0-9_]{1,39}$")


def _s(key, title, words, for_=ALL, description="", list_totals=False, fallback=False):
    return {"key": key, "title": title, "description": description, "words": words, "for": list(for_),
            "list_totals": list_totals, "fallback": fallback}


_RECEIVABLES = ["outstanding", "overdue", "ageing", "aging", "receivable", "collection", "collected", "bounced", "credit limit",
                "days overdue", "due"]
_PROFIT = ["profit", "margin", "cogs", "cost"]
_RECV_DESC = ""
_RANKINGS = "Rankings are short lists; the full lists are in the appendix."

BUILT_IN = {
    "general": {"name": "General business", "kpi_title": "Key figures", "kpi_words": ["sales", "revenue", "profit", "outstanding"], "sections": [
        _s("sales", "Sales and revenue trend", ["sales", "revenue", "orders", "turnover"], fallback=True),
        _s("profitability", "Profitability", _PROFIT, ["finance", "leadership", "sales"], _RANKINGS),
        _s("receivables", "Receivables and payables", _RECEIVABLES + ["payable"], ["finance", "operations"], list_totals=True),
    ]},
    "distribution": {"name": "FMCG / distribution", "kpi_title": "Sales KPI overview", "kpi_words": ["net sales", "sales", "outstanding", "overdue"], "sections": [
        _s("trend_mix", "Sales trend and mix", ["sales", "category", "channel", "region"], fallback=True),
        _s("profitability", "Customer and product profitability", _PROFIT, ["finance", "leadership", "sales"], _RANKINGS),
        _s("receivables", "Receivables and collections", _RECEIVABLES, ["finance", "operations"], list_totals=True),
    ]},
    "manufacturing": {"name": "Manufacturing", "kpi_title": "Plant and business KPIs", "kpi_words": ["output", "production", "oee", "yield", "scrap", "sales"], "sections": [
        _s("production", "Production and output", ["production", "produced", "output", "throughput", "yield", "oee", "capacity", "shift",
                                                     "machine", "downtime", "line", "batch", "work order"], ["operations", "leadership", "finance"]),
        _s("quality", "Quality and scrap", ["defect", "scrap", "reject", "rework", "quality", "first pass", "complaint"], ["operations", "leadership"]),
        _s("inventory", "Inventory and materials", ["inventory", "stock", "raw material", "material", "wip", "work in progress", "reorder",
                                                     "warehouse", "finished goods"], ["operations", "finance"], list_totals=True),
        _s("costs", "Costs and margins", _PROFIT + ["variance", "overhead", "conversion cost", "standard cost"], ["finance", "leadership"]),
        _s("sales", "Sales and orders", ["sales", "order", "revenue", "customer", "dispatch", "backlog"], fallback=True),
        _s("receivables", "Receivables and payables", _RECEIVABLES + ["payable", "supplier due"], ["finance"], list_totals=True),
    ]},
    "insurance": {"name": "Insurance", "kpi_title": "Underwriting KPIs", "kpi_words": ["premium", "gwp", "claims", "loss ratio", "combined ratio"], "sections": [
        _s("premiums", "Premiums and growth", ["premium", "gwp", "written", "policy", "policies", "new business", "renewal", "sum insured"], fallback=True),
        _s("claims", "Claims", ["claim", "loss", "payout", "settled", "settlement", "incurred", "reserve", "ibnr", "fraud"],
           ["finance", "leadership", "operations"], list_totals=True),
        _s("ratios", "Loss, expense and combined ratios", ["loss ratio", "combined ratio", "expense ratio", "underwriting", "profit", "margin",
                                                          "solvency"], ["finance", "leadership"]),
        _s("distribution", "Channels and agents", ["agent", "broker", "channel", "branch", "bancassurance", "intermediary", "commission"],
           ["sales", "leadership"], _RANKINGS),
        _s("retention", "Persistency and collections", ["persistency", "lapse", "lapsed", "surrender", "outstanding", "overdue", "due",
                                                        "collection"], ["finance", "operations"], list_totals=True),
    ]},
    "logistics": {"name": "Logistics", "kpi_title": "Operations KPIs", "kpi_words": ["shipments", "on time", "otd", "revenue", "utilisation", "utilization"], "sections": [
        _s("volume", "Shipments and volume", ["shipment", "consignment", "parcel", "volume", "tonnage", "load", "trip", "order", "lane",
                                              "route", "revenue", "freight revenue"], fallback=True),
        _s("service", "On-time delivery and service", ["on time", "on_time", "otd", "otif", "delay", "late", "sla", "transit", "delivery time",
                                                       "eta", "pod", "damage", "complaint"], ["operations", "leadership", "sales"]),
        _s("fleet", "Fleet and capacity", ["vehicle", "fleet", "truck", "utilisation", "utilization", "capacity", "driver", "km", "mileage",
                                           "fuel", "idle", "maintenance"], ["operations", "finance"]),
        _s("costs", "Costs and profitability", _PROFIT + ["per km", "per shipment", "fuel", "toll"], ["finance", "leadership"]),
        _s("receivables", "Receivables and collections", _RECEIVABLES, ["finance"], list_totals=True),
    ]},
    "saas": {"name": "Software / SaaS", "kpi_title": "SaaS KPIs", "kpi_words": ["mrr", "arr", "churn", "nrr", "net revenue retention", "customers"], "sections": [
        _s("revenue", "Recurring revenue", ["mrr", "arr", "recurring", "subscription", "revenue", "plan", "expansion", "contraction", "bookings",
                                             "upgrade", "downgrade"], fallback=True),
        _s("retention", "Customers, churn and retention", ["churn", "retention", "cohort", "renewal", "cancel", "nrr", "grr", "logo",
                                                           "active customer", "customers"], ["finance", "leadership", "sales"]),
        _s("acquisition", "Acquisition and pipeline", ["lead", "trial", "signup", "sign up", "conversion", "pipeline", "cac", "deal",
                                                       "opportunit", "win rate", "marketing"], ["sales", "leadership"]),
        _s("usage", "Product usage", ["usage", "active user", "dau", "wau", "mau", "session", "feature", "login", "seat", "adoption"],
           ["operations", "leadership"]),
        _s("unit_economics", "Margins and unit economics", ["ltv", "payback", "gross margin", "margin", "cost", "burn", "runway", "hosting"],
           ["finance", "leadership"]),
        _s("collections", "Billing and collections", _RECEIVABLES + ["dunning", "failed payment", "invoice"], ["finance"], list_totals=True),
    ]},
    "healthcare": {"name": "Healthcare", "kpi_title": "Hospital KPIs", "kpi_words": ["admissions", "patients", "occupancy", "revenue", "alos"], "sections": [
        _s("volume", "Patient volume", ["admission", "patient", "visit", "footfall", "opd", "ipd", "encounter", "appointment", "discharge",
                                        "consultation", "registration"], fallback=True),
        _s("capacity", "Capacity and occupancy", ["bed", "occupancy", "alos", "length of stay", "theatre", "theater", "operating theatre", "utilisation",
                                                  "utilization", "wait", "turnaround"], ["operations", "leadership"]),
        _s("quality", "Quality and outcomes", ["readmission", "mortality", "infection", "complication", "outcome", "incident", "satisfaction",
                                               "nps", "adverse"], ["operations", "leadership"]),
        _s("receivables", "Receivables, claims and payers", _RECEIVABLES + ["denial", "denied", "tpa", "pending claim", "payer", "insurer"],
           ["finance", "operations"], list_totals=True),
        _s("revenue", "Revenue and billing", ["revenue", "billing", "billed", "charge", "tariff", "package", "arpob", "department"] + _PROFIT,
           ["finance", "leadership"]),
    ]},
    "retail": {"name": "Retail", "kpi_title": "Retail KPIs", "kpi_words": ["sales", "revenue", "footfall", "conversion", "basket", "margin"], "sections": [
        _s("sales", "Sales, footfall and baskets", ["sales", "revenue", "footfall", "transaction", "basket", "ticket", "aov", "bill",
                                                     "conversion", "store", "outlet"], fallback=True),
        _s("margins", "Margins and markdowns", ["markdown", "discount", "shrink", "shrinkage", "promotion"] + _PROFIT, ["finance", "leadership"]),
        _s("inventory", "Inventory and availability", ["stock", "inventory", "sell through", "sell-through", "days of cover", "out of stock",
                                                       "oos", "replenish", "ageing stock", "aged stock"], ["operations", "finance"], list_totals=True),
        _s("customers", "Customers and loyalty", ["loyalty", "member", "repeat", "returning", "customer", "clv", "churn"], ["sales", "leadership"],
           _RANKINGS),
    ]},
}
for _k, _v in BUILT_IN.items():
    _v["key"] = _k


def clean(body: dict) -> dict:
    """A checked industry definition from an administrator; raises ValueError with a message for the person."""
    name = str(body.get("name") or "").strip()[:80]
    if not name:
        raise ValueError("The industry needs a name.")
    sections, keys = [], set()
    for i, s in enumerate(body.get("sections") or [], 1):
        if not isinstance(s, dict):
            continue
        title = str(s.get("title") or "").strip()[:80]
        if not title:
            continue
        key = re.sub(r"[^a-z0-9_]+", "_", str(s.get("key") or title).lower()).strip("_")[:30] or f"section_{i}"
        if not key[0].isalpha():
            key = "s_" + key
        while key in keys or key in ("kpis", "attention", "appendix", "more", "detail"):
            key += "_x"
        keys.add(key)
        words = [w.strip().lower()[:40] for w in (s.get("words") or []) if isinstance(w, str) and w.strip()][:40]
        sections.append({"key": key, "title": title, "description": str(s.get("description") or "").strip()[:300], "words": words,
                         "for": [g for g in (s.get("for") or ALL) if g in GROUPS] or ALL,
                         "list_totals": bool(s.get("list_totals")), "fallback": bool(s.get("fallback"))})
    if not sections:
        raise ValueError("Add at least one section with a title.")
    if len(sections) > 8:
        raise ValueError("An industry can have at most 8 sections, so the report stays short.")
    if sum(s["fallback"] for s in sections) != 1:
        for s in sections:
            s["fallback"] = False
        sections[0]["fallback"] = True           # exactly one section takes what nothing else matches
    return {"name": name, "kpi_title": str(body.get("kpi_title") or "Key figures").strip()[:80] or "Key figures",
            "kpi_words": [w.strip().lower()[:40] for w in (body.get("kpi_words") or []) if isinstance(w, str) and w.strip()][:20],
            "sections": sections}


def for_company(db, company_id: int | None) -> dict:
    """{key: definition}: the built-in industries, with the company's own changes and additions winning."""
    from sqlalchemy import select
    from .models import ReportIndustry
    out = {k: {**v, "builtin": True, "changed": False} for k, v in BUILT_IN.items()}
    if company_id is not None:
        for r in db.scalars(select(ReportIndustry).where(ReportIndustry.company_id == company_id)):
            out[r.key] = {**(r.definition or {}), "key": r.key, "builtin": r.key in BUILT_IN, "changed": True, "id": r.id}
    return out


def get(db, company_id: int | None, key: str | None) -> dict:
    lib = for_company(db, company_id)
    return lib.get(key or "") or lib[DEFAULT]


def _match(words: list[str], text: str) -> int:
    return sum(len(w.split()) for w in words if re.search(r"(?<![a-z])" + re.escape(w.strip()).replace(r"\ ", r"[\s_-]+").replace(r"\-", r"[\s_-]+"), text))


def section_of(industry: dict, contract: dict) -> dict:
    """The section an answer belongs in: the one whose words it matches most - what is measured (the question before "by",
    "per"…, and the answer's main figure) counts twice, other figures and what it is broken down by once; a phrase counts once
    per word; earlier sections win ties - else the one that takes everything else."""
    question = (contract.get("question") or "").lower()
    parts = re.split(r"\s(?:by|per|for each|across|in each)\s", question + " ", maxsplit=1)
    subject, rest = parts[0], " ".join(parts[1:])
    from .bi_layout import _main_measure
    main = (_main_measure(contract) or {}).get("name", "") if contract["columns"] and "semantic_type" in contract["columns"][0] else ""
    figures = " ".join(c["name"] for c in contract["columns"] if c.get("semantic_type") in ("currency", "quantity", "number", "percentage")
                       and c["name"] != main).lower()
    others = " ".join(c["name"] for c in contract["columns"] if c.get("semantic_type") not in ("currency", "quantity", "number", "percentage")).lower()
    best, score = None, 0
    for s in industry["sections"]:                      # what is measured counts twice, what it is broken down by once
        n = 2 * _match(s["words"], subject) + _match(s["words"], rest) + 2 * _match(s["words"], main.lower()) + _match(s["words"], figures) \
            + _match(s["words"], others)
        if n > score:
            best, score = s, n
    return best or next((s for s in industry["sections"] if s.get("fallback")), industry["sections"][0])


def main_for(section: dict, audience: str) -> bool:
    group = AUDIENCE_GROUPS.get(audience or "")
    return group is None or group in (section.get("for") or ALL)
