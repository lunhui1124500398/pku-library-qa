"""Version map, persistent inverse index and deterministic multilingual ranking."""
import math
import re
import sqlite3
from collections import Counter, defaultdict
from catalog import compact, fold, sha, matches, full_text
from paper_identity import canonical

HAN = r"[\u3400-\u9fff]+"
STOP = set("what which in a an and on the for how was were is are to of at this where by did from with do we".split())


def tokens(s):
    for w in re.findall(HAN + r"|[^\W_\u3400-\u9fff]+", fold(s)):
        if re.fullmatch(HAN, w):
            if len(w) == 1:
                yield w
            for i in range(len(w) - 1):
                yield w[i:i+2]
        elif w not in STOP:
            yield w


def priority(r):
    return (not r["canonical"], r["role"] != "document",
            {"current": 0, "unknown": 1, "draft": 2, "historical": 3, "withdrawn": 4}.get(r["state"], 3),
            r["path"])


def relationships(rows, chunks):
    audit = {"duplicates": [], "similar_text": [], "aliases": {}, "families": [], "issues": []}
    issues = audit["issues"]
    hashes, normalized, aliases, families = (defaultdict(list) for i in range(4))
    docs = {r["path"]: r for r in rows if r["path"] in chunks}
    for p, r in docs.items():
        hashes[r["sha256"]].append(r)
        normalized[r["text_hash"]].append(r)
        families[r["family"]].append(r)
        for key in [p, r["doc_id"]] + r["aliases"]:
            if p not in aliases[fold(str(key))]:
                aliases[fold(str(key))].append(p)
        if (r["state"] != "unknown" or r["version"] != "unknown" or r["supersedes"]) and not r["authority"]:
            issues.append({"path": p, "problem": "version_basis_missing"})
        for old in r["supersedes"]:
            old = next((v["path"] for v in docs.values() if old in v.get("resolved_paths", [])), old)
            if old not in docs or docs.get(old, {}).get("family") != r["family"] or old == p:
                issues.append({"path": p, "problem": "invalid_predecessor", "target": old})
            elif docs[old]["state"] == "current":
                issues.append({"path": p, "problem": "predecessor_still_current", "target": old})
    for digest, group in hashes.items():
        ordered = sorted(group, key=priority)
        winner = ordered[0]["path"]
        for r in group:
            r["representative"] = winner
        if len(group) > 1:
            audit["duplicates"].append({"sha256": digest, "representative": winner,
                                        "copies": [r["path"] for r in ordered[1:]]})
            if sum(r["canonical"] for r in group) > 1:
                issues.append({"path": winner, "problem": "multiple_representatives"})
    for group in normalized.values():
        if len({r["sha256"] for r in group}) > 1:
            audit["similar_text"].append([r["path"] for r in group])
    for k, paths in aliases.items():
        audit["aliases"][k] = paths
        if len({docs[p]["family"] for p in paths}) > 1 and len({docs[p]["sha256"] for p in paths}) > 1:
            issues.append({"alias": k, "problem": "ambiguous_alias", "targets": paths})
    for family, group in families.items():
        current = [r for r in group if r["state"] == "current"]
        if len({r["sha256"] for r in current}) > 1:
            issues.append({"family": family, "problem": "multiple_current"})
        redirects = {key: row["path"] for row in group for key in row.get("resolved_paths", [])}
        edges = [(redirects.get(old, old), r["path"]) for r in group for old in r["supersedes"]
                 if redirects.get(old, old) in docs and docs[redirects.get(old, old)]["family"] == family]
        versions = {}
        for r in group:
            if r["version"] != "unknown":
                h = versions.setdefault(str(r["version"]), r["sha256"])
                if h != r["sha256"]:
                    issues.append({"path": r["path"], "problem": "same_version_different_bytes"})
        # Detect cycles without recursively following an arbitrarily deep graph.
        pending = set(edges)
        while pending:
            successors = {v for _, v in pending}
            reduced = {(u, v) for u, v in pending if u in successors}
            if reduced == pending:
                issues.append({"family": family, "problem": "cyclic_supersedes"})
                break
            pending = reduced
        distinct = list({r["sha256"]: r["path"] for r in sorted(group, key=priority, reverse=True)}.values())
        pairs = edges or [(p, distinct[-1]) for p in distinct[:-1]]
        diffs = []
        for a, b in pairs:
            before, after = ([t for _, t in chunks[p]] for p in (a, b))
            counts_a, counts_b = Counter(before), Counter(after)
            minus, plus = counts_a - counts_b, counts_b - counts_a
            diffs.append({"left": a, "right": b, "explicit_order": bool(edges),
                          "removed_blocks": sum(minus.values()), "added_blocks": sum(plus.values()),
                          "removed_examples": [s[:240] for s in list(minus)[:3]],
                          "added_examples": [s[:240] for s in list(plus)[:3]],
                          "sequence_changed": before != after})
        audit["families"].append({"family": family, "members": [r["path"] for r in group],
                                  "current": [r["path"] for r in current], "comparisons": diffs})
    return audit


