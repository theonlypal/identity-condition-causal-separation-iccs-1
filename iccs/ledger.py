"""Durable admission journal and immutable HTTP capture on a local POSIX filesystem."""

from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
import httpx
import fcntl
import os
from pathlib import Path
import sqlite3
import tempfile
from .common import compact, digest, require, unique_json


def utc():
    return datetime.now(timezone.utc).isoformat()


def syncdir(p):
    fd = os.open(p, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_once(path, data):
    path = Path(path)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.link(name, path)
        syncdir(path.parent)
    finally:
        os.unlink(name)


@contextmanager
def locked(folder):
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (folder / ".lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def chain(db):
    previous = "0" * 64
    records = []
    for pos, kind, key, raw, fingerprint in db.execute(
        "SELECT seq,kind,key,payload,hash FROM events ORDER BY seq"
    ):
        data = unique_json(raw)
        expected = digest(compact([previous, pos, kind, key, data]))
        require(
            pos == len(records) + 1 and expected == fingerprint,
            "Ledger sequence or digest mismatch",
        )
        records.append((kind, key, data))
        previous = expected
    return records, previous


class Ledger:
    def __init__(self, folder, auth, resume):
        self.folder = Path(folder)
        path = self.folder / "events.sqlite3"
        require(
            path.exists() == resume,
            "Select run for a new provider directory or resume for its existing ledger",
        )
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.executescript("""
        PRAGMA journal_mode=DELETE; PRAGMA synchronous=FULL;
        CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY,kind TEXT NOT NULL,key TEXT NOT NULL,payload BLOB NOT NULL,hash TEXT NOT NULL,UNIQUE(kind,key));
        CREATE TRIGGER IF NOT EXISTS immutable_u BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT,'append only');END;
        CREATE TRIGGER IF NOT EXISTS immutable_d BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT,'append only');END;
        """)
        self.records, self.head = chain(self.db)
        self.known = {(k, s): d for k, s, d in self.records}
        bound = {k: v for k, v in auth.items() if k != "rates_confirmed_date"}
        if resume:
            require(
                self.known.get(("authorization", "study")) == bound,
                "Run authorization differs from original",
            )
        else:
            self.append("authorization", "study", bound)
            syncdir(self.folder)
        self.limits = (
            auth["token_cap"],
            int(Decimal(str(auth["usd_cap"])) * 10**9),
        )
        self.used = [0, 0]
        for k, s, d in self.records:
            if k == "admit":
                self.adjust(d["reservation"], 1)
            elif k == "settle":
                self.adjust(self.known["admit", s]["reservation"], -1)
                self.adjust(d["charge"], 1)

    def adjust(self, amount, mul):
        for i, v in enumerate(amount):
            self.used[i] += v * mul

    def append(self, kind, key, data):
        require(
            (kind, key) not in self.known, "Duplicate ledger event " + kind + "/" + key
        )
        pos = len(self.records) + 1
        fingerprint = digest(compact([self.head, pos, kind, key, data]))
        self.db.execute(
            "INSERT INTO events VALUES(?,?,?,?,?)",
            (pos, kind, key, compact(data), fingerprint),
        )
        self.records.append((kind, key, data))
        self.head = fingerprint
        self.known[kind, key] = data

    def admit(self, key, req_hash, budget):
        require(("admit", key) not in self.known, "Slot already admitted")
        if any(x + y > limit for x, y, limit in zip(self.used, budget, self.limits)):
            return False
        self.append(
            "admit",
            key,
            {"request_sha256": req_hash, "reservation": list(budget), "utc": utc()},
        )
        self.adjust(budget, 1)
        return True

    def settle(self, key, amount, accounting):
        reserved = self.known["admit", key]["reservation"]
        self.append(
            "settle",
            key,
            {"charge": list(amount), "accounting": accounting, "utc": utc()},
        )
        self.adjust(reserved, -1)
        self.adjust(amount, 1)

    def close(self):
        self.db.close()


def capture(client, folder, key, method, url, body):
    """Persist response headers, all received entity bytes, and completion status before interpretation."""
    p = folder / "exchanges" / key
    p.mkdir(parents=True, mode=0o700)
    syncdir(p.parent)
    write_once(p / "request.bin", body)
    meta = {"status": None, "headers": {}, "method": method, "url": url, "time": utc()}
    problem = None
    with (p / "response.bin").open("xb") as out:
        try:
            with client.stream(
                method, url, content=body if method == "POST" else None
            ) as r:
                meta["status"] = r.status_code
                meta["headers"] = {
                    k: v
                    for k, v in r.headers.items()
                    if k.lower()
                    in (
                        "content-type",
                        "content-encoding",
                        "date",
                        "x-request-id",
                        "x-goog-request-id",
                        "retry-after",
                    )
                    or k.lower().startswith("x-ratelimit-")
                }
                write_once(p / "headers.json", compact(meta))
                for chunk in r.iter_raw():
                    out.write(chunk)
                    out.flush()
                encoding = meta["headers"].get("content-encoding", "identity")
                if encoding.lower() != "identity":
                    problem = "unsupported_content_encoding"
        except (OSError, httpx.HTTPError) as exc:
            problem = type(exc).__name__
        finally:
            out.flush()
            os.fsync(out.fileno())
    meta.update(
        transport=problem,
        request_sha256=digest(body),
        response_sha256=digest((p / "response.bin").read_bytes()),
        ended_utc=utc(),
    )
    write_once(p / "receipt.json", compact(meta))
    return meta


def recover(folder, key, method, url, body):
    p = folder / "exchanges" / key
    p.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not (p / "request.bin").exists():
        write_once(p / "request.bin", body)
    require(
        (p / "request.bin").read_bytes() == body, "Stored request differs from freeze"
    )
    raw = p / "response.bin"
    if not raw.exists():
        write_once(raw, b"")
    final = p / "receipt.json"
    if not final.exists():
        header = p / "headers.json"
        meta = (
            unique_json(header.read_bytes())
            if header.exists()
            else {
                "status": None,
                "headers": {},
                "method": method,
                "url": url,
                "time": utc(),
            }
        )
        meta.update(
            transport="ambiguous_interruption",
            request_sha256=digest(body),
            response_sha256=digest(raw.read_bytes()),
            ended_utc=utc(),
        )
        write_once(final, compact(meta))
    meta = unique_json(final.read_bytes())
    require(
        meta["method"] == method
        and meta["url"] == url
        and meta["request_sha256"] == digest(body)
        and meta["response_sha256"] == digest(raw.read_bytes()),
        "HTTP receipt integrity",
    )
    return meta


def inspect_capture(folder, key, meta, body):
    p = folder / "exchanges" / key
    raw = (p / "response.bin").read_bytes()
    require(
        unique_json((p / "receipt.json").read_bytes()) == meta
        and (p / "request.bin").read_bytes() == body
        and meta["request_sha256"] == digest(body)
        and meta["response_sha256"] == digest(raw),
        "Evidence differs from ledger " + key,
    )
    return raw
