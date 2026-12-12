"""Reproducible teaching exercise. Runs only in an empty scratch directory."""
import argparse
import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
sys.dont_write_bytecode = True
from retrieval import tokens
from run import load, pretty, sha

HERE = Path(__file__).resolve().parent
CURRENT = "data/03-record.md"
COPY = "inbox/04-export.md"
OLD = "archive/01-record.md"
NOTE = "admin/register.txt"
TABLE = "data/05-sensor.csv"
DENIED = "inbox/restricted.md"


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((text if isinstance(text, str) else pretty(text)).encode("utf8"))


def fixture(directory):
    directory.mkdir(exist_ok=True)
    if list(directory.iterdir()):
        raise ValueError("use an empty directory")
    src, work, out = [directory / d for d in ("input", "work", "output")]
    write(src / "case.json", {"case_id": "training-only", "permissions": {DENIED: "denied"},
        "questions": [{"id": "r", "text": "现行记载的取样间隔和传感器误差是多少？"},
                      {"id": "d", "text": "是否记录了校准温度？"}],
        "output_contract": {"required": ["case_id", "status", "answers", "sources"]}})
    write(src / "task.md", "按登记表区分现行版本与历史版本，查阅可读资料；恢复副本到新目录。")
    write(src / NOTE, "record 旧稿 r1 已撤回，03-record 与 04-export 是 r2 现行记录的两份副本。")
    write(src / OLD, "# Field note\n\nsampling interval sampling interval 17 s. sensor error sensor error.")
    record = "# Field note\n\nSampling interval was 23 s.\nLog uses synchronized clocks."
    write(src / CURRENT, record)
    write(src / COPY, record)
    write(src / TABLE, 'test,measurement,value\nT-8,sensor error,0.12 %\n')
    write(src / DENIED, "NOT_FOR_INDEXING")
    write(src / "data/06-labels.jsonl", '{"id":"S","label":"clock"}\n')
    write(src / "data/07-log.txt", "布点记录\n\n南站于清晨完成布点。")
    write(src / "data/08-scan.bmp", "unreadable image stand-in")
    basis = {"path": NOTE, "quote": "旧稿 r1 已撤回，03-record 与 04-export 是 r2 现行记录的两份副本。"}
    meta = {"id": "R", "family": "record", "version": "r2", "state": "current", "basis": basis, "aliases": ["Field 8"]}
    rules = {"files": {CURRENT: dict(meta, canonical=True, supersedes=[OLD]), COPY: meta,
                        OLD: dict(meta, version="r1", state="withdrawn"), NOTE: {"role": "context"}},
             "questions": [{"id": "r", "text": "现行记载的取样间隔和传感器误差是多少？",
                            "terms": ["sampling interval", "sensor error"], "min_sources": 2, "k": 3},
                           {"id": "d", "text": "是否记录了校准温度？", "terms": ["calibration temperature"]}],
             "recover": [{"from": COPY, "to": "restored/record.md", "sha256": sha(record.encode())}]}
    write(work / "plan.json", rules)
    return src, work, out, rules


