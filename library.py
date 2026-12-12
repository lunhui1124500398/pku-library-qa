"""Optional Python front end. Field names come from the workorder, never from guessed schemas."""
import csv
import io
import json
import sys
from pathlib import Path
sys.dont_write_bytecode = True
from catalog import compact, decode, denied_patterns, full_text, rel, restricted, sha
from retrieval import unique_docs
from run import atomic, load, main, pretty, under


def field(row, path):
    if callable(path):
        return path(row)
    if not isinstance(path, str):
        return path
    if path in row:
        return row[path]
    value = row
    for name in path.split("."):
        value = value[int(name)] if isinstance(value, list) else value[name]
    return value


def read_records(text, suffix):
    if suffix in (".csv", ".tsv"):
        return list(csv.DictReader(io.StringIO(text, newline=""), delimiter="," if suffix == ".csv" else "\t"))
    if suffix in (".jsonl", ".ndjson"):
        return [json.loads(s) for s in text.split("\n") if s.strip()]
    if suffix == ".json":
        return json.loads(text)
    raise ValueError("expected .json, .jsonl, .csv or .tsv")


def data_sets(inv, relations, evidence, queries, recovered):
    answers = evidence["answers"]
    claims = [dict(c, qid=a["id"], number=i) for a in answers for i, c in enumerate(a["claims"], 1)]
    refs = [dict(s, qid=c["qid"], number=c["number"], claim=c["text"])
            for c in claims for s in c["sources"]]
    hits = [dict(h, qid=q["question"]["id"], rank=i)
            for q in queries for i, h in enumerate(q["hits"], 1)]
    return dict(docs=list(unique_docs(inv["files"])), files=inv["files"], register=inv["register"],
                queries=queries, hits=hits, answers=answers, claims=claims, sources=refs, recovery=recovered,
                duplicates=relations["duplicates"], families=relations["families"], issues=relations["issues"])


class Mapped(list):
    """An ordinary list plus replayable field selectors (no evaluation of code on replay)."""


def select(root, datasets, table, columns):
    records = datasets[table]
    def value(r, key):
        if key in ("@text", "@text_lf", "@text_bom"):
            if table != "docs":
                raise ValueError("full text is restricted to verified docs")
            return full_text(root, r, key)
        if isinstance(key, str) and key.startswith("@relative:"):
            base = rel(key.split(":",1)[1]).strip("/")
            if not base or not r["path"].startswith(base + "/"):
                raise ValueError("actual source outside requested directory: " + r["path"])
            return r["path"][len(base)+1:]
        return field(r, key)
    mapped = Mapped([{k: value(r, v) for k, v in columns.items()} if columns else r for r in records])
    mapped.spec = dict(table=table, columns=columns)
    return mapped


def serialize(rows, suffix):
    if suffix == ".json":
        text = pretty(rows)
    elif suffix in (".jsonl", ".ndjson"):
        text = "".join(compact(r) + "\n" for r in rows)
    elif suffix in (".csv", ".tsv"):
        headers = list(rows.spec["columns"]) or (list(rows[0]) if rows else [])
        if not headers:
            raise ValueError("empty table needs explicit column mapping")
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=headers, delimiter="," if suffix == ".csv" else "\t",
                                lineterminator="\r\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: compact(v) if isinstance(v, (list, dict)) else v for k, v in row.items()})
        text = stream.getvalue()
    else:
        raise ValueError("unsupported delivery format: " + suffix)
    if len(read_records(text, suffix)) != len(rows):
        raise ValueError("row count differs after serialization")
    return text.encode("utf8")


def bindings(value, path=()):
    if isinstance(value, Mapped):
        yield dict(path=list(path), **value.spec)
    elif isinstance(value, list):
        for i, child in enumerate(value):
            yield from bindings(child, path + (i,))
    elif isinstance(value, dict):
        for k, child in value.items():
            yield from bindings(child, path + (k,))


def verify(root, out, inv, relations, evidence, queries, recovered, result, plan):
    """Recompute projections from freshly reindexed originals, including raw full text."""
    datasets = data_sets(inv, relations, evidence, queries, recovered)
    issues = []
    for spec in plan["files"] + plan["fields"]:
        try:
            rows = select(root, datasets, spec["table"], spec["columns"])
            if "file" in spec:
                dst = under(out, spec["file"])
                data = dst.read_bytes()
                if sha(data) != spec["sha256"] or data != serialize(rows, dst.suffix.lower()):
                    raise ValueError("different content")
            else:
                actual = result
                for k in spec["path"]:
                    actual = actual[k]
                if compact(rows) != compact(actual):
                    raise ValueError("different rows or fields")
        except (KeyError, IndexError, ValueError, TypeError, OSError) as exc:
            issues.append({"delivery": spec.get("file", spec.get("path")), "error": str(exc)})
    if sha((out / "result.json").read_bytes()) != plan.get("result_sha256"):
        issues.append({"delivery": "result.json changed after finish"})
    return issues


