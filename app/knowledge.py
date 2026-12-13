"""Knowledge retrieval: BM25 over past bugs, docs, PRDs, business rules and lessons from feedback.

Why BM25 and not embeddings: the corpus is small, domain words ("reversed", "CP-12",
"reconciliation") matter more than paraphrase, it costs nothing per query and it is fully
explainable during review. The interface (search -> ranked hits) lets us swap in embeddings later.
"""
import math
import re

from . import db

_WORD = re.compile(r"[a-z0-9\-]+")
STOP = set("the a an is are was were to of and or in on for with not be by this that it as at from we our".split())


def tokenize(text: str):
    return [w for w in _WORD.findall((text or "").lower()) if w not in STOP and len(w) > 1]


def _bm25(query, docs, k1=1.4, b=0.75):
    toks = [tokenize(d) for d in docs]
    n = len(toks) or 1
    avg = sum(len(t) for t in toks) / n or 1
    df = {}
    for t in toks:
        for w in set(t):
            df[w] = df.get(w, 0) + 1
    qt = tokenize(query)
    scores = []
    for t in toks:
        tf = {}
        for w in t:
            tf[w] = tf.get(w, 0) + 1
        s = 0.0
        for w in qt:
            if w in tf:
                idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
                s += idf * tf[w] * (k1 + 1) / (tf[w] + k1 * (1 - b + b * len(t) / avg))
        scores.append(s)
    return scores


def search(query: str, kinds=None, k: int = 4):
    rows = db.q("SELECT * FROM knowledge")
    if kinds:
        rows = [r for r in rows if r["kind"] in kinds]
    if not rows:
        return []
    scores = _bm25(query, [f"{r['title']} {r['title']} {r['tags']} {r['body']}" for r in rows])
    ranked = sorted(zip(scores, rows), key=lambda p: -p[0])
    out = []
    for s, r in ranked[:k]:
        if s <= 0:
            continue
        out.append({"id": r["id"], "kind": r["kind"], "title": r["title"], "body": r["body"][:900],
                    "source": r["source"], "score": round(s, 2),
                    "superseded_by": r["superseded_by"],
                    "warning": "SUPERSEDED - prefer the newer entry" if r["superseded_by"] else None})
    return out


def similar_cases(text: str, exclude_id=None, k: int = 3):
    rows = db.q("SELECT id,title,status,type FROM cases")
    rows = [r for r in rows if r["id"] != exclude_id]
    if not rows:
        return []
    bodies = []
    for r in rows:
        first = db.one("SELECT content FROM messages WHERE case_id=? AND role='user' ORDER BY id LIMIT 1", (r["id"],))
        bodies.append(f"{r['title'] or ''} {(first or {}).get('content', '')}")
    scores = _bm25(text, bodies)
    ranked = sorted(zip(scores, rows), key=lambda p: -p[0])
    return [dict(r, score=round(s, 2)) for s, r in ranked[:k] if s > 1.0]


def add(kind, title, body, tags="", source="", supersedes=None):
    kid = db.x("INSERT INTO knowledge(kind,title,body,tags,source,updated_at) VALUES (?,?,?,?,?,?)",
               (kind, title, body, tags, source, db.now()))
    if supersedes:
        db.x("UPDATE knowledge SET superseded_by=? WHERE id=?", (kid, supersedes))
    return kid
