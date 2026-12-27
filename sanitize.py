"""Offline CSV projection. Run outside Cline, with private data on stdin."""
import csv
import json
import sys
from decimal import Decimal, InvalidOperation

def project():
    reader = csv.DictReader(sys.stdin, strict=True)
    headers = reader.fieldnames or []
    if len(set(headers)) != len(headers) or not {"family", "actual"} <= set(headers):
        raise ValueError
    results = {}
    families = {"width": "W", "spacing": "S", "enclosure": "E"}
    for row in reader:
        if None in row or None in row.values() or row["actual"] not in ("PASS", "FAIL"):
            raise ValueError
        family = row["family"]
        if family == "pcell":
            key = row["case_id"]
            if key not in {f"P{i:02d}" for i in range(1, 25)}:
                raise ValueError
        else:
            # Exact integer database units; only immediate grid neighbours qualify.
            values = [Decimal(row[k]) for k in ("value", "minimum", "grid")]
            if any(not x.is_finite() or not 0 < x <= 10**18 or x != int(x) for x in values):
                raise ValueError
            value, minimum, grid = map(int, values)
            if minimum % grid:
                raise ValueError
            key = families[family] + "_" + {-grid: "LOW", 0: "AT", grid: "HIGH"}[value - minimum]
        if key in results:
            raise ValueError
        results[key] = row["actual"]
    if not results:
        raise ValueError
    return [{"id": k, "actual": results[k]} for k in sorted(results)]

if __name__ == "__main__":
    try:
        output = project()
    except (ValueError, KeyError, InvalidOperation, csv.Error, OSError, OverflowError):
        sys.exit("Invalid input or duplicate case. No results exported.")
    print(json.dumps(output, separators=(",", ":")))
