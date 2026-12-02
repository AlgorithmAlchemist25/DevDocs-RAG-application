"""
Ingest every PDF in a folder (default: ./documents).

Usage (from the project root, venv active):
    python scripts/ingest_folder.py
    python scripts/ingest_folder.py path/to/other/folder

Re-running is safe: a file with the same name replaces its earlier copy.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.ingestion import ingest_document  # noqa: E402


def main() -> int:
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "documents"
    pdfs = sorted(folder.glob("*.pdf"))

    if not pdfs:
        print(f"No PDFs found in {folder}")
        return 1

    failed = []
    for index, pdf in enumerate(pdfs, start=1):
        print(f"[{index}/{len(pdfs)}] {pdf.name} ...", end=" ", flush=True)
        try:
            result = ingest_document(pdf, pdf.name)
            print(f"ok ({result['chunk_count']} chunks)")
        except Exception as exc:
            failed.append(pdf.name)
            print(f"FAILED: {exc}")

    print(f"\nDone. {len(pdfs) - len(failed)} ingested, {len(failed)} failed.")
    for name in failed:
        print(f"  - {name}")

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
