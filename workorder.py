"""Compare explicit order requirements with replayable views. No prose/schema guessing."""
from collections import Counter


def schema_checks(obj, spec, path="$"):
    if not isinstance(spec, dict):
        return
    name = spec.get("type")
    types = {"object": dict, "array": list, "string": str, "boolean": bool,
             "number": (int, float), "integer": int, "null": type(None)}
    if isinstance(name, str) and name in types:
        if not isinstance(obj, types[name]) or (name in ("integer", "number") and isinstance(obj, bool)):
            yield f"{path}: expected {name}"
            return
    if isinstance(spec.get("enum"), list) and obj not in spec["enum"]:
        yield path + ": outside enum"
    if isinstance(obj, dict):
        keys = spec.get("required")
        for key in keys if isinstance(keys, list) else []:
            if isinstance(key, str) and key not in obj:
                yield f"{path}.{key}: required"
        props = spec.get("properties")
        if isinstance(props, dict):
            for key, value in obj.items():
                if key in props:
                    yield from schema_checks(value, props[key], f"{path}.{key}")
                elif spec.get("additionalProperties") is False:
                    yield f"{path}.{key}: unexpected field"
    if isinstance(obj, list):
        for i, item in enumerate(obj):
            yield from schema_checks(item, spec.get("items"), f"{path}[{i}]")
        for k, test in (("minItems", int.__lt__), ("maxItems", int.__gt__)):
            if isinstance(spec.get(k), int) and test(len(obj), spec[k]):
                yield f"{path}: violates {k}={spec[k]}"


def inspect_order(case, result, data, plan):
    """Only check fields that have an explicit, reproducible interpretation."""
    problems = []
    expected = plan.get("expected", {})
    fields, files = plan["fields"], plan["files"]
    if any(f["table"] == "replies" and f["columns"].get("evidence") is None for f in fields):
        if not any(f["table"] == "sources" and (not f["columns"] or
                   {"qid", "quote"} <= set(f["columns"].values())) for f in fields + files):
            problems.append("replies without inline evidence need a separate sources view with qid and quote")
    if not expected:
        return problems
    schema = case.get("output_contract", {})
    if isinstance(schema, dict):
        schema = next((schema[k] for k in ("result.json", "result_json", "json_schema", "schema")
                       if isinstance(schema.get(k), dict)), schema)
    problems.extend(schema_checks(result, schema))
    if result.get("case_id") != case.get("case_id"):
        problems.append("wrong case_id")
    views = {f["table"] for f in fields + files}
    exported = {f["file"] for f in files}
    for field, path in expected.get("files", {}).items():
        if result.get(field) != path or path not in exported:
            problems.append(f"{field} must point to the exported file {path}")
    actual = {
        "questions": [r["id"] for r in data["answers"] if not r.get("lookup_only")],
        "searches": [r["id"] for r in data["lookups"]],
        "documents": [r["doc_id"] for r in data["docs"]],
        "restored": [r["destination"] for r in data["recovery"] if r["verified"]],
    }
    accepted = {"questions": {"replies", "answers", "claims"}, "searches": {"lookups", "lookup_map"},
                "documents": {"docs"}}
    for key, ids in actual.items():
        if key not in expected:
            continue
        requested = expected[key]
        if len(set(requested)) != len(requested):
            problems.append("duplicate expected identifiers: " + key)
        if Counter(ids) != Counter(requested):
            problems.append({key: {"missing": list((Counter(requested) - Counter(ids)).elements()),
                                   "extra": list((Counter(ids) - Counter(requested)).elements())}})
        if requested and key in accepted and not views.intersection(accepted[key]):
            problems.append("missing mapped delivery for " + key)
    if any(not r.get("verified") for r in data["recovery"]):
        problems.append("unverified recovery")
    return problems