def passages(rows, chunks):
    for r in rows:
        path = r["path"]
        if path not in chunks:
            continue
        prefix = sha((path + "\0" + r["sha256"]).encode())[:12]
        for n, (loc, body) in enumerate(chunks[path], 1):
            yield {"pid": f"{prefix}.{n}", "path": path, "version": r["version"], "state": r["state"],
                   "loc": loc, "text": body}


def unique_docs(rows):
    """One searchable representative per digest, scoped to a supplied digest register."""
    scoped = any(row.get("registry_entry") or ("registered" in row and row.get("role") not in {"context", "control"}) for row in rows)
    candidates = [row for row in rows if row.get("role") == "document" and row.get("passages")
                  and not row.get("unresolved_registration")
                  and (not scoped or row.get("resolved_paths") or (row.get("registry_entry") and "registered" not in row))]
    seen = set()
    for r in sorted(candidates, key=priority):
        if r["sha256"] not in seen:
            seen.add(r["sha256"])
            yield dict(r, registered_path=r.get("resolved_paths", [r["path"]])[0])


def make_index(file, rows, parts):
    db = sqlite3.connect(file)
    try:
        db.executescript("""
        CREATE TABLE files(path TEXT PRIMARY KEY, receipt TEXT);
        CREATE TABLE documents(doc_id,registered_path TEXT,path TEXT,version,sha256 TEXT PRIMARY KEY);
        CREATE INDEX by_doc_id ON documents(doc_id);
        CREATE TABLE aliases(alias TEXT, path TEXT, PRIMARY KEY(alias,path)) WITHOUT ROWID;
        CREATE TABLE passages(pid TEXT PRIMARY KEY, path TEXT, loc TEXT, text TEXT, length INTEGER);
        CREATE TABLE postings(term TEXT, pid TEXT, tf INTEGER, PRIMARY KEY(term,pid)) WITHOUT ROWID;
        CREATE INDEX by_path ON passages(path);
        """)
        db.executemany("INSERT INTO documents VALUES (?,?,?,?,?)",
                       ((r["doc_id"], r["registered_path"], r["path"], r["version"], r["sha256"]) for r in unique_docs(rows)))
        for r in rows:
            db.execute("INSERT INTO files VALUES (?,?)", (r["path"], compact(r)))
            if r.get("passages"):
                for a in [r["path"], r["doc_id"]] + r["aliases"]:
                    db.execute("INSERT OR IGNORE INTO aliases VALUES (?,?)", (fold(str(a)), r["path"]))
        for part in parts:
            count = Counter(tokens(part["text"]))
            db.execute("INSERT INTO passages VALUES (?,?,?,?,?)",
                       (part["pid"], part["path"], compact(part["loc"]), part["text"], sum(count.values())))
            db.executemany("INSERT INTO postings VALUES (?,?,?)",
                           ((term, part["pid"], tf) for term, tf in count.items()))
        db.commit()
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    finally:
        db.close()


