"""Post-hoc retrieval coverage of linked passages, using only an existing case in memory."""
from collections import Counter
from retrieval import tokens


def _references(answer, eligible, identity, docs):
    grouped, invalid = {}, 0
    for n, claim in enumerate(answer.get("claims", []), 1):
        for source in claim["sources"]:
            use = source.get("use")
            if use not in ("support", "against"):
                continue
            ids = source.get("overlapping_pids") or [source.get("pid")]
            # Line citations can cross multiple paragraphs. A short subquote may instead
            # occur in just one of several chunks split from the same long line.
            if "passage_spans" not in source and len(ids) > 1 and source.get("quote"):
                exact = [i for i in ids if i in eligible and source["quote"] in eligible[i]["text"]]
                if len(exact) == 1:
                    ids = exact
            for pid in ids:
                p = eligible.get(pid)
                if not p or source.get("path", p["path"]) != p["path"] or source.get("sha256", identity[pid][0]) != identity[pid][0]:
                    invalid += 1
                    continue
                ref = grouped.setdefault(identity[pid], {"pid": pid, "path": p["path"],
                                         "doc_id": docs[p["path"]].get("doc_id"), "uses": [], "claims": []})
                if use not in ref["uses"]:
                    ref["uses"].append(use)
                if n not in ref["claims"]:
                    ref["claims"].append(n)
    return grouped, invalid


def _ranks(pairs, identity, k, keep_copies):
    ranks, slots = {}, 0
    for pid, score in pairs:
        key = identity[pid]
        if key in ranks and not keep_copies:
            continue
        slots += 1
        ranks.setdefault(key, {"rank": slots, "pid": pid, "score": score})
        if slots >= k:
            break
    return ranks, slots


def diagnose(rows, parts, searches, linked):
    """Count each question and content/position pair once. No reads, ranking feedback or changes."""
    docs = {r["path"]: r for r in rows if r.get("sha256") and r.get("read", True) and r.get("status", "ok") == "ok"}
    identity = {p["pid"]: (docs[p["path"]]["sha256"], p["pid"].rsplit(".", 1)[-1])
                for p in parts if p["path"] in docs}
    answers = {a["id"]: a for a in linked["answers"]}
    errors = {e.get("id") for e in linked.get("errors", [])}
    details, frequencies = [], {}
    metrics = ("references", "tf_hits", "current_hits", "tf_misses", "current_misses",
               "context_only", "management_only", "manual_review", "both", "tf_only", "current_only", "neither")
    totals = dict.fromkeys(metrics, 0)
    evaluated = 0
    for search in searches:
        q = search["question"]
        qid, k = q["id"], q.get("k", 8)
        scope = set(search["scope"])
        eligible = {p["pid"]: p for p in parts if p["pid"] in identity and p["path"] in scope}
        answer = answers.get(qid, {})
        refs, invalid = _references(answer, eligible, identity, docs)
        item = {"id": qid, "k": k, "eligible": len(eligible), "invalid_links": invalid,
                "link_errors": qid in errors, "reference_passages": list(refs.values())}
        details.append(item)
        if not refs:
            item["skipped"] = "lookup_only" if answer.get("lookup_only") else "no_valid_reference"
            continue
        evaluated += 1
        terms = set(search["index_terms"])
        ranked = []
        for pid, p in eligible.items():
            if pid not in frequencies:
                frequencies[pid] = Counter(tokens(p["text"]))
            score = sum(frequencies[pid][word] for word in terms)
            if score:
                ranked.append((pid, score))
        ranked.sort(key=lambda pair: (-pair[1], eligible[pair[0]]["path"], pair[0]))
        tf, item["tf_slots"] = _ranks(ranked, identity, k, q.get("keep_copies", False))
        # These are the actual returned positions. Do not refill or reshuffle them.
        shown = [(h["pid"], h.get("score")) for h in search["hits"][:k]]
        if any(pid not in eligible for pid, _ in shown):
            raise ValueError(f"{qid}: hit is outside the recorded scope")
        current, item["current_slots"] = _ranks(shown, identity, k, True)
        extra = {identity[h["pid"]] for h in search.get("table_context", []) if h["pid"] in eligible}
        notes = {identity[h["pid"]] for h in search.get("management_context", []) if h["pid"] in eligible}
        counts = dict.fromkeys(metrics, 0)
        item["check_pids"] = []
        for key, ref in refs.items():
            a, b = key in tf, key in current
            counts["references"] += 1
            counts["tf_hits"] += a
            counts["current_hits"] += b
            counts["tf_misses"] += not a
            counts["current_misses"] += not b
            counts["both" if a and b else "tf_only" if a else "current_only" if b else "neither"] += 1
            ref.update(tf=tf.get(key), current=current.get(key))
            if not b:
                if key in extra:
                    ref["table_context"] = True
                    counts["context_only"] += 1
                elif key in notes:
                    ref["management_only"] = True
                    counts["management_only"] += 1
                else:
                    item["check_pids"].append(ref["pid"])
                    counts["manual_review"] += 1
        item["counts"] = counts
        for name in metrics:
            totals[name] += counts[name]
    totals.update(questions=len(details), evaluated=evaluated, skipped=len(details)-evaluated)
    return {
        "method": {
            "scope": "事后回查已引用段落。证据由本次回答选取，不能用作独立金标准、官方增益或答案正确性判断。",
            "unit": "逐问题仅统计已回链的 support 和 against。按原件 SHA-256 与段序去重，跨段引文计入相关段。无有效参照则跳过。",
            "tf": "沿用 hits.json 的 scope、index_terms、分段与 k。只排词频和大于零的段，按总频次降序，再按路径和 pid 升序。keep_copies 控制副本是否占用候选名额。",
            "current": "按 hits 原顺序。排名从 1 起，null 表示未进前 k。未命中段依次归入表格补看 context_only、管理记录补看 management_only、仍需人工补查 check_pids，补看不计排名。",
            "replay": "diagnose(inventory['files'], passages, hits, evidence)"},
        "totals": totals, "questions": details}
