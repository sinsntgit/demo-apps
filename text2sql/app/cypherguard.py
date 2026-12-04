"""Read-only guard for Cypher (Neo4j). Standalone: no imports from the rest of AskData, so the
ontology builder can reuse this file as it is.

Rules (the server is a second line of defence: queries also run in a READ transaction, but a
read transaction still allows e.g. LOAD CSV from the server's disk, so the guard must refuse it):
  * exactly one statement;
  * only reading clauses (MATCH, OPTIONAL MATCH, WITH, UNWIND, RETURN, WHERE, ORDER BY, SKIP, LIMIT,
    UNION, CALL { ... } subqueries that themselves only read);
  * no CREATE / MERGE / SET / DELETE / DETACH / REMOVE / DROP / FOREACH / LOAD CSV / schema,
    user, role, database or transaction commands;
  * CALL <procedure> only from a short allow-list of read-only metadata procedures;
  * no apoc.*, dbms.*, gds.*, or any other namespaced function that is not on the allow-list.
"""
import re
from dataclasses import dataclass, field


class CypherBlocked(Exception):
    pass


@dataclass
class Checked:
    cypher: str
    labels: list[str] = field(default_factory=list)
    rel_types: list[str] = field(default_factory=list)
    properties: list[str] = field(default_factory=list)


MAX_LEN = 20_000

# Read-only metadata procedures that may be CALLed.
ALLOWED_PROCEDURES = {
    "db.labels", "db.relationshiptypes", "db.propertykeys",
    "db.schema.visualization", "db.schema.nodetypeproperties", "db.schema.reltypeproperties",
}

# Namespaced functions that are safe (everything else with a dot-namespace is refused).
ALLOWED_NAMESPACED_FUNCTIONS = {
    "date.truncate", "datetime.truncate", "localdatetime.truncate", "time.truncate", "localtime.truncate",
    "datetime.fromepoch", "datetime.fromepochmillis", "date.realtime", "datetime.realtime",
    "duration.between", "duration.indays", "duration.inmonths", "duration.inseconds",
    "point.distance", "point.withinbbox",
    "vector.similarity.cosine", "vector.similarity.euclidean",
}

_REFUSED_WORDS = {
    "create": "CREATE",
    "merge": "MERGE",
    "set": "SET",
    "delete": "DELETE",
    "detach": "DETACH DELETE",
    "remove": "REMOVE",
    "drop": "DROP",
    "foreach": "FOREACH",
    "load": "LOAD CSV",
    "alter": "ALTER",
    "grant": "GRANT",
    "deny": "DENY",
    "revoke": "REVOKE",
    "rename": "RENAME",
    "start": "START",
    "stop": "STOP",
    "terminate": "TERMINATE",
    "use": "USE",
    "show": "SHOW",
    "insert": "INSERT",
    "periodic": "USING PERIODIC COMMIT",
    "transactions": "CALL ... IN TRANSACTIONS",
    "cypher": "CYPHER runtime options",
    "profile": "PROFILE",
    "explain": "EXPLAIN",
    "terminate": "TERMINATE",
}

_FIRST_WORDS = {"match", "optional", "with", "unwind", "return", "call"}


def _tokens(text: str) -> list[tuple[str, str]]:
    """Split into (kind, value). kind: word, name (backticked), string, punct. Comments are dropped."""
    out: list[tuple[str, str]] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j + 1
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            if j < 0:
                raise CypherBlocked("Unterminated comment.")
            i = j + 2
        elif c in "'\"":
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == c:
                    break
                j += 1
            if j >= n:
                raise CypherBlocked("Unterminated text value.")
            out.append(("string", text[i + 1:j]))
            i = j + 1
        elif c == "`":
            j = i + 1
            while j < n:
                if text[j] == "`":
                    if j + 1 < n and text[j + 1] == "`":
                        j += 2
                        continue
                    break
                j += 1
            if j >= n:
                raise CypherBlocked("Unterminated quoted name.")
            out.append(("name", text[i + 1:j].replace("``", "`")))
            i = j + 1
        elif c.isalpha() or c == "_":
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            out.append(("word", text[i:j]))
            i = j
        elif c.isdigit():
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] in "._"):
                j += 1
            out.append(("number", text[i:j]))
            i = j
        else:
            out.append(("punct", c))
            i += 1
    return out


def _clean(text: str) -> str:
    text = (text or "").strip()
    text = re.sub(r"^```(?:cypher)?\s*|\s*```$", "", text, flags=re.I).strip()
    return re.sub(r";+\s*$", "", text).strip()


