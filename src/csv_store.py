from __future__ import annotations
import os
import csv
from typing import Dict, List, Any

def ensure_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)

def append_row_csv(path: str, row: Dict[str, Any], fieldnames: List[str]) -> None:
    exists = os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        if not exists:
            w.writeheader()
        w.writerow({k: row.get(k, "") for k in fieldnames})
        f.flush()
