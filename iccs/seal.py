"""Checksum manifest and byte-reproducible archive of tagged Git blobs."""

from io import BytesIO
from pathlib import Path
import re
import subprocess
import zipfile
from .common import ROOT, TAG, ARCHIVE, require, digest


def files(root=ROOT):
    result = []
    for p in root.rglob("*"):
        name = p.relative_to(root)
        if any(
            part in (".git", ".venv", "__pycache__", ".ruff_cache")
            for part in name.parts
        ):
            continue
        require(not p.is_symlink(), "Unexpected symbolic link " + str(name))
        if p.is_file() and str(name) != "SHA256SUMS":
            result.append(name.as_posix())
    return sorted(result)


def manifest(root=ROOT):
    return "".join(
        digest((root / n).read_bytes()) + "  " + n + "\n" for n in files(root)
    ).encode("utf-8")


def check_manifest(root=ROOT):
    require(
        manifest(root) == (root / "SHA256SUMS").read_bytes(),
        "Source file list or SHA-256 mismatch",
    )
    return len(files(root)) + 1


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args])


def make_archive(out, ref=TAG):
    out = Path(out).resolve()
    require(not out.is_relative_to(ROOT), "Write the release outside the tagged tree")
    out.mkdir(parents=True, exist_ok=True)
    commit = git("rev-parse", "--verify", ref + "^{commit}").decode().strip()
    entries = git("ls-tree", "-rz", "--full-tree", commit).rstrip(b"\0").split(b"\0")
    path = out / ARCHIVE
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as z:
        for record in sorted(entries, key=lambda s: s.split(b"\t", 1)[1]):
            info, name = record.split(b"\t", 1)
            mode, kind, oid = info.split()
            require(
                kind == b"blob" and mode in (b"100644", b"100755"),
                "Unexpected Git mode",
            )
            member = zipfile.ZipInfo(
                "iccs-1-v1.0.0/" + name.decode(), (1980, 1, 1, 0, 0, 0)
            )
            member.create_system = 3
            member.external_attr = int(mode, 8) << 16
            z.writestr(member, git("cat-file", "blob", oid.decode()))
    checksum = digest(path.read_bytes())
    (out / (ARCHIVE + ".sha256")).write_text(
        checksum + "  " + ARCHIVE + "\n", encoding="ascii"
    )
    return {
        "commit": commit,
        "archive_sha256": checksum,
        "bytes": path.stat().st_size,
        "files": len(entries),
    }


def check_archive(raw, expected, root=ROOT):
    require(
        re.fullmatch("[0-9a-f]{64}", expected) and digest(raw) == expected,
        "Release archive digest mismatch",
    )
    names = set(files(root)) | {"SHA256SUMS"}
    with zipfile.ZipFile(BytesIO(raw)) as z:
        expected_names = {"iccs-1-v1.0.0/" + n for n in names}
        require(
            set(z.namelist()) == expected_names and len(z.namelist()) == len(names),
            "Release archive inventory",
        )
        for name in names:
            require(
                z.read("iccs-1-v1.0.0/" + name) == (root / name).read_bytes(),
                "Archive differs from source: " + name,
            )
    return len(names)