def db_open(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def db_signature(path):
    import hashlib
    db = db_open(path)
    try:
        h = hashlib.sha256()
        counts = {}
        for table in ("files", "documents", "aliases", "passages", "postings"):
            n = 0
            h.update(table.encode())
            for row in db.execute(f"SELECT * FROM {table} ORDER BY 1,2"):
                h.update(compact(row).encode())
                n += 1
            counts[table] = n
        return {"tables": counts, "logical_sha256": h.hexdigest()}
    finally:
        db.close()


def in_scope(r, q):
    if r.get("role") not in q.get("roles", ["document"]):
        return False
    paths = [r["path"], *r.get("resolved_paths", [])]
    if q.get("paths") and not any(matches(p, q["paths"]) for p in paths):
        return False
    if any(matches(p, q.get("exclude", [])) for p in paths):
        return False
    for field, value in q.get("where", {}).items():
        if r.get(field, r["metadata"].get(field)) not in (value if isinstance(value, list) else [value]):
            return False
    return True


def management_context(docs, eligible, top, shown):
    """One hop from observed document IDs to permitted contextual passages only."""
    if not any(r.get("role")=="context" for r in docs.values()):
        return []
    owners = defaultdict(set)
    for r in docs.values():
        if r.get("role")=="document" and not r.get("unresolved_registration"):
            owners[str(r["doc_id"])].add(r["sha256"])
    ids = {}
    for h in top:
        r = docs[h["path"]]
        key = str(r["doc_id"])
        if (r.get("role")=="document" and key!=r["path"] and not r.get("unresolved_registration")
                and len(owners[key])==1 and 2<=len(key)<=64 and not key.isdecimal()):
            ids.setdefault(key, re.compile(r"(?<![a-zA-Z0-9_])"+re.escape(key)+r"(?![a-zA-Z0-9_])"))
        if len(ids)>=12:
            break
    found = []
    for p in eligible.values():
        r = docs[p["path"]]
        if r.get("role")!="context" or p["pid"] in shown:
            continue
        joined = [key for key,pattern in ids.items() if pattern.search(p["text"])]
        if joined:
            found.append(dict(p, doc_id=r["doc_id"], via_ids=joined))
    found.sort(key=lambda p: (-len(p["via_ids"]), "row" in p["loc"], p["path"],p["pid"]))
    return found[:6]


def version_chain(entries, anchor):
    """Return the oldest-first connected chain containing anchor, or no provable order."""
    successors = defaultdict(set)
    for path, entry in entries.items():
        for older in entry["supersedes"]:
            successors[older].add(path)
    seen = set()
    path = anchor
    while path in entries and path not in seen:
        seen.add(path)
        predecessors = set(entries[path]["supersedes"])
        if not predecessors:
            break
        if len(predecessors) != 1:
            return []
        path = predecessors.pop()
    else:
        return []  # Missing or unreadable predecessor, or cycle.
    ordered, families = [], set()
    while True:
        ordered.append(path)
        if entries[path]["family"] is not None:
            families.add(entries[path]["family"])
        newer = successors[path]
        if not newer:
            return ordered if len(families) <= 1 else []
        if len(newer) != 1:
            return []
        child = next(iter(newer))
        if set(entries[child]["supersedes"]) != {path}:
            return []
        path = child


def exact_lookup(q, rows, root):
    """Resolve exact aliases or literal text on accessible registered documents only."""
    mode = "alias" if "exact_alias" in q else "body"
    term = q["exact_" + mode]
    if "exact_body" in q and "exact_alias" in q:
        raise ValueError("use one exact lookup mode per query")
    if not isinstance(term, str) or not term.strip() or q.get("purpose") != "lookup":
        raise ValueError("exact lookup needs nonempty text and purpose=lookup")
    order = q.get("sequence", "path")
    if order not in ("path", "newest", "oldest"):
        raise ValueError("sequence must be path, newest or oldest")
    matched, skipped, searched = [], [], []
    entries = {}
    for r in rows:
        if r.get("role") != "document" or not r.get("passages") or r.get("unresolved_registration"):
            continue
        if not r.get("registrations"):
            continue
        # Registration metadata may prove order through editions outside the requested matches.
        for entry in r["registrations"]:
            entries[entry["path"]] = entry
        if not in_scope(r, q):
            continue
        if mode == "body":
            if r.get("parser") not in ("plain", "delimited"):
                skipped.append(r["path"])
                continue
            text = full_text(root, r)
        searched.append(r["path"])
        for entry in r["registrations"]:
            if term not in (entry["aliases"] if mode == "alias" else text):
                continue
            matched.append(dict(registered_path=entry["path"], path=r["path"], doc_id=r["doc_id"],
                                version=r["version"], predecessors=entry["supersedes"], family=entry["family"],
                                sha256=r["sha256"], state=r["state"]))
    matched.sort(key=lambda r: r["registered_path"])
    problem = "unsupported_literal_text" if skipped else None
    if len({m["doc_id"] for m in matched}) != len(matched):
        problem = "nonunique_document_id"
    if not problem and len(matched)>1 and order != "path":
        chain = version_chain(entries, matched[0]["registered_path"])
        by_path = {m["registered_path"]: m for m in matched}
        if not by_path.keys() <= set(chain):
            problem = "nonlinear_or_incomplete_chain"
        else:
            if order == "newest":
                chain.reverse()
            matched = [by_path[p] for p in chain if p in by_path]
    return dict(id=q["id"], mode=mode, term=term, order=order, problem=problem, records=matched,
                searched=sorted(searched), skipped=sorted(skipped),
                doc_ids=None if problem else [m["doc_id"] for m in matched])


def search(db, q, rows, parts, root=None):
    docs = {r["path"]: r for r in rows if r.get("passages") and in_scope(r, q)}
    if q.get("registered_only"):
        canonical = {path for path, in db.execute("SELECT path FROM documents")}
        docs = {path: doc for path, doc in docs.items() if path in canonical}
    all_ids = {x["pid"]: x for x in parts if x["path"] in docs}
    queries = [q["text"]] + q.get("terms", [])
    vocabulary = sorted(set(tokens(" ".join(queries))))
    eligible = len(all_ids)
    k = q.get("k", 8)
    length = {pid: n for pid, n in db.execute("SELECT pid,length FROM passages") if pid in all_ids}
    avg = sum(length.values()) / max(1, eligible) or 1
    evidence, hits = Counter(), defaultdict(list)
    for term in vocabulary:
        posting = [(pid, n) for pid, n in db.execute("SELECT pid,tf FROM postings WHERE term=?", (term,)) if pid in all_ids]
        idf = math.log(1 + (eligible - len(posting) + 0.5) / (len(posting) + 0.5))
        for pid, tf in posting:
            evidence[pid] += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * length[pid] / avg))
            hits[pid].append(term)
    # Aliases are navigational matches and confer no content evidence.
    navigation = {}
    for path, r in docs.items():
        names = [str(x) for x in [r["doc_id"], path, *r["aliases"], r["metadata"].get("title", ""), r["hints"].get("title", "")] if x]
        for phrase in queries:
            if any(fold(phrase) == fold(n) or (len(n) >= 3 and fold(n) in fold(phrase)) for n in names):
                navigation[path] = phrase
    phrases = [fold(s) for s in queries if s.strip()]
    ranking = []
    for pid, p in all_ids.items():
        text = fold(p["text"])
        exact = [phrase for phrase in phrases if phrase in text]
        if not exact and pid not in evidence:
            continue
        r = docs[p["path"]]
        score = (evidence[pid] + 4 * len(exact) + (2 if p["path"] in navigation else 0))
        if q.get("prefer_current", True):
            score *= {"current": 1.2, "draft": .9, "historical": .8, "withdrawn": .6}.get(r["state"], 1)
        ranking.append((round(score, 6), r, p, hits[pid], exact))
    ranking.sort(key=lambda tup: (q.get("prefer_current", True) and tup[1]["state"] in {"historical", "withdrawn"},
                                  -tup[0], priority(tup[1]), tup[2]["pid"]))
    selected, extra, seen, used = [], [], set(), set()
    for score, r, p, words, exact in ranking:
        key = (r["sha256"], p["pid"].split(".")[1])
        if key in seen and not q.get("keep_copies"):
            continue
        seen.add(key)
        item = dict(p, doc_id=r["doc_id"], score=score, terms=words, phrases=exact)
        if r["sha256"] in used and q.get("diverse", True):
            extra.append(item)
        else:
            selected.append(item)
        used.add(r["sha256"])
    ranked = selected + extra
    # Without changing top-k or scope, surface the first row and related matching rows.
    # A header and a measurement are often stored as distinct passages.
    table_rows = {}
    shown = {h["pid"] for h in ranked[:k]}
    def table(p):
        return p["path"], p["loc"].get("sheet_xml")
    for h in ranked[:k]:
        if "row" in h["loc"]:
            table_rows.setdefault(table(h), 0)
    nearby = []
    if table_rows:
        for h in list(p for p in all_ids.values() if str(p["loc"].get("row")) == "1") + ranked[k:]:
            key = table(h)
            if key not in table_rows or table_rows[key] >= 3 or h["pid"] in shown or "row" not in h["loc"]:
                continue
            nearby.append(dict(h, doc_id=docs[h["path"]]["doc_id"]))
            shown.add(h["pid"])
            table_rows[key] += 1
            if len(nearby) >= 12:
                break
    extra = {"exact_lookup": exact_lookup(q, rows, root)} if ("exact_alias" in q or "exact_body" in q) else {}
    return {**extra, "question": q, "scope": sorted(docs), "passages_examined": eligible, "index_terms": vocabulary,
            "table_context": nearby,
            "management_context": management_context(docs, all_ids, ranked[:k], shown),
            "alias_or_title_matches": navigation, "hits_before_dedup": len(ranking), "distinct_hits": len(ranked),
            "hits": ranked[:k], "truncated": len(ranked) > k}


