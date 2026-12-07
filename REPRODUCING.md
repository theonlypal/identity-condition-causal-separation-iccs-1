# Reproducing the freeze

Use Python 3.11 on macOS or Linux. From a fresh public clone, select the annotated tag and install the hash-pinned dependencies. These installation steps contact GitHub and the package index. All validation, scoring and verification commands below run offline.

```sh
git clone --branch v1.0.0 --depth 1 https://github.com/theonlypal/identity-condition-causal-separation-iccs-1.git iccs-1
cd iccs-1
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes -r requirements.txt
python -B runner.py validate
python -B -m unittest discover -s tests -t . -v
python -B verify.py
```

To reproduce the provider bodies, manifests and complete ordered schedule:

```sh
python -B runner.py generate --out ../iccs-1-regenerated
python -B runner.py schedule > ../iccs-1-schedule.jsonl
cmp SCHEDULE.jsonl ../iccs-1-schedule.jsonl
```

The independent verifier reconstructs all 5,400 request references from hexadecimal strings and the block rule. It checks each byte sequence, the inline Google batch, intervention identities, forecast tables, and the checksum manifest. Synthetic offline tests check the endpoints on each side of their cutoffs, false-positive spellings, native termination metadata, pending requests, caps, duplicate and missing items, and independent statistical replay.

To reproduce the archive from the tagged tree, write it outside the source directory:

```sh
git rev-parse 'v1.0.0^{tag}' 'v1.0.0^{commit}'
python -B release_archive.py --out ../iccs-1-archive
(cd ../iccs-1-archive && shasum -a 256 -c iccs-1-v1.0.0-preregistration.zip.sha256)
```

The ZIP stores sorted Git blobs with fixed timestamps and recorded Unix modes. The internal SHA256SUMS covers all source files except itself. The archive checksum sits beside the ZIP as a public release asset. Within the downloaded and extracted source, the same tests and `python -B verify.py` verify the instrument without Git history.

After a separately authorized study, reproduce its analysis from receipts and verify the export:

```sh
python -B score.py --evidence /path/to/study --out /path/to/new-scores
python -B verify.py --evidence /path/to/study --scores /path/to/new-scores
```

[Execution and receipt schemas](EXECUTION_AUTHORIZATION.md) · [Prospective analysis plan](STATISTICAL_ANALYSIS_PLAN.md)
