"""Optional Python front end. Field names come from the workorder, never from guessed schemas."""
import csv
import io
import json
import sys
from copy import deepcopy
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
                queries=queries, hits=hits, lookups=[q["exact_lookup"] for q in queries if "exact_lookup" in q],
                answers=answers, claims=claims, sources=refs, recovery=recovered,
                duplicates=relations["duplicates"], families=relations["families"], issues=relations["issues"])


class Mapped(list):
    """An ordinary list plus replayable field selectors (no evaluation of code on replay)."""


class Keyed(dict):
    """ID-keyed view with the same replay metadata as a mapped list."""


def reply_view(datasets, *, statuses=None, citations=None, key=None, status="status",
               answer="answer", evidence="evidence", sep=""):
    names = [status, answer] + ([] if evidence is None else [evidence]) + ([] if key is None else [key])
    if not isinstance(sep, str) or not all(isinstance(n, str) and n.strip() for n in names) or len(set(names)) != len(names):
        raise ValueError("reply field names must be distinct and nonempty, sep must be a string")
    if citations is not None:
        if not isinstance(citations, dict) or not citations or not all(
                isinstance(v, str) and v.strip() for v in (*citations.keys(), *citations.values())):
            raise ValueError("citations must map output names to source fields")
        if not ({"doc_id", "path", "pid", "sha256"} & set(citations.values())
                or any(v.startswith("@relative:") for v in citations.values())):
            raise ValueError("citations must identify their source by doc_id, path, pid or sha256")
    items = [a for a in datasets["answers"] if not a.get("lookup_only")]
    ids = [a["id"] for a in items]
    needed = {q["question"]["id"] for q in datasets["queries"] if q["question"].get("purpose") != "lookup"}
    if not ids or len(ids) != len(set(ids)) or not needed <= set(ids):
        raise ValueError("missing or duplicate question IDs")
    if statuses is not None and (not isinstance(statuses, dict) or set(statuses) != set(ids)):
        raise ValueError("statuses must cover exactly the answered question IDs")
    result = Keyed() if key is None else Mapped()
    for item in items:
        qid, claims = item["id"], item["claims"]
        if not claims or not all(c["text"].strip() for c in claims):
            raise ValueError(f"{qid}: empty reply")
        states = {c["status"] for c in claims}
        label = statuses[qid] if statuses is not None else next(iter(states)) if len(states) == 1 else None
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f"{qid}: supply an explicit status for this reply")
        if label == "supported" and states <= {"missing", "restricted", "failed"}:
            raise ValueError(f"{qid}: an evidence gap cannot be marked supported")
        refs = {}
        for c in claims:
            if c["status"] not in {"missing", "restricted", "failed"} and not any(s["use"] == "support" for s in c["sources"]):
                raise ValueError(f"{qid}: missing support for a positive claim")
            for source in c["sources"]:
                try:
                    check_locator(source, citations)
                    projected = {k: project(source, v) for k, v in citations.items()} if citations else source
                except (KeyError, IndexError, TypeError) as exc:
                    raise ValueError(f"{qid}: citation field unavailable: {exc}") from exc
                refs.setdefault(compact(projected), projected)
        row = {status: label, answer: sep.join(c["text"] for c in claims)}
        if evidence is not None:
            row[evidence] = deepcopy(list(refs.values()))
        if key is None:
            result[qid] = row
        else:
            result.append({key: qid, **row})
    result.spec = dict(table="replies", columns=dict(statuses=deepcopy(statuses), citations=deepcopy(citations),
                       key=key, status=status, answer=answer, evidence=evidence, sep=sep))
    return result


def project(row, key):
    if isinstance(key, str) and key.startswith("@relative:"):
        base = rel(key.split(":", 1)[1]).strip("/")
        if not base or not row["path"].startswith(base + "/"):
            raise ValueError("actual source outside requested directory: " + row["path"])
        return row["path"][len(base)+1:]
    return field(row, key)


