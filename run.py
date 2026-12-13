"""Source-index-claim workbench. All paths are relative to the chosen roots."""
import argparse
import json
import os
import re
import sqlite3
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
sys.dont_write_bytecode = True
from catalog import compact, sha, denied_patterns, inventory, rel
from retrieval import relationships, passages, make_index, search, db_open, db_signature, match_register
from evidence import link_answers, preview_lines, review_markdown
from brief import brief
from reach import diagnose

VERSION = "1.6"


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def pretty(value):
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


def plain_file(path):
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        raise ValueError(f"refuse link {path}")


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    plain_file(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf8"))
    temp = Path(f.name)
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def under(base, relative):
    dest = PurePosixPath(relative.replace("\\", "/"))
    if dest.is_absolute() or not dest.parts or ".." in dest.parts or ":" in str(dest):
        raise ValueError("expected safe relative path")
    cursor = base
    for step in dest.parts:
        cursor /= step
        plain_file(cursor)
    if base not in cursor.resolve().parents:
        raise ValueError("outside destination root")
    return cursor


def contract_keys(contract):
    if isinstance(contract, dict):
        for key in ("result.json", "result_json", "schema", "json_schema"):
            if isinstance(contract.get(key), dict):
                return contract_keys(contract[key])
        if isinstance(contract.get("required"), list):
            return contract_keys(contract["required"])
        for k in ("fields", "required_fields", "properties"):
            if isinstance(contract.get(k), (dict, list)):
                return contract_keys(contract[k])
        return [str(k) for k in contract if k not in ("description", "type", "format", "example", "$schema")]
    keys = []
    for v in contract if isinstance(contract, list) else []:
        key = v if isinstance(v, str) else v.get("name", v.get("field")) if isinstance(v, dict) else None
        if key:
            keys.append(str(key))
    return keys


def questions(case, rules):
    raw = rules.get("questions")
    if raw is None:
        raw = []
        for k in ("questions", "queries", "searches"):
            val = case.get(k)
            if isinstance(val, list):
                raw.extend(val)
            if isinstance(val, dict):
                raw.extend({"id": key, "text": v} for key, v in val.items() if isinstance(v, str))
    if not isinstance(raw, list):
        raise ValueError("questions must be an array")
    items, seen = [], set()
    for i, item in enumerate(raw, 1):
        if isinstance(item, str):
            item = {"text": item}
        if not isinstance(item, dict):
            raise ValueError(f"question {i}: map id/text in rules")
        txt = next((item[k] for k in ("text", "question", "query", "prompt") if item.get(k)), None)
        if not isinstance(txt, str) or not txt.strip():
            raise ValueError(f"question {i}: map id/text in rules")
        qid = str(next((item[k] for k in ("id", "qid", "question_id", "query_id") if k in item), f"Q{i}"))
        if qid in seen:
            raise ValueError("duplicate question id " + qid)
        seen.add(qid)
        q = dict(item, id=qid, text=txt)
        for key in ("roles", "paths", "exclude", "terms"):
            string_list(q.get(key, []), key)
        if not isinstance(q.get("k", 8), int) or q.get("k", 8) <= 0:
            raise ValueError("k must be positive")
        if q.get("min_sources", 1) < 1:
            raise ValueError("min_sources must be positive")
        items.append(q)
    return items


def string_list(value, field):
    if not isinstance(value, list) or not all(isinstance(x, str) and x.strip() for x in value):
        raise ValueError(field + " must be a list of nonempty strings")


def validate_rules(rules):
    allowed = {"deny", "expected", "files", "questions", "recover", "restore_root"}
    if not isinstance(rules, dict) or set(rules) - allowed:
        raise ValueError("rules may contain only " + ", ".join(sorted(allowed)))
    for key in ("deny", "expected"):
        string_list(rules.get(key, []), key)
    for p, f in rules.get("files", {}).items():
        if rel(p) != p or p.startswith("/") or ".." in PurePosixPath(p).parts:
            raise ValueError("files keys use relative POSIX paths: " + p)
        if f.get("role", "document") not in {"control", "document", "context", "deny"}:
            raise ValueError(f"{p}: unknown role")
        if f.get("state", "unknown") not in {"current", "unknown", "draft", "historical", "withdrawn"}:
            raise ValueError(f"{p}: unknown state")
        for key in ("supersedes", "aliases"):
            string_list(f.get(key, []), key)
        if not isinstance(f.get("metadata", {}), dict):
            raise ValueError("metadata must be an object")
        if ("sha256" in f or "restore_to" in f or "preferred_source" in f) and not re.fullmatch("[a-fA-F0-9]{64}", f.get("sha256", "")):
            raise ValueError(f"{p}: use a complete SHA-256 from the authorized register")
    if not isinstance(rules.get("recover", []), list):
        raise ValueError("recover must be an array")
    prefix = rules.get("restore_root", "recovered")
    if not isinstance(prefix, str) or (prefix and (
            any(x in ("", ".", "..") for x in prefix.split("/")) or ":" in prefix or "\\" in prefix)):
        raise ValueError("restore_root must be a relative directory or an empty string")


def recovery(root, out, rows, operations, check=False):
    """Only copy a verified, catalogued ordinary file. Never clobber an existing target."""
    docs = {r["path"]: r for r in rows}
    result = []
    for op in operations:
        record = {"requested": op, "verified": False}
        try:
            src, target = op["from"], op["to"]
            r = docs[src]
            if not r.get("read") or r["status"] not in {"ok", "no_text", "unsupported"}:
                raise ValueError("source not cleared for copying")
            if op.get("sha256", r["sha256"]) != r["sha256"]:
                raise ValueError("source does not match expected digest")
            data = under(root, src).read_bytes()
            if sha(data) != r["sha256"]:
                raise ValueError("source changed during run")
            prefix = op.get("restore_root", "recovered")
            if not isinstance(target, str) or not target or target.startswith(("/", "\\")):
                raise ValueError("expected relative recovery target")
            dst = under(out, (prefix + "/" if prefix else "") + target)
            if dst.relative_to(out).parts[0].casefold() in {"kb", "result.json"}:
                raise ValueError("reserved recovery path")
            if not dst.exists():
                if check:
                    raise ValueError("missing restored file")
                dst.parent.mkdir(parents=True, exist_ok=True)
                with dst.open("xb") as f:
                    f.write(data)
                record["operation"] = "created"
            else:
                record["operation"] = "reused"
            record["destination"] = dst.relative_to(out).as_posix()
            record["source_sha256"] = r["sha256"]
            record["destination_sha256"] = sha(dst.read_bytes())
            if record["destination_sha256"] != r["sha256"]:
                raise ValueError("target differs, choose a fresh path")
            record["verified"] = True
        except (KeyError, ValueError, OSError, TypeError) as e:
            record.update(error=str(e), remedy="核对授权、原件哈希与目标路径，另选空路径重试")
        result.append(record)
    return result


def compile_case(root, directory, case, rules, answers):
    validate_rules(rules)
    qs = questions(case, rules)
    deny = denied_patterns(case, rules)
    rows, chunks = inventory(root, rules, deny)
    register, actions, unresolved = match_register(rows, rules)
    if "restore_root" in rules:
        actions = [dict(a, restore_root=rules["restore_root"]) for a in actions]
    rels = relationships(rows, chunks)
    rels["issues"].extend(unresolved)
    parts = list(passages(rows, chunks))
    index = directory / "index.sqlite"
    make_index(index, rows, parts)
    db = db_open(index)
    try:
        queries = [search(db, q, rows, parts, root) for q in qs]
    finally:
        db.close()
    preview_lines(root, queries, rows)
    linked = link_answers(answers, queries, parts, rows, rels, root)
    inv = {"case_id": case.get("case_id"), "denied_patterns": deny, "counts": dict(Counter(r["status"] for r in rows)),
           "indexed": sorted(chunks), "files": rows, "register": register, "restore_plan": actions + rules.get("recover", [])}
    for name, value in (("rules", rules), ("draft", answers), ("inventory", inv), ("relations", rels),
                        ("hits", queries), ("evidence", linked)):
        atomic(directory / (name + ".json"), pretty(value))
    atomic(directory / "passages.jsonl", "".join(compact(p) + "\n" for p in parts))
    atomic(directory / "review.md", review_markdown(rows, queries, rels, linked))
    reach = diagnose(rows, parts, queries, linked)
    atomic(directory / "reach.json", pretty(reach))
    atomic(directory / "handover.md", brief(inv, rels, linked, queries, reach))
    return inv, rels, linked, queries


def report_summary(inv, rels, evidence, recovered, contract):
    return {"case_id": inv["case_id"], "counts": inv["counts"], "indexed": len(inv["indexed"]),
            "duplicates": len(rels["duplicates"]), "issues": rels["issues"][:6],
            "answers": len(evidence["answers"]), "errors": evidence["errors"][:8],
            "recovered": sum(r["verified"] for r in recovered), "contract_hints": contract_keys(contract)}


def latest_changes(previous, inv):
    def key(item):
        return {k: item.get(k) for k in ("status", "sha256", "version", "state", "role", "doc_id", "mode")}
    old, new = ({r["path"]: key(r) for r in data.get("files", [])} for data in [previous, inv])
    return [dict(path=p, before=old.get(p), after=new.get(p))
            for p in sorted(set(old) | set(new)) if old.get(p) != new.get(p)]


def check_replay(root, tmp, out, kb, case, rules, answers, pending=None):
    inv, rels, evidence, qs = compile_case(root, tmp, case, rules, answers)
    errors = evidence["errors"][:]
    manifest = load(kb / "receipt.json")
    for file in tmp.iterdir():
        target = under(kb, file.name)
        if not target.is_file() or sha(target.read_bytes()) != manifest["sha256"].get(file.name):
            errors.append({"changed_or_missing": file.name})
        elif file.name == "index.sqlite":
            expected, actual = db_signature(file), db_signature(target)
            if actual != expected or actual != manifest.get("index"):
                errors.append({"index": "logical mismatch"})
        elif file.read_bytes() != target.read_bytes():
            errors.append({"replay_mismatch": file.name})
    if manifest.get("case_id") != case.get("case_id"):
        errors.append({"receipt": "case mismatch"})
    restored = recovery(root, out, inv["files"], inv["restore_plan"], True)
    requested = [p for p, f in rules.get("files", {}).items() if f.get("restore_to")]
    for path in requested:
        if not any(x.get("registered_path") == path for x in inv["restore_plan"]):
            errors.append({"recovery_not_authorized_or_unresolved": path})
    receipt_path = under(kb, "recovery.json")
    if sha(receipt_path.read_bytes()) != manifest["sha256"].get("recovery.json"):
        errors.append({"modified": "recovery.json"})
    original = load(receipt_path)
    if len(original) != len(restored) or any(not r.get("verified") for r in original):
        errors.append({"recovery": "prior recovery incomplete"})
    for logged, current in zip(original, restored):
        if any(logged.get(k) != current.get(k) for k in
               ("requested", "destination", "source_sha256", "destination_sha256")):
            errors.append({"recovery": "saved operation differs from replay"})
    for operation in restored:
        if not operation["verified"]:
            errors.append(operation)
    raw = pending[0] if pending else under(out, "result.json").read_bytes()
    result = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(result, dict) or not case.get("case_id") or result.get("case_id") != case.get("case_id"):
        errors.append({"result": "missing or wrong case_id"})
    if isinstance(result, dict) and "_kb_pending" in result:
        errors.append({"result": "adapt result.json to actual contract and remove _kb_pending"})
    answers_in_result = result.get("answers") if isinstance(result, dict) else None
    custom = None
    if pending:
        from library import verify
        custom = json.loads(pending[1])
        errors.extend(verify(root, out, inv, rels, evidence, qs, original, result, custom, case, raw))
    elif "delivery_sha256" in manifest:
        path = under(kb, "delivery.json")
        if not path.is_file() or sha(path.read_bytes()) != manifest["delivery_sha256"]:
            errors.append({"delivery": "missing or modified delivery manifest"})
        else:
            from library import verify
            custom = load(path)
            errors.extend(verify(root, out, inv, rels, evidence, qs, original, result, custom, case))
    elif under(kb, "delivery.json").exists():
        errors.append({"delivery": "new build, regenerate custom exports and call finish"})
    standard = isinstance(answers_in_result, list) and all(isinstance(x, dict) and "claims" in x for x in answers_in_result)
    if custom and any(b["path"] == ["answers"] and (b["columns"] or b["table"] != "answers") for b in custom["fields"]):
        standard = False
    if standard and answers_in_result != evidence["answers"]:
        errors.append({"result": "answers differ from replayed claims"})
    required = contract_keys(case.get("output_contract"))
    missing = [key for key in required if key not in result or result[key] is None]
    if missing:
        errors.append({"check_contract_keys": missing})
    if not inv["indexed"]:
        errors.append({"index": "no usable evidence"})
    if not qs:
        errors.append({"search": "no questions mapped"})
    report = {"passed": not errors, "errors": errors, "standard_answers_compared": standard,
              "workorder": custom.get("expected") if custom else None,
              "delivery_files": [x["file"] for x in custom["files"]] if custom else [],
              "delivery_fields": [x["path"] for x in custom["fields"]] if custom else [],
              "index_rebuilt": db_signature(tmp / "index.sqlite"),
              "replayed_questions": len(qs), "citations": sum(len(c["sources"]) for a in evidence["answers"] for c in a["claims"]),
              "restored_files": restored, "issues": rels["issues"], "review": evidence["review"],
              "scope": "Checks replay of kb evidence and index, recovery hashes and result top-level key hints. Review final answer meaning and custom contract manually."}
    if pending and not errors:
        # Verify against a fresh rebuild first. The completed answer is the last
        # file installed, so a failed rebuild never publishes a completed draft.
        manifest["delivery_sha256"] = sha(pending[1])
        atomic(under(kb, "delivery.json"), pending[1])
        atomic(under(kb, "receipt.json"), pretty(manifest))
        dst = under(out, "result.json")
        atomic(dst, raw)
        if dst.read_bytes() != raw:
            raise ValueError("cannot read back result.json")
    atomic(kb / "check.json", pretty(report))
    print(compact({"passed": not errors, "errors": errors[:8], "citations": report["citations"],
                   "review": len(report["review"]), "issues": len(rels["issues"]), "report": "kb/check.json"}))
    return int(bool(errors))


def main(argv=None, *, pending=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name, default in [("input", "/input"), ("work", "/app/work"), ("output", "/app/output")]:
        parser.add_argument("--" + name, type=Path, default=Path(default))
    parser.add_argument("--rules", type=Path, help="local policy, catalog, questions and recovery plan JSON")
    parser.add_argument("--answers", type=Path, help="JSON object mapping question IDs to atomic claims")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--scan", action="store_true", help="case.json and paths only, writes work/scan.json")
    modes.add_argument("--check", action="store_true", help="rebuild in scratch, check published evidence and result")
    modes.add_argument("--show", nargs="+", help="read exact passages by pid from the last published index")
    args = parser.parse_args(argv)
    root, work, out = [p.resolve() for p in (args.input, args.work, args.output)]
    if not root.is_dir():
        raise ValueError("input must be an existing directory")
    if any(x == y or x in y.parents for x, y in ((root, out), (root, work), (out, root), (work, root), (out, work), (work, out))):
        raise ValueError("input, work and output must be disjoint")
    work.mkdir(parents=True, exist_ok=True)
    kb = out / "kb"
    plain_file(kb)
    plain_file(out / "recovered")
    case_file = under(root, "case.json")
    case = load(case_file) if case_file.is_file() else {}
    if args.show:
        index = under(kb, "index.sqlite")
        db = db_open(index)
        try:
            for pid in args.show:
                row = db.execute("SELECT path,loc,text FROM passages WHERE pid=?", (pid,)).fetchone()
                if not row:
                    raise ValueError("unknown pid " + pid)
                print(compact(dict(pid=pid, path=row[0], loc=json.loads(row[1]), text=row[2])))
        finally:
            db.close()
        return 0
    rules = load(args.rules) if args.rules else (load(under(kb, "rules.json")) if args.check else {})
    validate_rules(rules)
    if args.scan:
        deny = denied_patterns(case, rules)
        rows, _ = inventory(root, rules, deny, scan=True)
        atomic(work / "scan.json", pretty({"denied_patterns": deny, "files": rows}))
        print(compact({"case_id": case.get("case_id"), "case_keys": list(case), "entries": len(rows),
                       "auto_deny": deny, "contract_hints": contract_keys(case.get("output_contract"))}))
        return 0
    answers = load(args.answers) if args.answers else (load(under(kb, "draft.json")) if args.check else {})
    with tempfile.TemporaryDirectory(dir=work) as td:
        tmp = Path(td)
        if args.check:
            return check_replay(root, tmp, out, kb, case, rules, answers, pending)
        inv, rels, linked, queries = compile_case(root, tmp, case, rules, answers)
        restored = recovery(root, out, inv["files"], inv["restore_plan"])
        atomic(tmp / "recovery.json", pretty(restored))
        contract = case.get("output_contract")
        summary = report_summary(inv, rels, linked, restored, contract)
        kb.mkdir(parents=True, exist_ok=True)
        prev_file = under(kb, "inventory.json")
        previous = load(prev_file) if prev_file.is_file() else {}
        receipt = {"case_id": case.get("case_id"), "version": VERSION, "utc": datetime.now(timezone.utc).isoformat(),
                   "changes": latest_changes(previous, inv), "index": db_signature(tmp / "index.sqlite"), "sha256": {}}
        for file in tmp.iterdir():
            data = file.read_bytes()
            receipt["sha256"][file.name] = sha(data)
            atomic(kb / file.name, data)
        atomic(kb / "receipt.json", pretty(receipt))
        with under(kb, "changes.jsonl").open("a", encoding="utf8") as f:
            f.write(compact(dict(receipt, recovery=restored)) + "\n")
        atomic(kb / "check.json", pretty({"passed": False, "reason": "recheck after latest build"}))
        result_path = under(out, "result.json")
        partial = {key: None for key in summary["contract_hints"]}
        partial.update(case_id=case.get("case_id"), status="partial", answers=linked["answers"],
                       sources="kb/evidence.json", change_records="kb/changes.jsonl",
                       uncertainty={"scope": inv["counts"], "issues": rels["issues"], "review": linked["review"],
                                    "errors": linked["errors"], "failed_recovery": [r for r in restored if not r["verified"]]},
                       _kb_pending="Agent must check actual instructions and contract, then write the final result.")
        if not result_path.exists() or "_kb_pending" in load(result_path):
            atomic(result_path, pretty(partial))
        else:
            summary["preserved"] = "existing result.json retained, refresh manually"
        print(compact(summary))
        return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf8")
    try:
        sys.exit(main())
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError) as exc:
        print(compact({"error": type(exc).__name__, "reason": str(exc)}), file=sys.stderr)
        sys.exit(2)
