"""Immutable input inventory, conservative access policy and traceable text extraction."""
import csv
from paper_identity import canonical, header, identify
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import unicodedata
import zipfile
from fnmatch import fnmatchcase
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree as ET

LIMIT = 80 * 1024 * 1024
TEXT = set("txt md markdown rst text csv tsv json jsonl ndjson yaml yml html htm xml tex log bib org ris rdf srt conf ini".split())
FIX = dict(denied="申请授权后在新范围重建", link="提供经授权的普通文件副本",
           empty="核对空目录、空文件或导出选项", no_text="取得可检索副本或经授权 OCR 后逐页复核",
           unsupported="导出为受支持格式并保留原件映射", oversized="分卷后重建并记录页码映射",
           missing="按清单找回原件并核对哈希", error="检查权限、依赖、编码或损坏后重建",
           expected_hash_mismatch="隔离该副本，重新取证并核对来源")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def compact(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fold(s):
    return " ".join(unicodedata.normalize("NFKC", s).casefold().split())


def rel(path):
    return str(path).replace("\\", "/").removeprefix("/input/").removeprefix("./").rstrip("/")


def matches(path, patterns):
    key = path.casefold()
    return any(key == rel(p).casefold() or fnmatchcase(key, rel(p).casefold()) for p in patterns)


def restricted(path, deny):
    parts = path.split("/")
    return any(matches("/".join(parts[:i]), deny) for i in range(1, len(parts) + 1))


def denied_patterns(case, rules):
    """Only explicit negative declarations. Do not try to infer read grants."""
    patterns = list(rules.get("deny", []))
    blocked = {"denied", "restricted", "private", "blocked", "forbidden", "no_access", "no-read", "无权限", "受限", "禁止读取", "不可读"}
    def walk(obj):
        if isinstance(obj, list):
            for item in obj:
                walk(item)
        if not isinstance(obj, dict):
            return
        if (any(obj.get(k) is False for k in ("readable", "can_read", "allowed", "accessible"))
                or any(str(obj.get(k, "")).lower() in blocked for k in ("permission", "permissions", "access", "access_level", "status"))):
            for k in ("path", "file", "file_path", "relative_path", "filename"):
                if isinstance(obj.get(k), str):
                    patterns.append(obj[k])
        for k, v in obj.items():
            if k in ("deny", "denylist", "restricted_files", "denied_paths", "excluded_paths", "forbidden_files"):
                if isinstance(v, list):
                    patterns.extend(p for p in v if isinstance(p, str))
            if k in ("access", "permissions", "acl") and isinstance(v, dict):
                patterns.extend(p for p, state in v.items() if state is False or str(state).lower() in blocked)
            walk(v)
    walk(case)
    for path, fields in rules.get("files", {}).items():
        if fields.get("role") == "deny":
            patterns.append(path)
        walk(dict(fields, path=path))
    return sorted(set(rel(p) for p in patterns if p))


def decode(blob):
    for marker, fmt in [(b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")]:
        if blob.startswith(marker):
            return blob.decode(fmt), fmt
    if b"\x00" in blob:
        raise ValueError("binary or UTF-16 without BOM")
    try:
        return blob.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return blob.decode("gb18030"), "gb18030"


def full_text(root, record, mode="@text"):
    """Decode a verified, authorized source. Never reconstruct physical lines from chunks."""
    if record.get("status") != "ok" or record.get("parser") not in ("plain", "delimited"):
        raise ValueError("raw text unavailable: " + record["path"])
    p = root
    for name in record["path"].split("/"):
        p /= name
        if p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction()):
            raise ValueError("source link: " + str(p))
    if root not in p.resolve().parents:
        raise ValueError("source outside library")
    blob = p.read_bytes()
    if sha(blob) != record["sha256"]:
        raise ValueError("source drift: " + record["path"])
    s, enc = decode(blob)
    if mode == "@text_bom" and enc in ("utf-8-sig", "utf-16"):
        return "\ufeff" + s
    if mode == "@text_lf":
        return s.replace("\r\n", "\n").replace("\r", "\n")
    return s


class HTMLText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.out, self.depth = [], 0

    def handle_starttag(self, tag, attrs):
        self.depth += int(tag in ("script", "style"))
        if tag in ("br", "p", "li", "div", "tr", "h1", "h2", "h3"):
            self.out.append("\n")

    def handle_endtag(self, tag):
        self.depth = max(0, self.depth - int(tag in ("script", "style")))

    def handle_data(self, data):
        if not self.depth:
            self.out.append(data)


def lines(s, base, key="lines"):
    """Group contiguous non-empty physical lines. Keep locations before trimming."""
    acc, start, length, heading = [], 0, 0, ""
    for number, raw in enumerate(s.splitlines() + [""], 1):
        line = raw.rstrip()
        title = re.match(r"^#{1,6}\s+(.+)", line)
        if acc and (not line or title or length + len(line) > 750):
            loc = dict(base, **{key: [start, number - 1]})
            if heading:
                loc["heading"] = heading
            yield loc, "\n".join(acc).strip()
            acc, length = [], 0
        if title:
            heading = title[1][:120]
        if line:
            if not acc:
                start = number
            acc.append(line)
            length += len(line)


def text_blocks(source, ext):
    """Yield exact slices of decoded text. Physical lines use CR, LF or CRLF."""
    stream = io.StringIO(source, newline="")
    if ext in ("csv", "tsv"):
        rows = csv.reader(stream, delimiter="," if ext == "csv" else "\t", strict=True)
        first, start = 1, 0
        for number, _ in enumerate(rows, 1):
            stop = stream.tell()
            end = start + len(source[start:stop].rstrip("\r\n"))
            yield {"row": number, "lines": [first, rows.line_num], "source_span": [start, end]}, source[start:end]
            first, start = rows.line_num + 1, stop
        return
    first, start, end, length = 0, 0, 0, 0
    heading = ""
    for number, raw in enumerate(stream, 1):
        offset = stream.tell() - len(raw)
        line = raw.rstrip("\r\n")
        if ext in ("jsonl", "ndjson"):
            yield {"lines": [number, number], "source_span": [offset, offset + len(line)]}, line
            continue
        content = line.rstrip()
        title = re.match(r"^#{1,6}\s+(.+)", content)
        if first and (not content or title or length + len(content) > 750):
            loc = {"lines": [first, number - 1], "source_span": [start, end]}
            if heading:
                loc["heading"] = heading
            yield loc, source[start:end]
            first, length = 0, 0
        if title:
            heading = title[1][:120]
        if content:
            if not first:
                first, start = number, offset
            end = offset + len(line)
            length += len(content)
    if first:
        loc = {"lines": [first, number], "source_span": [start, end]}
        if heading:
            loc["heading"] = heading
        yield loc, source[start:end]


def office(blob, ext, info):
    def tag(el):
        return el.tag.rsplit("}", 1)[-1]

    def texts(el):
        return "".join(x.text or "" for x in el.iter() if tag(x) == "t")

    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        if sum(f.file_size for f in z.infolist()) > LIMIT:
            raise ValueError("OOXML expands over size limit")

        def get(path):
            return ET.fromstring(z.read(path))

        paths = z.namelist()
        if ext == "docx":
            root = get("word/document.xml")
            for i, el in enumerate(root.findall(".//{*}p"), 1):
                yield {"paragraph": i}, texts(el)
        elif ext == "pptx":
            for name in sorted(paths):
                m = re.fullmatch(r"ppt/slides/slide(\d+)\.xml", name)
                if m:
                    for i, para in enumerate(get(name).findall(".//{*}p"), 1):
                        yield {"slide_xml": name, "paragraph": i}, texts(para)
        else:
            strings = [texts(x) for x in get("xl/sharedStrings.xml")] if "xl/sharedStrings.xml" in paths else []
            for name in sorted(paths):
                if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name):
                    for i, row in enumerate(get(name).findall(".//{*}row"), 1):
                        cells = []
                        for c in row.findall("{*}c"):
                            val = c.findtext("{*}v") or texts(c)
                            if c.get("t") == "s":
                                val = strings[int(val)]
                            if val:
                                cells.append(str(c.get("r", "?")) + "=" + val)
                        yield {"sheet_xml": name, "row": row.get("r", str(i))}, "\t".join(cells)


def extract(blob, ext, info):
    if ext == "pdf":
        if shutil.which("pdftotext"):
            cmd = ["pdftotext", "-layout", "-enc", "UTF-8", "-", "-"]
            proc = subprocess.run(cmd, input=blob, capture_output=True, timeout=40)
            info["parser"] = "pdftotext -layout -enc UTF-8"
            if proc.returncode:
                raise ValueError("pdftotext exit %d" % proc.returncode)
            pages = proc.stdout.decode("utf8").removesuffix("\f").split("\f")
        else:
            try:
                import pypdf
            except ImportError:
                raise ValueError("install pdftotext or pypdf")
            pages = [p.extract_text() or "" for p in pypdf.PdfReader(io.BytesIO(blob)).pages]
            info["parser"] = "pypdf " + pypdf.__version__
        info["pages"] = len(pages)
        info["blank_or_scan_pages"] = [i for i, p in enumerate(pages, 1) if not p.strip()]
        for i, page in enumerate(pages, 1):
            yield from lines(page, {"page": i}, "page_lines")
    elif ext in ("docx", "pptx", "xlsx"):
        info["parser"] = "OOXML text"
        yield from office(blob, ext, info)
    else:
        s, enc = decode(blob)
        info.update(parser="plain", encoding=enc)
        if ext in ("csv", "tsv"):
            info["parser"] = "delimited"
        if ext in ("html", "htm"):
            parser = HTMLText()
            parser.feed(s)
            info["parser"] = "HTML text"
            yield from lines("".join(parser.out), {}, "renderless_lines")
        else:
            yield from text_blocks(s, ext)


def hints(text, path):
    """Keep bibliographic strings as hints. Never promote filename matches to version authority."""
    h = {}
    text = header(text)
    identity = identify(text)
    if identity.get("status") == "unique_label":
        h["doi"] = next(iter(identity["labels"]))
    fields = {"title": "title|标题|题名", "author": "authors?|作者",
              "date": "year|date|年份|日期", "source": "source|来源", "version": "version|版本"}
    for k, pattern in fields.items():
        m = re.search(r"(?im)^[\s#*\-]*(?:" + pattern + r")[\s*]*[:：=]\s*(.+)$", text[:3000])
        if m:
            h[k] = m[1].strip()[:300]
    m = re.search(r"(?m)^#\s+(.+)", text[:1500])
    if m:
        h.setdefault("title", m[1].strip()[:300])
    m = re.search(r"(?i)(?:^|[\s._-])(?:v|rev|版本)\d+(?:\.\d+)*", Path(path).stem)
    if m:
        h["filename_version"] = m[0].strip("._ -")
    return h


def inventory(root, rules, deny, scan=False):
    rows, chunks = [], {}
    custom = rules.get("files", {})
    expected = set(rules.get("expected", [])) | set(custom)
    format_hints = {}
    forbidden_hashes = set()
    for p, meta in custom.items():
        if meta.get("sha256"):
            h = meta["sha256"].lower()
            format_hints.setdefault(h, set()).add(Path(p).suffix[1:].lower())
            if restricted(p, deny):
                forbidden_hashes.add(h)
    def visit(path, *, owner=None, slot=None):
        relpath = path.relative_to(root).as_posix()
        r = {"path": relpath, "kind": "unknown", "status": "error", "read": False}
        if slot is None:
            rows.append(r)
        else:
            rows[slot] = r
            r.update(displaced_for=owner, path_status="expected_hash_mismatch")
        try:
            if matches(relpath, deny):
                r["status"] = "denied"
                return
            st = path.lstat()
            r["mode"] = oct(stat.S_IMODE(st.st_mode))
            if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 1024:
                r.update(kind="link", status="link")
                return
            if stat.S_ISDIR(st.st_mode):
                if not st.st_mode & 0o444 or not os.access(path, os.R_OK | os.X_OK):
                    r.update(kind="dir", status="denied")
                    return
                children = sorted(path.iterdir())
                r.update(kind="dir", status="ok" if children else "empty")
                for f in children:
                    visit(f)
                return
            if not stat.S_ISREG(st.st_mode):
                r["status"] = "unsupported"
                return
            r.update(kind="file", bytes=st.st_size, format=path.suffix[1:].lower())
            opts = custom.get(owner or relpath, {})
            default_role = "control" if relpath in ("task.md", "case.json") else "document"
            r.update(role=opts.get("role", default_role), doc_id=opts.get("id", owner or relpath),
                     version=opts.get("version", "unknown"), state=opts.get("state", "unknown"),
                     aliases=opts.get("aliases", []), metadata=opts.get("metadata", {}),
                     family=opts.get("family", owner or relpath), authority=opts.get("basis"),
                     supersedes=opts.get("supersedes", []), canonical=opts.get("canonical", False))
            if not (st.st_mode & 0o444) or not os.access(path, os.R_OK):
                r["status"] = "denied"
                return
            if scan:
                r["status"] = "listed"
                return
            if st.st_size > LIMIT:
                r["status"] = "oversized"
                return
            blob = path.read_bytes()
            r.update(read=True, sha256=sha(blob))
            if r["sha256"] in forbidden_hashes:
                r.update(status="denied", policy="same hash as denied registration")
                return
            formats = TEXT | {"pdf", "docx", "xlsx", "pptx"}
            ext = r["format"]
            fallback = format_hints.get(r["sha256"], set()) & formats
            if (owner or ext not in formats) and len(fallback) == 1:
                ext = next(iter(fallback))
                r["parsed_as"] = ext
            if opts.get("sha256") and opts["sha256"].lower() != r["sha256"]:
                r["status"] = "expected_hash_mismatch"
            elif r["role"] == "control":
                r["status"] = "control"
            elif not blob:
                r["status"] = "empty"
            elif ext not in formats:
                r["status"] = "unsupported"
            else:
                parts = []
                for loc, txt in extract(blob, ext, r):
                    if not txt.strip():
                        continue
                    for offset in range(0, len(txt), 1400):
                        part = txt[offset:offset + 1400]
                        position = dict(loc, char_offset=offset) if len(txt) > 1400 else dict(loc)
                        if "source_span" in loc:
                            start = loc["source_span"][0] + offset
                            position["source_span"] = [start, start + len(part)]
                        parts.append((position, part))
                r.update(status="ok" if parts else "no_text", passages=len(parts))
                if parts:
                    first = "\n".join(t for loc, t in parts[:80] if loc.get("page", 1) == 1)
                    r["hints"] = hints(first, relpath)
                    check = identify(first)
                    if check:
                        r["doi_check"] = check
                        check["line_basis"] = "first extracted blocks, before bibliographic heading"
                        expected = canonical(r["metadata"].get("doi"))
                        if expected and expected not in check["labels"]:
                            check.update(status="review", registered=expected)
                            r["hints"].pop("doi", None)
                    r["text_hash"] = sha(fold(" ".join(t for _, t in parts)).encode())
                    chunks[relpath] = parts
        except PermissionError:
            r["status"] = "denied"
        except Exception as exc:
            r.update(status="error", error=type(exc).__name__ + ": " + str(exc)[:180])

    for item in sorted(root.iterdir()):
        visit(item)
    for path in sorted(expected - {r["path"] for r in rows}):
        ancestors = [row for row in rows if path.startswith(row["path"] + "/") and row["status"] in ("link", "denied", "error")]
        blocked = restricted(path, deny) or ancestors
        rows.append({"path": path, "status": "denied" if blocked else "missing", "kind": "unknown", "read": False})
    # A misplaced registered file can be the only copy of another document.
    # Wait for the complete permission scan. Re-read against the other record's
    # digest, parser and metadata only when the digest has one eligible owner.
    owners = {}
    status = {r["path"]:r["status"] for r in rows}
    for name, meta in custom.items():
        if meta.get("sha256"):
            owners.setdefault(meta["sha256"].lower(), []).append(name)
    for i, r in enumerate(rows):
        if r["status"] != "expected_hash_mismatch" or r["role"] != "document":
            continue
        candidates = owners.get(r["sha256"], [])
        if len(candidates) != 1:
            continue
        owner = candidates[0]
        if (owner in ("case.json","task.md") or custom[owner].get("role","document") != "document"
                or status[owner] not in ("ok","expected_hash_mismatch","missing","unsupported","no_text")):
            continue
        visit(root / r["path"], owner=owner, slot=i)
    for r in rows:
        if custom.get(r["path"], {}).get("registry_entry"):
            r["registry_entry"] = True
        if r["status"] in FIX:
            r["remedy"] = FIX[r["status"]]
    return rows, chunks
