"""Run export_parts(deck, output) in a fresh ANSA batch process only."""
import hashlib
import json
from collections import Counter


def export_parts(deck, output):
    from ansa import base as ansa_base, constants as ansa_constants
    code = ansa_constants.NASTRAN
    if ansa_base.CollectEntities(code, None, "SHELL"):
        raise RuntimeError("Use a fresh ANSA batch session")
    with open(deck, "rb") as src:
        digest = hashlib.sha256(src.read()).hexdigest()
    ansa_base.InputNastran(deck)
    owners, parts, props = {}, {}, {}
    for part in ansa_base.CollectEntities(code, None, "ANSAPART"):
        entities = ansa_base.CollectEntities(code, part, "SHELL")
        if not entities:
            continue
        parts[part._id] = dict(name=part._name, elements=len(entities))
        for element in entities:
            if element._id in owners:
                raise ValueError("Ambiguous ANSA part ownership")
            owners[element._id] = part._id
    for prop in ansa_base.CollectEntities(code, None, "PSHELL"):
        ids = sorted(e._id for e in ansa_base.CollectEntities(code, prop, "SHELL"))
        if not ids:
            continue
        by_part = Counter(owners.get(i, -1) for i in ids)
        props[prop._id] = dict(name=prop._name, elements=len(ids), parts=dict(by_part),
                               eids_sha256=hashlib.sha256(",".join(map(str, ids)).encode()).hexdigest())
    if not props:
        raise RuntimeError("No populated PSHELLs in ANSA")
    with open(output, "w", encoding="utf-8") as f:
        json.dump(dict(deck_sha256=digest, parts=parts, properties=props), f,
                  ensure_ascii=False, indent=2)