def check_locator(row, columns):
    if columns and row.get("pid") is None and row.get("overlapping_pids"):
        fields = set(columns.values())
        if "passage_spans" not in fields and "overlapping_pids" not in fields and not (
                fields & {"line", "source_span"} and
                (fields & {"doc_id", "path", "sha256"} or
                 any(str(f).startswith("@relative:") for f in fields))):
            raise ValueError("multi-part citation needs passage_spans or source identity and physical location")


def select(root, datasets, table, columns):
    if table == "lookup_map":
        result = Keyed({r["id"]: r["doc_ids"] for r in select(root, datasets, "lookups", {})})
        result.spec = dict(table=table, columns={})
        return result
    records = datasets[table]
    if table == "sources":
        for r in records:
            check_locator(r, columns)
    if table == "lookups":
        for r in records:
            if r["problem"]:
                raise ValueError(f'{r["id"]}: {r["problem"]}, inspect records in kb/hits.json')
    def value(r, key):
        if key in ("@text", "@text_lf", "@text_bom"):
            if table != "docs":
                raise ValueError("full text is restricted to verified docs")
            return full_text(root, r, key)
        return project(r, key)
    mapped = Mapped(deepcopy([{k: value(r, v) for k, v in columns.items()} if columns else r for r in records]))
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
    if isinstance(value, (Mapped, Keyed)):
        yield dict(path=list(path), **value.spec)
    elif isinstance(value, list):
        for i, child in enumerate(value):
            yield from bindings(child, path + (i,))
    elif isinstance(value, dict):
        for k, child in value.items():
            yield from bindings(child, path + (k,))


def verify(root, out, inv, relations, evidence, queries, recovered, result, plan, case=None, result_bytes=None):
    """Recompute projections from freshly reindexed originals, including raw full text."""
    datasets = data_sets(inv, relations, evidence, queries, recovered)
    issues = []
    from workorder import inspect_order
    issues.extend(inspect_order(case or {}, result, datasets, plan))
    for spec in plan["files"] + plan["fields"]:
        try:
            if spec["table"] == "replies":
                rows = reply_view(datasets, **spec["columns"])
            else:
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
    if sha(result_bytes if result_bytes is not None else (out / "result.json").read_bytes()) != plan.get("result_sha256"):
        issues.append({"delivery": "result.json changed after finish"})
    return issues


