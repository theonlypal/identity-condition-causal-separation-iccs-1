"""Recover original JSON slices from Google's terminal operation. Keys join items to slots."""

import json
import re
from collections import Counter
from .common import unique_json, require

WS = re.compile(r"[ \t\r\n]*")
DECODER = json.JSONDecoder()


def children(s, start):
    opening = s[start]
    require(opening in "[{", "JSON container expected")
    end = "}" if opening == "{" else "]"
    p = WS.match(s, start + 1).end()
    index = 0
    while s[p] != end:
        key = index
        if opening == "{":
            key, p = DECODER.raw_decode(s, p)
            p = WS.match(s, p).end()
            require(s[p] == ":", "Object colon expected")
            p = WS.match(s, p + 1).end()
        _, last = DECODER.raw_decode(s, p)
        yield key, p, last
        index += 1
        p = WS.match(s, last).end()
        if s[p] == end:
            break
        require(s[p] == ",", "Comma expected")
        p = WS.match(s, p + 1).end()


def locate(s, path):
    p = WS.match(s).end()
    for k in path:
        p = next(start for name, start, _ in children(s, p) if name == k)
    return p


def items(raw, keys):
    """Return key -> (item response bytes, linkage error); shared copies must agree."""
    op = unique_json(raw)
    require(isinstance(op, dict), "Batch operation expected")
    paths = []
    for base in (("response",), ("response", "output"), ("metadata", "output")):
        obj = op
        for name in base:
            obj = obj.get(name, {}) if isinstance(obj, dict) else {}
        if not isinstance(obj, dict) or "inlinedResponses" not in obj:
            continue
        value = obj["inlinedResponses"]
        path = base + ("inlinedResponses",)
        if isinstance(value, dict):
            value = value.get("inlinedResponses")
            path += ("inlinedResponses",)
        require(isinstance(value, list), "Malformed Google inline output")
        paths.append((path, value))
    result = {}
    counts = Counter()
    extra = []
    if paths:
        require(
            all(v == paths[0][1] for _, v in paths),
            "Conflicting Google Batch output copies",
        )
        s = raw.decode("utf-8")
        start = locate(s, paths[0][0])
        known = set(keys)
        for idx, a, b in children(s, start):
            item = paths[0][1][idx]
            meta = item.get("metadata") if isinstance(item, dict) else None
            k = meta.get("key") if isinstance(meta, dict) else None
            if not isinstance(k, str) or k not in known:
                extra.append(idx)
                continue
            counts[k] += 1
            if "response" in item and "error" not in item:
                _, l, r = next(t for t in children(s, a) if t[0] == "response")
                result[k] = (s[l:r].encode("utf-8"), None)
            elif "error" in item:
                result[k] = (s[a:b].encode("utf-8"), "item_error")
            else:
                result[k] = (s[a:b].encode("utf-8"), "malformed_item")
    for k in keys:
        if counts[k] == 0:
            result[k] = (None, "missing_item")
        elif counts[k] > 1:
            result[k] = (None, "duplicate_item")
    return result, extra
