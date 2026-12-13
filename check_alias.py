"""Distinguish an alias from a mention in the body, then challenge delivery and order."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from library import Library


def exercise(root):
    src, work, out = [root / d for d in ("input", "work", "output")]
    src.mkdir()
    (src / "case.json").write_text('{"case_id":"observations"}', encoding="utf8")
    entries = []
    def add(key, words, aliases, older=(), path=None):
        content = words.encode("utf8")
        (src / (path or key+".txt")).write_bytes(content)
        entries.append(dict(id=key, path=key+".txt", aliases=aliases, supersedes=list(older),
                            family="logs" if key in ("B","C") else key, basis="exercise register",
                            sha256=sha256(content).hexdigest(), version=key))
    add("A", "Blue notebook is listed elsewhere.", ["reference"])
    add("B", "Winter observations.", ["Blue notebook", "station"], path="moved.txt")
    add("C", "Summer observations.", ["station"], ("B.txt",))
    add("D", "Do not use this item.", ["Blue notebook"])
    p = Library(src, work, out, deny=["D.txt"])
    p.register(entries)
    p.alias("q", "Blue notebook")
    p.alias("h", "station", "newest")
    p.alias("r", "station", "oldest")
    p.alias("p", "B.txt")
    p.alias("x", "station", paths=["C.txt"])
    p.literal("body", "Blue notebook")
    p.literal("fragment", "Winter observations have ended")
    p.literal("none", "station")
    p.build()
    lookups = p.rows("lookups", id="id", mode="mode", ids="doc_ids")
    assert [r["ids"] for r in lookups] == [["B"],["C","B"],["B","C"],[],["C"],["A"],[],[]]
    assert next(r for r in p.rows("docs") if r["doc_id"]=="B")["registered_aliases"] == entries[1]["aliases"]
    body = p.rows("queries")[0]["hits"]
    assert [h["doc_id"] for h in body] == ["A"]
    assert [h["doc_id"] for h in p.rows("queries")[6]["hits"]] and not lookups[6]["ids"]
    # A shared baseline, taking all distinct document IDs from the same top passages.
    baseline = [list(dict.fromkeys(h["doc_id"] for h in query["hits"])) for query in p.rows("queries")]
    expected = [["B"],["C","B"],["B","C"],[],["C"],["A"],[],[]]
    print("Ordered ID lists correct (all eight requests):",
          sum(x==y for x,y in zip(baseline,expected)), "by passage rank;",
          sum(x["ids"]==y for x,y in zip(lookups,expected)), "by declared field and order")
    p.finish(status="complete", searches=lookups)
    original = (out / "result.json").read_bytes()
    for i, wrong in ((0, ["A"]), (1, ["B","C"]), (5, ["B"])):
        view = p.rows("lookups", id="id", mode="mode", ids="doc_ids")
        view[i]["ids"][:] = wrong
        try:
            p.finish(status="complete", searches=view)
        except ValueError as exc:
            assert "lookups changed" in str(exc)
        else:
            raise AssertionError("incorrect projection accepted")
        assert (out / "result.json").read_bytes() == original
    for predecessors in ([], ["A.txt"], ["B.txt","A.txt"], ["C.txt"]):
        new = Library(src, work, out, deny=["D.txt"])
        new.register([dict(e, supersedes=predecessors) if e["id"]=="C" else e for e in entries])
        new.alias("h", "station", "newest")
        new.build()
        assert new.rows("queries")[0]["exact_lookup"]["problem"]
        try:
            new.rows("lookups")
        except ValueError as exc:
            assert "nonlinear_or_incomplete_chain" in str(exc)
        else:
            raise AssertionError("unsubstantiated order accepted")


if __name__ == "__main__":
    with TemporaryDirectory() as d:
        exercise(Path(d))
    print("Literal name recovered. Body distractor, three corrupt deliveries and four invalid chains detected.")
