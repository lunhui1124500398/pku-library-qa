"""Swap two editions on disk, preserving the register, and compare actual deliveries."""
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from library import Library


def trial(root,swap):
    src,work,out = [root / p for p in ("input","work","output")]
    src.mkdir(parents=True)
    case = {"case_id":"sample", "questions":{"depth":"What depth is listed on the latest record?"}}
    (src / "case.json").write_text(json.dumps(case), encoding="utf8")
    note = "The revised field sheet replaces the preliminary sheet. Retain both."
    (src / "revision.txt").write_text(note, encoding="utf8")
    files = ["preliminary.txt","revised.txt"]
    records = [b"Stage depth 21 cm.\n", b"Stage depth 31 cm.\n"]
    for path, data in zip(files, reversed(records) if swap else records):
        (src / path).write_bytes(data)
    p = Library(src, work, out, context=["revision.txt"])
    p.register([dict(id=f"S{i}", path=name, family="station", version=str(i),
                     supersedes=[] if not i else [files[0]], state="current" if i else "historical",
                     basis={"path":"revision.txt","line":1}, sha256=sha256(data).hexdigest(), restore_to=name)
                for i,(name,data) in enumerate(zip(files,records))])
    p.ask(case["questions"], registered_only=True)
    p.claim("depth","The revised sheet records 31 cm.",("S1",1))
    p.build()
    replies = p.replies(citations={"file":"doc_id","edition":"version","line":"line","quote":"quote"})
    p.finish(status="complete", replies=replies)
    assert replies["depth"]["evidence"]==[dict(file="S1",edition="1",line=1,quote="Stage depth 31 cm.")]
    for path,data in zip(files,records):
        assert (out / "recovered" / path).read_bytes()==data
    assert p.rows("sources")[0]["path"]==files[0 if swap else 1]
    assert all((src / name).read_bytes()==data for name,data in zip(files,reversed(records) if swap else records))
    if swap:
        assert all(event["path_status"]=="expected_hash_mismatch" for event in p.rows("register"))
        replies["depth"]["evidence"][0]["quote"]="Stage depth 21 cm."
        try:
            p.finish(status="complete", replies=replies)
        except ValueError as exc:
            assert "replies changed" in str(exc)
            delivered = json.loads((out / "result.json").read_text(encoding="utf8"))
            assert delivered["replies"]["depth"]["evidence"][0]["quote"]=="Stage depth 31 cm."
        else:
            raise AssertionError("changed citation accepted")
    return p.rows("sources")[0]["sha256"]


if __name__=="__main__":
    with TemporaryDirectory() as d, redirect_stdout(StringIO()):
        direct = trial(Path(d)/"direct",False)
        moved = trial(Path(d)/"swapped",True)
        assert direct == moved
    print("Two records restored in both layouts. Same current source digest. Changed final citation rejected.")
