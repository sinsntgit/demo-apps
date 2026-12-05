"""Which icon a class gets in the knowledge graph picture. Plain rules, no model: the class's own name counts most (its last
word, the noun, a little more), then its parents, then the standard term it is aligned to, then its definition, then the
industry of the ontology. The icon names are those of static/js/icons.js; a person can still choose another one there."""
import re

# icon -> words (a word matches when a name word starts with it; short words must match exactly)
WORDS = {
    "person": "person party customer patient employee user borrower applicant member candidate guest passenger farmer individual consumer human actor agent owner role tenant client contact driver",
    "graduation": "student school learner course teacher pupil lecturer",
    "building": "organisation organization company department unit institution agency authority branch supplier vendor manufacturer retailer distributor partner enterprise firm employer ministry",
    "bank": "bank lender insurer",
    "factory": "factory plant manufacturing production",
    "place": "location place site region area address city store warehouse facility field plot venue zone",
    "globe": "country market channel territory world",
    "home": "property house apartment lease housing estate",
    "product": "product item goods article sku offering material asset equipment part component package",
    "tractor": "tractor implement machinery",
    "vehicle": "vehicle car fleet",
    "truck": "shipment delivery transport truck carrier freight cargo consignment route",
    "plane": "flight aircraft airline trip itinerary",
    "cart": "order cart basket purchase sale shop",
    "receipt": "invoice bill receipt",
    "money": "payment price amount cost budget loan fee tax currency revenue transaction balance premium claim",
    "document": "document report record file contract certificate statement form letter specification deliverable policy",
    "event": "event appointment meeting visit booking reservation schedule season calendar",
    "clock": "time duration date period",
    "process": "process activity task step workflow procedure operation stage phase journey",
    "layers": "framework category level module model taxonomy classification hierarchy group",
    "chart": "measure metric kpi benchmark indicator score statistic observation reading result",
    "rule": "rule constraint regulation compliance control requirement standard obligation",
    "system": "system application platform software service interface",
    "database": "data dataset database catalogue repository registry",
    "network": "network relationship link connection graph",
    "target": "capability goal objective strategy outcome initiative",
    "award": "certification qualification award skill competency grade",
    "heart": "health clinical diagnosis condition treatment care",
    "pill": "medication drug prescription",
    "book": "book curriculum lesson subject library",
    "bolt": "energy power meter electricity grid utility",
    "leaf": "crop plant harvest farm soil seed livestock",
    "lock": "access permission credential security authentication",
    "flag": "milestone issue alert incident",
    "mail": "message email notification communication",
    "phone": "phone mobile call",
    "tool": "maintenance repair tool",
    "cloud": "cloud storage",
    "star": "rating review feedback loyalty reward",
    "scale": "legal law court case legislation act",
    "tag": "tag label code type",
}
DOMAIN = [("agri|farm|food", "leaf"), ("bank|financ|lend|insur", "bank"), ("health|clinic|medic|pharma", "heart"), ("educat|school|learn", "graduation"),
          ("energy|utilit|power", "bolt"), ("supply|logist|shipping", "truck"), ("retail|consumer|commerce|shop", "cart"), ("telecom|network operator", "phone"),
          ("real estate|construction|building", "home"), ("manufactur|industr", "factory"), ("government|public|citizen", "building"), ("travel|hospitality|tourism", "plane"),
          ("legal|law|regulat", "scale"), ("data|analytic|information tech|software", "database")]
ICONS = sorted(WORDS) + ["cube"]


def _tokens(text: str) -> list:
    return [t.lower() for t in re.findall(r"[A-Za-z][a-z]*|[A-Z]+(?![a-z])", re.sub(r"[_:]", " ", text or ""))]


def _hit(token: str, word: str) -> bool:
    return token == word or (len(word) >= 4 and token.startswith(word)) or (len(token) > 4 and word.startswith(token) and len(word) - len(token) <= 2)


def _score(tokens: list, weight: int, scores: dict, head: bool = False):
    for i, t in enumerate(tokens):
        for icon, words in WORDS.items():
            if any(_hit(t, w) for w in words.split()):
                scores[icon] = scores.get(icon, 0) + weight + (1 if head and i == len(tokens) - 1 else 0)


def pick(cls: dict, ancestors: list, domain: str = "") -> str:
    """The icon name for one class. `ancestors` are the classes above it (dicts), nearest first."""
    scores: dict = {}
    _score(_tokens(cls.get("label") or cls["id"]), 6, scores, head=True)
    for a in ancestors:
        _score(_tokens(a.get("label") or a["id"]), 1, scores)
    _score(_tokens(cls.get("aligned_to") or ""), 2, scores)
    _score(_tokens((cls.get("definition") or "").split(".")[0]), 0.5, scores)
    if scores:
        best = max(scores.values())
        for icon in WORDS:                       # ties go to the first icon listed
            if scores.get(icon) == best:
                return icon
    low = (domain or "").lower()
    for pattern, icon in DOMAIN:
        if re.search(pattern, low):
            return icon
    return "cube"