def match_register(rows, rules):
    """Resolve offline registry paths without inferring identity from a name or a substring."""
    by_path = {r["path"]: r for r in rows}
    config = rules.get("files", {})
    ledger, actions, unresolved = [], [], []
    registered, available = defaultdict(list), defaultdict(list)
    def remember(row, path, f):
        row.setdefault("registrations", []).append(dict(path=path, aliases=f.get("aliases", []), family=f.get("family"),
                                                        supersedes=f.get("supersedes", [])))
        row["registered_aliases"] = list(f.get("aliases", [])) if len(row["registrations"]) == 1 else None
    for path, f in config.items():
        if f.get("sha256"):
            registered[f["sha256"].lower()].append(path)
        elif f.get("registry_entry") and by_path.get(path, {}).get("status") == "ok":
            remember(by_path[path], path, f)
    for r in rows:
        if r.get("read") and r["status"] in ("ok", "unsupported", "no_text") and r.get("role") == "document":
            available[r["sha256"]].append(r)
    for digest, paths in registered.items():
        identifiers = {(key, str(config[p][key])) for p in paths for key in ("id", "family", "state", "version") if key in config[p]}
        ambiguous = any(sum(k == key for k, _ in identifiers) > 1 for key in ("id", "family", "state", "version"))
        for p in paths:
            f, expected = config[p], by_path[p]
            expected["registered"] = {k: f[k] for k in ("id", "sha256", "family", "version", "state", "aliases", "basis", "metadata") if k in f}
            candidates = sorted(available[digest], key=lambda r: (r["path"] != p, not r["passages"] if "passages" in r else True, priority(r)))
            event = dict(registered_path=p, sha256=digest, path_status=expected.get("path_status", expected["status"]),
                         candidates=[r["path"] for r in candidates], selected=None)
            if expected.get("displaced_for"):
                event.update(found_instead=expected["displaced_for"], actual_sha256=expected["sha256"])
            ledger.append(event)
            def stop(reason):
                event["decision"] = reason
                unresolved.append({"path": p, "problem": reason})
                for candidate in candidates:
                    candidate["unresolved_registration"] = reason
            if f.get("role", "document") != "document" or expected["status"] in ("denied", "link"):
                event["decision"] = "policy_excluded"
                continue
            if expected["status"] not in ("missing", "expected_hash_mismatch", "ok", "unsupported", "no_text"):
                stop("check_original_before_recovery")
                continue
            if ambiguous:
                stop("conflicting_registrations")
                continue
            conflicts = []
            for row in candidates:
                current = config.get(row.get("displaced_for", row["path"]), {})
                if any(f[k] != current[k] for k in ("id", "family", "state", "version") if k in f and k in current):
                    conflicts.append(row["path"])
            if conflicts:
                event["incompatible"] = conflicts
            preferred = f.get("preferred_source")
            if conflicts and not preferred:
                stop("conflicting_candidate_metadata")
                continue
            valid = [r for r in candidates if r["path"] not in conflicts]
            choices = [r for r in valid if not preferred or r["path"] == preferred]
            if not choices:
                stop("no_eligible_hash_match")
                continue
            selected = choices[0]
            event.update(selected=selected["path"], decision="original" if selected["path"] == p else "verified_copy")
            expected["matched_path"] = selected["path"]
            for row in valid:
                for key in ("id", "family", "state", "version", "basis"):
                    if key in f:
                        row[{"id": "doc_id", "basis": "authority"}.get(key, key)] = f[key]
                if "family" not in f and "family" not in config.get(row.get("displaced_for", row["path"]), {}):
                    row["family"] = f.get("id", p)
                row["metadata"] = {**f.get("metadata", {}), **row["metadata"]}
                check = row.get("doi_check")
                expected_doi = canonical(f.get("metadata", {}).get("doi"))
                if check and expected_doi and expected_doi not in check["labels"]:
                    check.update(status="review", registered=expected_doi)
                    row["hints"].pop("doi", None)
                row["aliases"] = list(dict.fromkeys(row["aliases"] + f.get("aliases", []) + [p]))
                row.setdefault("registry_paths", []).append(p)
                if row is selected:
                    remember(row, p, f)
                    row.setdefault("resolved_paths", []).append(p)
                    row["supersedes"] = list(dict.fromkeys(row["supersedes"] + f.get("supersedes", [])))
                    if not any(c.get("canonical") for c in valid) or preferred:
                        row["canonical"] = True
            if f.get("restore_to"):
                actions.append({"from": selected["path"], "to": f["restore_to"], "sha256": digest,
                                "registered_path": p})
    return ledger, actions, unresolved
