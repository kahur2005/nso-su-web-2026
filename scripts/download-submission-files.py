"""
Download approved quest submission files from the newest export workbook.

Reads: exports/nso-student-quest-export.xlsx
Writes: exports/files/<quest>/PREFIX_StudentName.ext

Rules:
- Only status == approved
- If a student has multiple approved submissions for a quest, keep the latest
  (by createdAt, then reviewedAt, then submissionId)
- Filename prefixes match the requested exact format
"""
from __future__ import annotations

import re
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import unquote, urlparse

import requests
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
XLSX = ROOT / "exports" / "nso-student-quest-export.xlsx"
OUT_ROOT = ROOT / "exports" / "files"

# sheet name -> (subfolder, filename prefix)
QUESTS: list[tuple[str, str, str]] = [
    ("SWOT Analysis", "SWOT Analysis", "SWOT"),
    ("Dream Roadmap", "Dream Roadmap", "Dream Roadmap"),
    ("Bingo", "Bingo", "Bingo"),
    ("Scavenger Hunt", "Scavenger Hunt", "Scavenger Hunt"),
]

INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
WS_COLLAPSE = re.compile(r"\s+")


def sanitize_name(name: str) -> str:
    cleaned = INVALID_CHARS.sub("", (name or "").strip())
    cleaned = WS_COLLAPSE.sub(" ", cleaned).strip(" .")
    return cleaned or "Unknown"


def extension_for(file_name: str | None, file_url: str | None) -> str:
    for candidate in (file_name, file_url):
        if not candidate:
            continue
        path = unquote(urlparse(candidate).path if "://" in candidate else candidate)
        suffix = Path(path).suffix
        if suffix and len(suffix) <= 12:
            return suffix
    return ""


def pick_latest(rows: list[dict]) -> list[dict]:
    """Return all file rows belonging to the latest submission among `rows`."""
    best_sub = None
    best_key = None
    for r in rows:
        key = (
            r.get("createdAt") or "",
            r.get("reviewedAt") or "",
            r.get("submissionId") or "",
        )
        if best_key is None or key > best_key:
            best_key = key
            best_sub = r.get("submissionId")
    return [r for r in rows if r.get("submissionId") == best_sub]


def load_sheet_rows(ws) -> list[dict]:
    headers = [c.value for c in next(ws.iter_rows(min_row=1, max_row=1))]
    rows = []
    for values in ws.iter_rows(min_row=2, values_only=True):
        row = {headers[i]: values[i] for i in range(len(headers))}
        rows.append(row)
    return rows


def unique_path(directory: Path, stem: str, ext: str) -> Path:
    candidate = directory / f"{stem}{ext}"
    if not candidate.exists():
        return candidate
    n = 2
    while True:
        candidate = directory / f"{stem}_{n}{ext}"
        if not candidate.exists():
            return candidate
        n += 1


def download(url: str, dest: Path, session: requests.Session) -> None:
    with session.get(url, timeout=120, stream=True) as res:
        res.raise_for_status()
        with dest.open("wb") as f:
            for chunk in res.iter_content(chunk_size=1024 * 64):
                if chunk:
                    f.write(chunk)


def main() -> None:
    if not XLSX.exists():
        print(f"Missing workbook: {XLSX}", file=sys.stderr)
        sys.exit(1)

    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    wb = load_workbook(XLSX, read_only=True, data_only=True)
    session = requests.Session()

    total_ok = 0
    total_skip = 0
    total_fail = 0

    for sheet_name, folder_name, prefix in QUESTS:
        if sheet_name not in wb.sheetnames:
            print(f"Skip missing sheet: {sheet_name}")
            continue

        rows = load_sheet_rows(wb[sheet_name])
        approved = [r for r in rows if r.get("status") == "approved" and r.get("fileUrl")]
        by_student: dict[str, list[dict]] = defaultdict(list)
        for r in approved:
            key = r.get("nsoId") or r.get("studentDbId") or r.get("email") or r.get("studentName")
            by_student[str(key)].append(r)

        out_dir = OUT_ROOT / folder_name
        out_dir.mkdir(parents=True, exist_ok=True)

        print(f"{sheet_name}: {len(approved)} approved file-rows -> {len(by_student)} students")

        for _sid, student_rows in sorted(
            by_student.items(),
            key=lambda kv: (kv[1][0].get("studentName") or "", kv[0]),
        ):
            latest_files = pick_latest(student_rows)
            # Stable order within submission
            latest_files = sorted(
                latest_files,
                key=lambda r: (r.get("fileSortOrder") is None, r.get("fileSortOrder") or 0),
            )
            name = sanitize_name(str(latest_files[0].get("studentName") or "Unknown"))

            for i, file_row in enumerate(latest_files):
                url = str(file_row.get("fileUrl") or "").strip()
                if not url:
                    total_skip += 1
                    continue
                ext = extension_for(file_row.get("fileName"), url)
                stem = f"{prefix}_{name}" if i == 0 else f"{prefix}_{name}_{i + 1}"
                dest = unique_path(out_dir, stem, ext)
                try:
                    download(url, dest, session)
                    total_ok += 1
                    print(f"  OK  {dest.relative_to(ROOT)}")
                except Exception as exc:  # noqa: BLE001 — report and continue
                    total_fail += 1
                    print(f"  FAIL {stem}{ext}: {exc}", file=sys.stderr)

    wb.close()
    print(f"Done. downloaded={total_ok} failed={total_fail} skipped={total_skip}")
    print(f"Output: {OUT_ROOT}")


if __name__ == "__main__":
    main()
