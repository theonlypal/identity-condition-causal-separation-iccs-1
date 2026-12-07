"""Future live entry point. All read-only public provenance checks precede provider credentials."""

from datetime import datetime, timezone
from decimal import Decimal
import os
from pathlib import Path
import re
from urllib.parse import urlparse, quote
import httpx
from .common import ROOT, MODELS, REPO, ARCHIVE, TAG, require, digest, unique_json
from .seal import check_manifest, check_archive, git


def positive_integer(value):
    return type(value) is int and 0 < value < 2**62


def amounts(m, provider, current=False):
    require(
        provider in ("openai", "google") and m.get("provider") == provider,
        "Explicit matching provider needed",
    )
    token = m.get("token_cap")
    usd = Decimal(str(m.get("usd_cap", 0))) * 10**9
    require(
        positive_integer(token)
        and usd.is_finite()
        and usd == usd.to_integral_value()
        and 0 < usd < 2**62,
        "Positive explicit monetary/token caps required",
    )
    models = MODELS[:2] if provider == "openai" else MODELS[2:]
    rates = m["rates"]
    require(
        set(rates) == set(models), "Confirmed prices required for every selected model"
    )
    hosts = {
        "openai": {"openai.com", "platform.openai.com", "developers.openai.com"},
        "google": {"ai.google.dev", "cloud.google.com"},
    }
    for rate in rates.values():
        require(
            all(
                positive_integer(rate.get(k))
                for k in ("input_nano_usd_per_token", "output_nano_usd_per_token")
            ),
            "Positive upper-bound rates in nanodollars per token required",
        )
        url = urlparse(rate.get("source", ""))
        require(
            url.scheme == "https" and url.hostname in hosts[provider],
            "First-party pricing source required",
        )
    if current:
        require(
            m.get("rates_confirmed") is True
            and m.get("rates_confirmed_date")
            == datetime.now(timezone.utc).date().isoformat(),
            "Confirm current applicable provider rates in UTC",
        )
    return token, int(usd)


def reserve(row, body, rates):
    # All input is plain text. Count every serialized byte plus framing headroom.
    input_max = len(body) + 1024
    output_max = 8192 if row["provider"] == "google" else 32768
    r = rates[row["model"]]
    return (
        input_max + output_max,
        input_max * r["input_nano_usd_per_token"]
        + output_max * r["output_nano_usd_per_token"],
    )


def metered(observation, rates):
    t = observation["tokens"]
    i = t["input"]
    n = t["total"]
    if type(i) is not int or type(n) is not int or not 0 < i <= n:
        return None
    output = n - i
    if observation["requested_model"] == MODELS[2]:
        visible = t["output"] if t["output"] is not None else 0
        thought = t["thinking"] if t["thinking"] is not None else 0
        if (
            not all(type(x) is int and x >= 0 for x in (visible, thought))
            or visible + thought != output
        ):
            return None
    elif type(t["output"]) is not int or t["output"] != output:
        return None
    return n, i * rates["input_nano_usd_per_token"] + output * rates[
        "output_nano_usd_per_token"
    ]


def public_get(url):
    with httpx.Client(trust_env=False, timeout=90, follow_redirects=True) as c:
        r = c.get(url)
        r.raise_for_status()
        return r.content


def authorize(path, provider, explicit):
    require(
        explicit and path,
        "Use the explicit live authorization flag and an external authorization file",
    )
    p = Path(path).resolve()
    require(
        not p.is_relative_to(ROOT),
        "Keep live authorization outside the source checkout",
    )
    m = unique_json(p.read_bytes())
    require(
        m.get("authorize_live") is True
        and m.get("release") == f"{REPO}@{TAG}"
        and m.get("purpose") == "registered_execution",
        "Authorization must name this exact release",
    )
    amounts(m, provider, current=True)
    require(
        re.fullmatch(r"[0-9a-f]{40}", m["commit"])
        and re.fullmatch(r"[0-9a-f]{64}", m["archive_sha256"]),
        "Exact release commit and archive hash required",
    )
    require(
        git("rev-parse", "HEAD").decode().strip() == m["commit"]
        and git("rev-parse", TAG + "^{commit}").decode().strip() == m["commit"]
        and git("cat-file", "-t", TAG).strip() == b"tag"
        and not git("status", "--porcelain", "--untracked-files=all"),
        "Clean checkout of the annotated release required",
    )
    check_manifest()
    api = "https://api.github.com/repos/" + REPO
    j = lambda url: unique_json(public_get(url))
    tagref = j(api + "/git/ref/tags/" + TAG)["object"]
    require(
        tagref["type"] == "tag"
        and git("rev-parse", TAG).decode().strip() == tagref["sha"]
        and j(api + "/git/tags/" + tagref["sha"])["object"]["sha"] == m["commit"],
        "Public tag mismatch",
    )
    rel = j(api + "/releases/tags/" + TAG)
    require(
        rel["tag_name"] == TAG
        and rel.get("immutable") is True
        and not rel["draft"]
        and not rel["prerelease"],
        "Immutable public release required",
    )
    base = "https://github.com/" + REPO + "/releases/download/" + TAG + "/"
    require(
        public_get(base + ARCHIVE + ".sha256")
        == f"{m['archive_sha256']}  {ARCHIVE}\n".encode(),
        "Published archive checksum",
    )
    check_archive(public_get(base + ARCHIVE), m["archive_sha256"])
    doi = m.get("zenodo_doi", "")
    require(
        re.fullmatch(r"10\.5281/zenodo\.[1-9]\d*", doi),
        "Version DOI for the preregistration required",
    )
    rec = j("https://zenodo.org/api/records/" + doi.split(".")[-1])
    require(
        rec.get("doi") == doi
        and str(rec.get("id")) == doi.split(".")[-1]
        and rec.get("submitted") is True,
        "Published preregistration version required",
    )
    release_url = "https://github.com/" + REPO + "/releases/tag/" + TAG
    refs = rec.get("metadata", {}).get("related_identifiers", [])
    linked = any(
        isinstance(r, dict) and r.get("identifier") == release_url for r in refs
    )
    deposits = [
        f
        for f in rec.get("files", [])
        if isinstance(f.get("key"), str) and f["key"].lower().endswith(".zip")
    ]
    if not linked:
        linked = any(
            digest(
                public_get(
                    "https://zenodo.org/records/"
                    + str(rec["id"])
                    + "/files/"
                    + quote(f["key"], safe="")
                    + "?download=1"
                )
            )
            == m["archive_sha256"]
            for f in deposits
        )
    require(
        linked,
        "Registered DOI must identify the frozen release or contain its byte-identical archive",
    )
    env = "OPENAI_API_KEY" if provider == "openai" else "GEMINI_API_KEY"
    key = os.environ.get(env)
    if not key and os.environ.get(env + "_FILE"):
        key = (
            Path(os.environ[env + "_FILE"])
            .expanduser()
            .read_text(encoding="utf-8")
            .strip()
        )
    require(
        isinstance(key, str) and key and not any(c.isspace() for c in key),
        "A single authorized credential is required in " + env + " or " + env + "_FILE",
    )
    return m, key