def check(text: str) -> Checked:
    cypher = _clean(text)
    if not cypher:
        raise CypherBlocked("No Cypher to run.")
    if len(cypher) > MAX_LEN:
        raise CypherBlocked("Cypher is too long.")
    toks = _tokens(cypher)
    if not toks:
        raise CypherBlocked("No Cypher to run.")
    if any(k == "punct" and v == ";" for k, v in toks):
        raise CypherBlocked("Only a single Cypher statement is allowed.")
    first = toks[0]
    if first[0] != "word" or first[1].lower() not in _FIRST_WORDS:
        raise CypherBlocked("Only read-only queries are allowed (they must start with MATCH, OPTIONAL MATCH, WITH, UNWIND, RETURN or CALL).")

    labels: list[str] = []
    rels: list[str] = []
    props: list[str] = []
    depth_rel = 0
    for idx, (kind, val) in enumerate(toks):
        prev = toks[idx - 1] if idx else ("", "")
        nxt = toks[idx + 1] if idx + 1 < len(toks) else ("", "")
        after_dot = prev == ("punct", ".")
        if kind == "word" and not after_dot:
            low = val.lower()
            if low in _REFUSED_WORDS:
                # "set"/"use"/... used as a plain name after ":" (label) or as a map key is still refused: be strict.
                raise CypherBlocked(f"{_REFUSED_WORDS[low]} is not allowed: AskData only reads from the graph.")
            if low == "call":
                _check_call(toks, idx)
            if low == "in" and nxt[0] == "word" and nxt[1].lower() == "transactions":
                raise CypherBlocked("CALL ... IN TRANSACTIONS is not allowed.")
        if kind == "word" and nxt == ("punct", ".") and not after_dot:
            # a namespaced name: apoc.x.y(...), dbms.x(...), db.x(...)
            parts, j = [val], idx
            while j + 2 < len(toks) and toks[j + 1] == ("punct", ".") and toks[j + 2][0] in ("word", "name"):
                parts.append(toks[j + 2][1])
                j += 2
            full = ".".join(parts).lower()
            callee = j + 1 < len(toks) and toks[j + 1] == ("punct", "(")
            if callee and full not in ALLOWED_NAMESPACED_FUNCTIONS and full not in ALLOWED_PROCEDURES:
                raise CypherBlocked(f"Function or procedure not allowed: {full}().")
            if parts[0].lower() in ("apoc", "dbms", "gds", "db") and not callee and len(parts) > 1 and \
                    full not in ALLOWED_PROCEDURES:
                # e.g. CALL apoc.x without parentheses
                raise CypherBlocked(f"Function or procedure not allowed: {full}.")
        # collect labels / relationship types / property names for the audit and for masking
        if kind in ("word", "name") and prev == ("punct", ":"):
            (rels if depth_rel > 0 else labels).append(val)
        if kind in ("word", "name") and after_dot and not (nxt == ("punct", "(")):
            props.append(val)
        if kind in ("word", "name") and nxt == ("punct", ":") and prev[0] == "punct" and prev[1] in "{,":
            props.append(val)
        if kind == "punct" and val == "[":
            depth_rel += 1
        elif kind == "punct" and val == "]":
            depth_rel = max(0, depth_rel - 1)
        if kind == "punct" and val == "|" and depth_rel > 0:
            pass
    return Checked(cypher=cypher, labels=sorted(set(labels)), rel_types=sorted(set(rels)),
                   properties=sorted(set(props)))


def _check_call(toks: list[tuple[str, str]], idx: int):
    nxt = toks[idx + 1] if idx + 1 < len(toks) else ("", "")
    if nxt == ("punct", "{") or nxt == ("punct", "("):
        return  # CALL { subquery }; its clauses are screened by the same scan
    parts, j = [], idx + 1
    while j < len(toks) and toks[j][0] in ("word", "name"):
        parts.append(toks[j][1])
        if j + 2 < len(toks) and toks[j + 1] == ("punct", "."):
            j += 2
        else:
            break
    name = ".".join(parts).lower()
    if name not in ALLOWED_PROCEDURES:
        raise CypherBlocked(f"Procedure not allowed: {name or '(unnamed)'}. Only read-only metadata procedures may be called.")


def is_read_only(text: str) -> bool:
    try:
        check(text)
        return True
    except CypherBlocked:
        return False
