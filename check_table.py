"""Small offline exercise. Keep one hit, recover a related row and test the arithmetic."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from library import Library


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def exercise(tmp):
    source, work, out = (tmp / x for x in ("input", "work", "output"))
    (source / "records").mkdir(parents=True)
    data = b"site,dry,wet,unit\nBay,18.45,17.12,C\nHill,11.91,10.91,C\n"
    (source / "records/copy.csv").write_bytes(data)
    (source / "notes.txt").write_text("Use dry minus wet.\n", encoding="utf8")
    case = {"case_id":"example", "questions":{"contrast":"Bay dry wet unit"}}
    (source / "case.json").write_text(json.dumps(case), encoding="utf8")
    p = Library(source, work, out, context=["notes.txt"])
    p.register([{"id":"A", "path":"original.csv", "sha256":sha256(data).hexdigest()}], prefix="records")
    p.ask(p.case["questions"], id="id", text="text", roles=["document","context"], k=1)
    p.claim("contrast", "Bay cooled by 1.33 °C.", ("A",1,2), {"path":"notes.txt","line":1},
            calculation=["18.45","-","17.12","1.33"])
    p.build()
    question = p.tables["queries"][0]
    assert len(question["hits"]) == 1 and question["truncated"]
    assert question["hits"][0]["loc"].get("row") == 1
    assert any("Bay,18.45,17.12" in r["text"] for r in question["table_context"])
    target = p.export("index.jsonl", "docs", path="@relative:records", text="@text")
    assert read(out / target)["path"] == "copy.csv"
    p.finish(status="complete", answers=p.rows("answers"), index=target)
    assert read(out / "kb/check.json")["passed"]
    claim = p.draft["contrast"][0]
    for expected, replacement in [
        ("arithmetic mismatch", ["18.45","-","17.12","1.43"]),
        ("operands", ["18.55","-","17.12","1.43"]),
    ]:
        claim.update(text="Bay cooled by 1.43 °C.", calculation=replacement)
        p.build()
        assert expected in read(out / "kb/evidence.json")["errors"][0]["error"]
    del claim["calculation"]
    p.build()
    assert any("1.43" in r.get("values",[]) for r in read(out / "kb/evidence.json")["review"])
    print("Table context and verified copy passed. Flagged incorrect difference, absent input and unsupported number.")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        exercise(Path(tmp))
