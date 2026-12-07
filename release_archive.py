"""Build the reproducible ZIP and its external checksum from the annotated release tag."""

import argparse
from pathlib import Path
from iccs.seal import make_archive

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", required=True, type=Path)
    args = p.parse_args()
    print(make_archive(args.out))
