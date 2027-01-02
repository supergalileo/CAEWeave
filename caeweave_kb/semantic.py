"""Offline latent semantic indexing on a bounded set of permitted passages."""
from __future__ import annotations

import math
import re
from collections import Counter

from .index import HAN, tokenize
from .passages import _hit

# Use concept names to seed candidates even when author and query use
# different terminology. No model download or transfer to an embedding API.
ALIASES = (
    ("白车身", "biw"), ("料厚", "板厚", "厚度"), ("灵敏度", "敏感度", "sensitivity"),
    ("拓扑优化", "topology"), ("模态", "振型", "modal"), ("扭转", "抗扭", "torsion"),
    ("频率响应", "频响", "frf"), ("有限元", "fea", "fem"), ("应力", "stress"),
    ("约束", "边界条件", "spc"), ("衬套", "bushing"), ("焊点", "点焊"),
    ("弹性模量", "杨氏模量"), ("试验设计", "实验设计", "doe"),
)


def features(text):
    words = re.findall(r"[\u3400-\u9fff]+|[a-z][a-z0-9]*|\d+", text.casefold())
    counts = Counter()
    for word in words:
        if not HAN.match(word):
            counts[word] += 1
        else:
            for i in range(len(word) - 1):
                counts[word[i:i + 2]] += 1
    return counts


def related(db, query, select, source, params, limit, offset, unique):
    try:
        import numpy as np
    except ImportError as exc:
        raise ValueError("相关段落检索需要 NumPy，请使用安装了 knowledge 依赖的 Python") from exc
    terms = features(query)
    concepts = []
    for synonyms in ALIASES:
        if any(s in query.casefold() for s in synonyms):
            concepts.append(synonyms)
            for synonym in synonyms:
                terms.update(features(synonym))
    if not terms:
        raise ValueError("相关检索需要至少两个连续汉字或一个英文术语")
    expression = " OR ".join('"' + tokenize(t) + '"' for t, _ in terms.most_common(48))
    sql = (select + ",p.body" + source + " AND passages MATCH ? "
           "ORDER BY bm25(passages,4,0.1,0.5), p.rowid LIMIT 240")
    rows = db.execute(sql, (*params, "body:(" + expression + ")")).fetchall()
    if not rows:
        return []
    # Corpus and IDF are computed *after* filtering. Hidden documents must not
    # affect the vectors, retrieval order or vocabulary of a served query.
    text = [re.sub(r" ?(" + HAN.pattern + r") ?", r"\1", r["body"]) for r in rows]
    docs = [features(t) for t in text]
    counts = Counter(k for doc in docs for k in doc)
    vocab = list(dict.fromkeys([k for k in terms if k in counts] +
                               [k for k, _ in counts.most_common(2000)]))
    positions = {k: j for j, k in enumerate(vocab)}
    matrix = np.zeros((len(rows) + 1, len(vocab)), dtype=np.float32)
    for i, doc in enumerate([*docs, terms]):
        for term, n in doc.items():
            if term in positions:
                matrix[i, positions[term]] = (1 + math.log(n)) * (
                    1 + math.log((1 + len(docs)) / (1 + counts[term])))
    matrix /= np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-8)
    basis = matrix[:-1]
    cosine = basis @ matrix[-1]
    # Truncated SVD through the small document Gram matrix, at most 240².
    values, vectors = np.linalg.eigh(basis @ basis.T)
    rank = min(32, max(1, len(rows) // 3))
    projection = vectors[:, -rank:][:, values[-rank:] > 1e-6]
    scores = 0.65 * cosine + 0.35 * projection @ (projection.T @ cosine)
    if concepts:
        for i, value in enumerate(text):
            folded = value.casefold()
            scores[i] += 0.35 * sum(any(t in folded for t in group)
                                    for group in concepts) / len(concepts)
    hits, seen = [], set()
    for i in np.argsort(-scores, kind="stable"):
        if scores[i] <= 0:
            break
        row = rows[i]
        key = (row["id"], row["revision"]) if unique else (
            row["digest"], row["unit"], row["position"], row["subposition"])
        if key in seen:
            continue
        seen.add(key)
        if len(seen) <= offset:
            continue
        start = min((text[i].casefold().find(t) for t in terms if t in text[i].casefold()), default=0)
        snippet = " ".join(text[i][max(0, start-40):start+160].split())[:180]
        item = _hit(row, "", excerpt_allowed=False)
        if row["origin"] is not None:
            item["snippet"] = snippet
        item["match"] = "related"
        hits.append(item)
        if len(hits) >= limit:
            break
    return hits
