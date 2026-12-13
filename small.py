"""Small, static, trusted-root collections. No recursive discovery or overwrites."""
import hashlib
import os
from pathlib import Path
import re
import stat


def _path(root, name, create=False):
    parts = name.split("/")
    if any(p in ("", ".", "..") or "\\" in p or ":" in p or "\0" in p for p in parts):
        raise ValueError("unsafe relative path")
    if os.name == "nt" and any(p.endswith((" ", ".")) or (
            os.path.isreserved(p) if hasattr(os.path, "isreserved") else Path(p).is_reserved()) for p in parts):
        raise ValueError("unsafe Windows name")
    if ".." in Path(root).parts:
        raise ValueError("use a direct root path")
    root = Path(root).absolute()
    path = root.joinpath(*parts)
    for item in [*reversed(path.parents), path]:
        try:
            mode = item.lstat()
        except FileNotFoundError:
            if item == path:
                return path
            if not create or root not in item.parents:
                raise
            item.mkdir()
            mode = item.lstat()
        kind = stat.S_ISREG if item == path else stat.S_ISDIR
        if not kind(mode.st_mode) or getattr(mode, "st_file_attributes", 0) & 0x400:
            raise ValueError("link or unexpected file type")
        if item == path and not mode.st_mode & 0o444:
            raise PermissionError(13, "no file read bits")
        if item != path and os.name == "posix" and not mode.st_mode & 0o111:
            raise PermissionError(13, "no directory search bits")
    return path


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _error(exc):
    return (exc.strerror or type(exc).__name__) if isinstance(exc, OSError) else str(exc)


def scan(root, names):
    """Read exactly the permitted relative names. Preserve failures in the returned mapping."""
    if isinstance(names, str):
        raise TypeError("pass a list of names")
    files = {}
    for name in dict.fromkeys(names):
        try:
            data = _path(root, name).read_bytes()
            files[name] = dict(status="ok", sha256=_sha(data), bytes=len(data))
        except (OSError, ValueError) as e:
            status = {FileNotFoundError: "missing", PermissionError: "denied", ValueError: "blocked"}
            files[name] = dict(status=status.get(type(e), "failed"), error=_error(e))
    return files


def find(files, sha):
    """Return all readable aliases, never a digest prefix or a filename guess."""
    if not isinstance(sha, str) or not re.fullmatch("[0-9A-Fa-f]{64}", sha):
        raise ValueError("full SHA-256 required")
    return [p for p, row in files.items() if row["status"] == "ok" and row["sha256"] == sha.lower()]


def _read(root, files, source):
    if files.get(source, {}).get("status") != "ok":
        raise ValueError("unlisted or unavailable source")
    raw = _path(root, source).read_bytes()
    if _sha(raw) != files[source]["sha256"]:
        raise ValueError("source changed")
    return raw


def restore(root, files, source, out, target, sha):
    """Require a source chosen by the caller and a full digest. Never replace an existing file."""
    log = dict(source=source, target=target, expected=sha, status="failed")
    try:
        src, dst = Path(root).absolute(), Path(out).absolute()
        if src == dst or src in dst.parents or dst in src.parents:
            raise ValueError("source and output roots must be disjoint")
        if source not in find(files, sha):
            raise ValueError("source not among digest matches")
        raw = _read(root, files, source)
        path = _path(out, target, create=True)
        try:
            with path.open("xb") as f:
                f.write(raw)
            status = "copied"
        except FileExistsError:
            status = "kept"
        actual = _sha(_path(out, target).read_bytes())
        log.update(sha256=actual, status=status if actual == sha.lower() else "conflict")
    except (OSError, ValueError) as e:
        log["error"] = _error(e)
    return log


def cite(root, files, source, text, line=None, encoding="utf-8-sig"):
    """Require a unique verbatim hit. Lines (LF) and Unicode columns start at 1."""
    if not text.strip():
        raise ValueError("empty quote")
    doc = _read(root, files, source).decode(encoding)
    hits = []
    for m in re.finditer("(?=" + re.escape(text) + ")", doc):
        pos = m.start()
        n = doc.count("\n", 0, pos) + 1
        if line is None or n == line:
            hits.append((n, pos - doc.rfind("\n", 0, pos)))
            if len(hits) > 1:
                raise ValueError("ambiguous quote: specify line or extend text")
    if not hits:
        raise ValueError("quote absent at requested location")
    n, col = hits[0]
    return dict(source=source, sha256=files[source]["sha256"], text=text, line=n, column=col, encoding=encoding)


def verify(root, files, out, index=(), citations=()):
    """Re-read sources, actual (relative output path, expected SHA-256) pairs and cite records."""
    now = scan(root, files)
    changed = [p for p in files if now[p] != files[p]]
    checked, seen, errors = [], set(), []
    for target, sha in index:
        row = scan(out, [target])[target]
        key = os.path.normcase(target)
        ok = key not in seen and row["status"] == "ok" and row["sha256"] == str(sha).lower()
        checked.append(dict(target=target, expected=sha, match=ok, **row))
        seen.add(key)
    count = 0
    for i, q in enumerate(citations, 1):
        try:
            actual = cite(root, files, q["source"], q["text"], q["line"], q["encoding"])
            if any(q[k] != v for k, v in actual.items()):
                raise ValueError("quote hash or location differs")
            count += 1
        except (LookupError, OSError, ValueError, TypeError, AttributeError) as e:
            errors.append(dict(number=i, error=_error(e)))
    ok = bool(checked or count) and not (changed or errors) and all(r["match"] for r in checked)
    return dict(ok=ok, changed=changed, index=checked, verified_quotes=count, quote_errors=errors)
