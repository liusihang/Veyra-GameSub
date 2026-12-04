"""Build an exact capped lookup index without rewriting the source SQLite."""
import argparse
from dataclasses import replace
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gamesub.config import Config
from gamesub.compact_postings import build


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--sha256', required=True, help='Previously verified source checksum')
    p.add_argument('--cap', type=int, default=1000)
    a = p.parse_args()
    build(a.source, a.out, replace(Config(), max_postings=a.cap), a.sha256)
