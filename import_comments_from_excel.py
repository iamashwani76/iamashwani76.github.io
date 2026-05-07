from __future__ import annotations

import argparse
import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook


ROOT = Path(__file__).resolve().parent
DEFAULT_WORKBOOK_PATH = ROOT / "data.xlsx"
CONFIG_PATH = ROOT / "config.js"
TABLE_NAME = "comments"
BATCH_SIZE = 50


def load_supabase_config() -> tuple[str, str]:
    url = os.environ.get("ECOTRACK_SUPABASE_URL", "").strip()
    anon_key = os.environ.get("ECOTRACK_SUPABASE_ANON_KEY", "").strip()

    if url and anon_key:
        return url, anon_key

    if CONFIG_PATH.exists():
        config_text = CONFIG_PATH.read_text(encoding="utf-8")
        url_match = re.search(r'url:\s*"([^"]+)"', config_text)
        key_match = re.search(r'anonKey:\s*"([^"]+)"', config_text)
        if url_match and key_match:
            return url_match.group(1), key_match.group(1)

    raise RuntimeError("Supabase URL and anon key were not found. Set env vars or update config.js.")


def parse_timestamp(value: object) -> str:
    if value is None:
        return datetime.utcnow().replace(microsecond=0).isoformat() + "Z"

    if isinstance(value, datetime):
        return value.replace(microsecond=0).isoformat()

    text = str(value).strip()
    if not text:
        return datetime.utcnow().replace(microsecond=0).isoformat() + "Z"

    text = text.replace("/", "-")
    try:
        return datetime.fromisoformat(text).replace(microsecond=0).isoformat()
    except ValueError:
        return text


def load_rows(workbook_path: Path) -> list[dict[str, str]]:
    workbook = load_workbook(workbook_path, data_only=True)
    worksheet = workbook.active

    payload: list[dict[str, str]] = []
    for row in worksheet.iter_rows(values_only=True):
        if not row or all(cell is None or str(cell).strip() == "" for cell in row):
            continue

        name = str(row[0]).strip() if row[0] is not None else ""
        comment = str(row[1]).strip() if len(row) > 1 and row[1] is not None else ""
        created_at = parse_timestamp(row[2] if len(row) > 2 else None)

        if not name or not comment:
            continue

        payload.append(
            {
                "name": name,
                "comment": comment,
                "created_at": created_at,
            }
        )

    payload.sort(key=lambda item: item["created_at"], reverse=True)
    return payload


def resolve_workbook_path(raw_path: str | None) -> Path:
    if not raw_path:
        return DEFAULT_WORKBOOK_PATH

    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = ROOT / candidate
    return candidate


def post_rows(url: str, anon_key: str, rows: list[dict[str, str]]) -> None:
    endpoint = f"{url.rstrip('/')}/rest/v1/{TABLE_NAME}"
    headers = {
        "apikey": anon_key,
        "Authorization": f"Bearer {anon_key}",
        "Content-Type": "application/json",
        "Prefer": "return=representation",
    }

    inserted_total = 0
    for index in range(0, len(rows), BATCH_SIZE):
        batch = rows[index : index + BATCH_SIZE]
        request = urllib.request.Request(
            endpoint,
            data=json.dumps(batch).encode("utf-8"),
            headers=headers,
            method="POST",
        )

        try:
            with urllib.request.urlopen(request) as response:
                response_body = response.read().decode("utf-8")
                inserted = json.loads(response_body)
                inserted_total += len(inserted)
                print(f"Inserted batch {index // BATCH_SIZE + 1}: {len(inserted)} rows")
        except urllib.error.HTTPError as error:
            body = error.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Supabase insert failed: {error.code} {error.reason}\n{body}") from error

    print(f"Done. Inserted {inserted_total} rows into {TABLE_NAME}.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Import comments from an Excel file into Supabase.")
    parser.add_argument("--file", dest="workbook", help="Excel file path, relative to eco-track or absolute")
    args = parser.parse_args()

    workbook_path = resolve_workbook_path(args.workbook)
    if not workbook_path.exists():
        raise FileNotFoundError(f"Workbook not found: {workbook_path}")

    url, anon_key = load_supabase_config()
    rows = load_rows(workbook_path)
    print(f"Loaded {len(rows)} rows from {workbook_path.name}")
    post_rows(url, anon_key, rows)


if __name__ == "__main__":
    main()