class Library:
    def __init__(self, source="/input", work="/app/work", output="/app/output", *, deny=(), context=(),
                 restore_root="recovered"):
        self.root, self.work, self.out = roots = [Path(x).resolve() for x in (source, work, output)]
        if len(set(roots)) != 3 or any(x in y.parents for x in roots for y in roots):
            raise ValueError("use disjoint roots")
        self.args = ["--input", str(self.root), "--work", str(self.work), "--output", str(self.out)]
        self.kb = self.out / "kb"
        self.case = load(under(self.root, "case.json"))
        self.rules = {"deny": [deny] if isinstance(deny, str) else list(deny),
                      "files": {rel(p): {"role": "context"} for p in ([context] if isinstance(context, str) else context)}}
        self.draft, self.exports = {}, []
        if restore_root != "recovered":
            self.rules["restore_root"] = restore_root
        self.expected = {}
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

    def alias(self, qid, term, sequence="path", **scope):
        """Exact alias lookup by original registry spelling, with optional administrative ordering."""
        self.ask([dict(id=qid, text=term, exact_alias=term, sequence=sequence, **scope)], lookup=True)

    def literal(self, qid, term, sequence="path", **scope):
        """Substring lookup on the complete decoded text of registered plain and delimited files."""
        self.ask([dict(id=qid, text=term, exact_body=term, sequence=sequence, **scope)], lookup=True)

    def claim(self, qid, text, *refs, **details):
        def expand(ref):
            if isinstance(ref, tuple) and len(ref) in (2, 3) and isinstance(ref[1], int):
                use = "background" if details.get("status") in {"missing", "restricted", "failed"} else "support"
                return {"doc_id": ref[0], "line": ref[1], "end_line": ref[-1], "use": use}
            return ref
        self.draft.setdefault(str(qid), []).append(dict(text=text, cite=[expand(x) for x in refs], **details))
        self.tables = None

    def build(self):
        self.work.mkdir(parents=True, exist_ok=True)
        plan, draft = self.work / "plan.json", self.work / "answers.json"
        atomic(plan, pretty(self.rules))
        atomic(draft, pretty(self.draft))
        # Keep a previous signed-off result away from the new batch. Do not
        # overwrite an independently edited answer or silently reuse a stale one.
        dst = under(self.out, "result.json")
        signed = under(self.kb, "delivery.json")
        if dst.exists() and signed.is_file() and "_kb_pending" not in load(dst):
            old = dst.read_bytes()
            if load(signed).get("result_sha256") != sha(old) or load(dst).get("case_id") != self.case.get("case_id"):
                raise ValueError("existing result edited or from another case; use a fresh output directory")
            atomic(under(self.work, "previous-" + sha(old) + ".json"), old)
            atomic(dst, pretty({"case_id": self.case["case_id"], "status": "partial",
                                "_kb_pending": "Rebuilding library. Check attachments and finish again."}))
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

    def found(self):
        """Exact searches as an ID -> ordered document IDs object, checked during replay."""
        return self.rows("lookup_map")

    def expect(self, *, questions=None, searches=None, documents=None, restored=None, files=None):
        """Pass the IDs, output paths and field -> filename pairs from the original order."""
        self.expected = {k: list(v) for k, v in dict(questions=questions, searches=searches,
                         documents=documents, restored=restored).items() if v is not None}
        if files is not None:
            self.expected["files"] = dict(files)
        if not self.expected:
            raise ValueError("specify expected IDs or files")

    def replies(self, *, statuses=None, citations=None, key=None, status="status", answer="answer",
                evidence="evidence", sep=""):
        """Merge claims per question. key=None creates an ID map, key='qid' creates an array."""
        if self.tables is None or self.snapshot != compact([self.rules, self.draft]):
            raise ValueError("call build after defining all questions and claims")
        if load(self.kb / "evidence.json")["errors"]:
            raise ValueError("resolve all kb/evidence.json errors before mapping replies")
        return reply_view(self.tables, statuses=statuses, citations=citations, key=key, status=status,
                          answer=answer, evidence=evidence, sep=sep)

    def export(self, name, table, **columns):
        dst = under(self.out, name)
        if dst.relative_to(self.out).parts[0].casefold() in ("kb", "recovered", "result.json"):
            raise ValueError("reserved output path")
        if self.tables is None:
            raise ValueError("call build before export")
        if (any(under(self.out, item["file"]) == dst for item in self.exports) or
                any(item.get("destination") and under(self.out, item["destination"]) == dst
                    for item in self.tables["recovery"])):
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
        if self.expected:
            plan["expected"] = self.expected
        from workorder import inspect_order
        issues = inspect_order(self.case, result, self.tables, plan)
        if issues:
            raise ValueError("delivery: " + compact(issues[:5]))
        for spec in plan["fields"]:
            if spec["table"] in ("replies", "lookups", "lookup_map") or self.expected:
                actual = result
                for k in spec["path"]:
                    actual = actual[k]
                expected = (reply_view(self.tables, **spec["columns"]) if spec["table"] == "replies"
                            else select(self.root, self.tables, spec["table"], spec["columns"]))
                if compact(actual) != compact(expected):
                    raise ValueError(spec["table"] + " changed after evidence mapping")
        if main(self.args + ["--check"], pending=(raw, pretty(plan).encode("utf8"))):
            raise ValueError("replay failed, inspect kb/check.json")
        return result
