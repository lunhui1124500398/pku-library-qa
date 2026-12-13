"""Offline exercises for passage coordinates and ordering selected editions."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from library import Library


def setup(root):
    src = root / "input"
    src.mkdir(parents=True)
    (src / "case.json").write_text('{"case_id":"teaching"}', encoding="utf8")
    return src


def check_quotes(root):
    src = setup(root)
    mark = "gate open"
    line = "  " + "杉" * 1395 + mark + " / " + "松" * 35 + "gate closed"
    raw = "Short log.\r\n\r\n" + line + "\r\n\r\nNo delay.\rFinal line."
    table = 'label,note\r\nhall,"start\u2028x\r\n' + "石" * 1430 + ' stop"\r\n'
    texts = {"log.txt": raw, "log.csv": table}
    p = Library(src, root / "work", root / "out")
    for path, text in texts.items():
        blob = text.encode("utf-8-sig")
        (src / path).write_bytes(blob)
        p.register([dict(path=path, id=path, sha256=sha256(blob).hexdigest())])
    cases = [
        ("tail", "log.txt", 3, 3, "gate closed", 1, False),
        ("split", "log.txt", 3, 3, mark, 2, False),
        ("blank", "log.txt", 3, 5, "gate closed\r\n\r\nNo delay.", 2, True),
        ("inner", "log.txt", 5, 6, "delay.\rFinal", 1, False),
        ("csv", "log.csv", 3, 3, " stop", 1, False),
    ]
    for qid, path, first, last, quote, _, _ in cases:
        p.ask([{"id": qid, "text": "Which passage records the observation?"}])
        p.claim(qid, quote, {"path": path, "line": first, "end_line": last, "quote": quote})
    p.build()
    p.finish(status="complete", answers=p.replies())
    try:
        p.replies(citations={"pid": "pid", "quote": "quote"})
    except ValueError as exc:
        assert "multi-part citation" in str(exc)
    else:
        raise AssertionError("cross-passage quote exported with one passage ID")
    result = json.loads((p.out / "result.json").read_text(encoding="utf8"))
    for qid, path, _, _, quote, count, blank in cases:
        evidence = result["answers"][qid]["evidence"][0]
        a, b = evidence["source_span"]
        assert texts[path][a:b] == quote == evidence["quote"]
        pieces = evidence["passage_spans"]
        ids = [s["pid"] for s in pieces]
        assert len(ids) == count and len(set(ids)) == count and evidence["overlapping_pids"] == ids
        gaps = evidence["source_only_spans"]
        assert bool(gaps) == blank
        assert evidence["pid"] == (ids[0] if count == 1 and not gaps else None)
        show = [sys.executable, "-B", str(Path(__file__).with_name("run.py")), *p.args, "--show", *ids]
        data = subprocess.check_output(show, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        shown = [json.loads(s) for s in data.decode("utf8").split("\n") if s.strip()]
        segments = []
        for part, item in zip(shown, pieces):
            left, right = item["source_span"]
            excerpt = part["text"][slice(*item["passage_span"])]
            assert part["pid"] == item["pid"] and part["path"] == path
            assert excerpt == texts[path][left:right]
            segments.append((left, right, excerpt))
        for left, right in gaps:
            text = texts[path][left:right]
            assert text.isspace()
            segments.append((left, right, text))
        cursor = a
        for left, right, text in sorted(segments):
            assert cursor == left
            cursor = right
        assert cursor == b and "".join(t for _, _, t in sorted(segments)) == quote
    return len(cases)


def check_order(root, predecessors, included, expected, *, families=None, deny=()):
    src = setup(root)
    p = Library(src, root / "work", root / "out", deny=[f"{key}.txt" for key in deny])
    for key, old in predecessors.items():
        path = f"{key}.txt"
        blob = f"Register entry {key}.".encode()
        (src / path).write_bytes(blob)
        p.register([dict(path=path, id=key, aliases=["route"] if key in included else [],
                         supersedes=[f"{k}.txt" for k in old], sha256=sha256(blob).hexdigest(),
                         family=(families or {}).get(key, "walk"), basis="teaching register")])
    for direction in ("oldest", "newest"):
        p.alias(direction, "route", direction)
    p.build()
    if expected is None:
        for query in p.rows("queries"):
            record = query["exact_lookup"]
            assert record["doc_ids"] is None and record["problem"] == "nonlinear_or_incomplete_chain"
        try:
            p.rows("lookups")
        except ValueError as exc:
            assert "nonlinear_or_incomplete_chain" in str(exc)
        else:
            raise AssertionError("unverified order exported")
    else:
        rows = p.rows("lookups", ids="doc_ids")
        assert [r["ids"] for r in rows] == [expected, expected[::-1]]
        p.finish(status="complete", searches=rows)


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        quote_count = check_quotes(root / "quotes")
        chain = {"K": [], "A": ["K"], "T": ["A"], "N": ["T"]}
        check_order(root / "suffix", chain, ["T", "N"], ["T", "N"])
        check_order(root / "intermediate", chain, ["K", "N"], ["K", "N"])
        check_order(root / "fork", dict(chain, Z=["A"]), ["T", "N"], None)
        check_order(root / "unresolved", dict(chain, K=["U"]), ["T", "N"], None)
        check_order(root / "unrelated", dict(chain, N=[]), ["A", "N"], None)
        check_order(root / "merge", dict(chain, N=["K", "T"]), ["K", "N"], None)
        check_order(root / "cycle", dict(chain, K=["N"]), ["T", "N"], None)
        check_order(root / "family", chain, ["K", "N"], None, families={"T": "other"})
        check_order(root / "access", chain, ["K", "N"], None, deny=["A"])
    print(f"Reassembled {quote_count} exact quotations. Verified both directions on two partial chains "
          "and refused seven unsupported orders in both directions.")