class Library:
    def __init__(self, source="/input", work="/app/work", output="/app/output", *, deny=(), context=()):
        self.root, self.work, self.out = roots = [Path(x).resolve() for x in (source, work, output)]
        if len(set(roots)) != 3 or any(x in y.parents for x in roots for y in roots):
            raise ValueError("use disjoint roots")
        self.args = ["--input", str(self.root), "--work", str(self.work), "--output", str(self.out)]
        self.kb = self.out / "kb"
        self.case = load(under(self.root, "case.json"))
        self.rules = {"deny": [deny] if isinstance(deny, str) else list(deny),
                      "files": {rel(p): {"role": "context"} for p in ([context] if isinstance(context, str) else context)}}
        self.draft, self.exports = {}, []
        self.tables = None

    def read(self, name):
        name = rel(name)
        if restricted(name, denied_patterns(self.case, self.rules)):
            raise ValueError("restricted table " + name)
        f = under(self.root, name)
        if not f.stat().st_mode & 0o444:
            raise PermissionError(name)
        self.rules["files"].setdefault(name, {"role": "context"})
        return read_records(decode(f.read_bytes())[0], f.suffix.lower())

    def register(self, data, *, prefix="", **columns):
        rows = self.read(data) if isinstance(data, str) else data
        for i, row in enumerate(rows, 1):
            item = {k: field(row, v) for k, v in columns.items()} if columns else dict(row)
            item = {k: v for k, v in item.items() if v not in (None, "")}
            part = rel(item.pop("path"))
            if not part:
                raise ValueError("empty registration path")
            path = rel(prefix.rstrip("/") + "/" + part) if prefix else part
            if not path or path in self.rules["files"]:
                raise ValueError("empty or repeated registration path " + path)
            if isinstance(data, str) and ("version" in item or "state" in item):
                item.setdefault("basis", f"{data} record {i} (1-based, excluding header)")
            item["registry_entry"] = True
            self.rules["files"][path] = item

    def ask(self, data, *, lookup=False, registered_only=False, **columns):
        rows = self.read(data) if isinstance(data, str) else data
        if isinstance(rows, dict):
            rows = [dict(value, id=k) if isinstance(value, dict) else {"id":k, "text":value}
                    for k, value in rows.items()]
        for row in rows:
            q = {k: field(row, v) for k, v in columns.items()} if columns else dict(row)
            if lookup:
                q["purpose"] = "lookup"
            if registered_only:
                q["registered_only"] = True
            self.rules.setdefault("questions", []).append(q)

    def claim(self, qid, text, *refs, **details):
        def expand(ref):
            if isinstance(ref, tuple) and len(ref) in (2, 3) and isinstance(ref[1], int):
                return {"doc_id": ref[0], "line": ref[1], "end_line": ref[-1]}
            return ref
        self.draft.setdefault(str(qid), []).append(dict(text=text, cite=[expand(x) for x in refs], **details))
        self.tables = None

    def build(self):
        self.work.mkdir(parents=True, exist_ok=True)
        plan, draft = self.work / "plan.json", self.work / "answers.json"
        atomic(plan, pretty(self.rules))
        atomic(draft, pretty(self.draft))
        main(self.args + ["--rules", str(plan), "--answers", str(draft)])
        self.snapshot = compact([self.rules, self.draft])
        self.tables = data_sets(*(load(self.kb / (n + ".json")) for n in ("inventory", "relations", "evidence", "hits", "recovery")))
        self.exports = []

    def rows(self, table, **columns):
        if self.tables is None:
            raise ValueError("call build first")
        if any(callable(v) for v in columns.values()):
            raise ValueError("use field names in export selectors or transform rows in Python")
        return select(self.root, self.tables, table, columns)

    def export(self, name, table, **columns):
        dst = under(self.out, name)
        if dst.relative_to(self.out).parts[0].casefold() in ("kb", "recovered", "result.json"):
            raise ValueError("reserved output path")
        if any(item["file"] == name for item in self.exports):
            raise ValueError("duplicate output path")
        mapped = self.rows(table, **columns)
        data = serialize(mapped, dst.suffix.lower())
        atomic(dst, data)
        self.exports.append(dict(file=name, sha256=sha(data), count=len(mapped), **mapped.spec))
        return name

    def finish(self, **fields):
        if self.tables is None or self.snapshot != compact([self.rules, self.draft]):
            raise ValueError("call build after defining all questions and claims")
        result = {"case_id": self.case["case_id"], **fields}
        raw = pretty(result).encode("utf8")
        plan = dict(files=self.exports, fields=list(bindings(result)), result_sha256=sha(raw))
        atomic(self.out / "result.json", raw)
        atomic(self.kb / "delivery.json", pretty(plan))
        receipt = load(self.kb / "receipt.json")
        receipt["delivery_sha256"] = sha(pretty(plan).encode("utf8"))
        atomic(self.kb / "receipt.json", pretty(receipt))
        if main(self.args + ["--check"]):
            raise ValueError("replay failed, inspect kb/check.json")
        return result