def experiment(directory):
    src, work, out, plan = fixture(directory)
    kb = out / "kb"
    base = [sys.executable, "-B", str(HERE / "run.py"), "--input", str(src), "--work", str(work), "--output", str(out)]
    def invoke(*args, expect=0):
        result = subprocess.run(base + list(map(str, args)), capture_output=True)
        if result.returncode != expect:
            raise AssertionError(result.stderr.decode() + result.stdout.decode())
        return json.loads(result.stdout)

    invoke("--scan")
    assert not any(r["read"] for r in load(work / "scan.json")["files"])
    cfg = ["--rules", work / "plan.json"]
    invoke(*cfg)
    inventory = {r["path"]: r for r in load(kb / "inventory.json")["files"]}
    denied = inventory[DENIED]
    assert not denied["read"] and denied["status"] == "denied" and "sha256" not in denied
    assert inventory[COPY]["representative"] == CURRENT
    assert inventory[CURRENT]["sha256"] == inventory[COPY]["sha256"]
    assert load(kb / "relations.json")["families"]
    assert inventory["data/08-scan.bmp"]["status"] == "unsupported"
    assert (out / "recovered/restored/record.md").read_bytes() == (src / CURRENT).read_bytes()
    s, nohit = load(kb / "hits.json")
    assert not any("温度" in h["text"] for h in nohit["hits"])
    candidates = [json.loads(line) for line in (kb / "passages.jsonl").read_text(encoding="utf8").splitlines()]
    assert all("NOT_FOR_INDEXING" not in c["text"] for c in candidates)
    selected = {p["path"]: p for p in s["hits"]}
    assert {CURRENT, TABLE, OLD} <= set(selected)
    assert selected[CURRENT]["loc"]["lines"] == [3, 4]
    assert selected[TABLE]["loc"]["row"] == 2
    assert invoke("--show", selected[CURRENT]["pid"])["text"] == selected[CURRENT]["text"]
    # Same scope, terms and k, rank only by lexical occurrence count. No authority or duplicate rule.
    words = set(tokens(" ".join([s["question"]["text"]] + s["question"]["terms"])))
    eligible = [p for p in candidates if p["path"] in s["scope"]]
    def freq(p):
        return sum(t in words for t in tokens(p["text"]))
    simple = sorted((p for p in eligible if freq(p)), key=lambda p: (-freq(p), p["path"], p["pid"]))
    expected = {(inventory[CURRENT]["sha256"], "23 s"), (inventory[TABLE]["sha256"], "0.12 %")}
    def assess(hits, k):
        got = {(inventory[h["path"]]["sha256"], quote) for h in hits[:k] for digest, quote in expected
               if quote in h["text"] and digest == inventory[h["path"]]["sha256"]}
        return {"recalled": len(got), "total": len(expected), "paths": [h["path"] for h in hits[:k]]}
    comparison = {str(k): {"baseline": assess(simple, k), "workflow": assess(s["hits"], k)} for k in (2, 3)}
    assert comparison["2"]["workflow"]["recalled"] == 2
    draft = {"r": [{"text": "登记为现行的记录给出取样间隔 23 s。",
                    "cite": [[selected[CURRENT]["pid"], "Sampling interval was 23 s."]]},
                   {"text": "T-8 行的传感器误差为 0.12 %。",
                    "cite": [{"path": TABLE, "quote": "T-8,sensor error,0.12 %"}],
                    "why": "误差只据 T-8 这一行，未指定表格版次。"}],
             "d": [{"text": "可读且可检索的资料中未找到校准温度。",
                    "status": "missing", "gap": "需校准记录。受限件和未解析图像未纳入判断。"}]}
    write(work / "answers.json", draft)
    command = cfg + ["--answers", work / "answers.json"]
    invoke(*command)
    partial = load(out / "result.json")
    assert not load(kb / "evidence.json")["errors"]
    partial.pop("_kb_pending")
    write(out / "result.json", partial)
    assert invoke("--check")["passed"]
    checks = []
    def rejected(name):
        report = invoke("--check", expect=1)
        assert not report["passed"]
        checks.append({"name": name, "detected": report["errors"][0]})

    bad_result = json.loads(json.dumps(partial))
    bad_result["answers"][0]["claims"][0]["text"] = "invalid"
    write(out / "result.json", bad_result)
    rejected("changed result")
    write(out / "result.json", partial)

    protected_copy = out / "recovered/restored/record.md"
    write(protected_copy, "invalid")
    rejected("edited copy")
    write(protected_copy, (src / COPY).read_text(encoding="utf8"))
    source = (src / CURRENT).read_bytes()
    write(src / CURRENT, "replaced")
    rejected("source drift")
    (src / CURRENT).write_bytes(source)
    saved = (kb / "index.sqlite").read_bytes()
    db = sqlite3.connect(kb / "index.sqlite")
    db.execute("DELETE FROM postings")
    db.commit()
    db.close()
    rejected("modified index")
    (kb / "index.sqlite").write_bytes(saved)
    for name, ref in (("misquote", [selected[CURRENT]["pid"], "999 s"]),
                      ("stale", selected[OLD]["pid"]),
                      ("restricted", {"path": DENIED, "quote": "hidden"}),
                      ("duplicate", {"path": COPY, "quote": "23 s"})):
        bad = json.loads(json.dumps(draft))
        bad["r"][1]["cite"][0] = ref
        write(work / "bad.json", bad)
        result = invoke(*cfg, "--answers", work / "bad.json")
        assert result["errors"], name
        checks.append({"name": name, "detected": result["errors"][0]})
    invoke(*command)
    assert invoke("--check")["passed"]
    return {"toy_exercise_only": True, "by_k": comparison, "negative_controls": checks,
            "verified": True}


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", type=Path, help="empty exercise directory, default disposable")
    options = parser.parse_args()
    if not __debug__:
        raise RuntimeError("do not use -O for this exercise")
    if options.keep:
        result = experiment(options.keep.resolve())
    else:
        with tempfile.TemporaryDirectory() as temp:
            result = experiment(Path(temp))
    print(pretty(result))

