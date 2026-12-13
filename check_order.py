"""A map cabinet handover. Test actual files and the difference between rebuild and coverage."""
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import json
from library import Library
from run import main


def exercise(root):
    src, work, out = (root / n for n in ("src", "work", "out"))
    src.mkdir()
    (src/"case.json").write_text(json.dumps({
        "case_id":"sheet-demo", "questions":{"A":"图例用了什么线？","B":"深度是否实测？"},
        "searches":[{"id":"C","text":"蓝格"},{"id":"D","text":"灰格"}],
        "output_contract":{"required":["case_id","status","index","answers","found","sources"],
                           "properties":{"status":{"enum":["complete","partial"]},
                                         "answers":{"type":"object"}}}}), encoding="utf8")
    pieces = [("draft","旧图例\n等深线为虚线。\n"), ("print","图例\n等深线为实线。\n"),
              ("notes","移交记录\n没有附测深原始表。\n")]
    registry = []
    for code, text in pieces:
        data = text.encode()
        (src/(code+".txt")).write_bytes(data)
        registry.append(dict(id=code, path="memo.txt" if code=="notes" else code+".txt",
                             version=code, sha256=sha256(data).hexdigest(),
                             family="sheets" if code!="notes" else code,
                             state="historical" if code=="draft" else "current",
                             aliases=["蓝格"] if code!="notes" else [],
                             supersedes=["draft.txt"] if code=="print" else [],
                             restore_to="note.txt" if code=="notes" else ""))
    (src/"reg.json").write_text(json.dumps(registry),encoding="utf8")
    p=Library(src,work,out,restore_root="copies")
    p.register("reg.json")
    for q in p.case["searches"]:
        p.alias(q["id"],q["text"],"newest")
    p.ask(p.case["questions"],id="id",text="text",registered_only=True)
    p.claim("A","现行图例为实线。",("print",2))
    p.claim("B","未见实测依据，需补测深原始表。",("notes",2),status="missing",
            why="已查两版图例和移交记录。",gap="请保管方提供有日期与测点的原始表。")
    p.build()
    args = dict(questions=list(p.case["questions"]),searches=[q["id"] for q in p.case["searches"]],
                documents=[r["id"] for r in registry],restored=["copies/note.txt"],
                files={"index":"sheets.jsonl","sources":"references.tsv"})
    p.expect(**args)
    index=p.export("sheets.jsonl","docs",code="doc_id",version="version",body="@text",actual="path",sha="sha256")
    sources=p.export("references.tsv","sources",qid="qid",code="doc_id",version="version",
                     file="path",line="line",quote="quote")
    payload=dict(status="complete",index=index,answers=p.replies(evidence=None),found=p.found(),sources=sources)
    p.finish(**payload)
    good=(out/"result.json").read_bytes()
    result=json.loads(good)
    assert result["found"]=={"C":["print","draft"],"D":[]}
    assert result["answers"]["B"]["status"]=="missing"
    assert (out/"copies/note.txt").read_bytes()==(src/"notes.txt").read_bytes()
    assert (out/sources).read_text(encoding="utf8").splitlines()[1].endswith("print.txt\t2\t等深线为实线。")
    rejected = []
    def reject(label, **fields):
        try:
            p.finish(**dict(payload,**fields))
        except ValueError as exc:
            rejected.append([label,str(exc)[:130]])
        else:
            raise AssertionError(label)
        assert (out/"result.json").read_bytes()==good
    for key, wrong in [("questions",["A","other"]),("searches",["D","C","extra"]),
                       ("documents",["print","notes"]),("restored",["copies/other.txt"])]:
        p.expect(**dict(args,**{key:wrong}))
        reject(key)
    p.expect(**args)
    reject("index path",index="stale.jsonl")
    reject("reply type",answers=[])
    reject("unmapped",answers={"A":result["answers"]["A"]})
    hits=p.found()
    hits["C"].reverse()
    reject("order",found=hits)
    answers=p.replies(evidence=None)
    answers["A"]["answer"]="虚线"
    reject("changed answer",answers=answers)
    assert not main(p.args+["--check"])
    backup=(out/sources).read_bytes()
    (out/sources).write_bytes(backup.replace(b"print.txt",b"draft.txt"))
    assert main(p.args+["--check"])==1
    (out/sources).write_bytes(backup)
    assert not main(p.args+["--check"])
    return rejected


if __name__=="__main__":
    with TemporaryDirectory() as base, redirect_stdout(StringIO()):
        problems=exercise(Path(base))
    print("Checked exact lookup including no match, supported and missing replies, real recovery and re-read.")
    print("Rejected before replacement:",len(problems),[r[0] for r in problems])
    print("Modified evidence table detected on replay. Reinstated copy passed.")
