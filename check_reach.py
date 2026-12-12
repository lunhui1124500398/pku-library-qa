"""Keep the primary hit and find its administrative record using a separate lookup."""
from pathlib import Path
from tempfile import TemporaryDirectory
from hashlib import sha256
import json
from library import Library


def exercise(root):
    src,work,out = [root / d for d in ("input","work","output")]
    src.mkdir()
    (src/"case.json").write_text(json.dumps({"case_id":"context-check"}),encoding="utf8")
    article = b"Rainfall totals were 19 mm.\n"
    (src/"record.txt").write_bytes(article)
    (src/"note.txt").write_bytes(b"R-67 is attached to the annual register.\n")
    (src/"different.txt").write_bytes(b"R-670 refers to a different report.\n")
    (src/"withheld.txt").write_bytes(b"R-67 unpublished note.\n")
    p = Library(src, work, out, deny=["withheld.txt"], context=["note.txt","different.txt","withheld.txt"])
    p.register([dict(id="R-67",path="record.txt",sha256=sha256(article).hexdigest())])
    p.ask([dict(id="a",text="Rainfall",k=1,roles=["document","context"]),
           dict(id="b",text="Rainfall",k=1,purpose="lookup")])
    p.claim("a","Rainfall totalled 19 mm.", ("R-67",1))
    p.claim("a","This record is attached to the annual register.", {"path":"note.txt","line":1})
    p.build()
    first, restricted = p.rows("queries")
    assert len(first["hits"])==1 and first["hits"][0]["path"]=="record.txt"
    assert [r["path"] for r in first["management_context"]]==["note.txt"]
    assert not restricted["management_context"]
    total = json.loads((p.kb/"reach.json").read_text(encoding="utf8"))["totals"]
    assert total["evaluated"]==total["skipped"]==1
    assert total["references"]==2 and total["current_hits"]==total["tf_hits"]==1
    assert total["management_only"]==1 and total["manual_review"]==0
    p.finish(status="complete", replies=p.replies(), searches=p.rows("hits"))
    print("1 primary hit plus 1 authorized administrative link. Different ID and restricted record absent.")


if __name__=="__main__":
    with TemporaryDirectory() as d:
        exercise(Path(d))
