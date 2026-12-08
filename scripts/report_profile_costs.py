"""Join per-option cost observations to the functional matrix for the same source."""

import argparse
import csv
import json
from pathlib import Path


def write_report(matrix, reports, destination):
    profile_ids = {}
    costs = []
    for report in reports:
        if report["provenance"]["source_sha256"] != matrix["source_sha256"]:
            raise ValueError("profile and behavior matrix fingerprints differ")
        for run in report["runs"]:
            profile = run["profile"]
            framework = profile["framework"]
            protocol = {
                "django": report["configuration"]["django_protocol"],
                "fastapi": "asgi",
                "flask": "wsgi",
            }[framework]
            flag = profile["flag"]
            identifier = f"{framework}/{protocol}/{flag}"
            identifiers = profile_ids.setdefault((framework, flag), [])
            if (
                identifier in identifiers
                or run["errors"]
                or run["connection_close_responses"]
                or run["close"]["sink"]["privacy_leaks"]
            ):
                raise ValueError("duplicate or invalid cost observation: " + identifier)
            identifiers.append(identifier)
            logger = run["close"]["logger"]
            costs.append(
                {
                    "profile": identifier,
                    "classification": profile["cost"],
                    "options": json.dumps(profile["options"], sort_keys=True),
                    "requests": run["requests"],
                    "rps": run["rps"],
                    "server_cpu_us_per_request": run["server_cpu_seconds"]
                    * 1e6
                    / run["requests"],
                    "p95_ms": run["p95_ms"],
                    "p99_ms": run["p99_ms"],
                    "peak_rss_bytes": run["rss_peak"],
                    "traced_peak_bytes": run["allocation"]["allocation_peak"],
                    "startup_seconds": run["startup_seconds"],
                    "close_seconds": run["close"]["close_seconds"],
                    "cumulative_logger_drops": logger.get(
                        "dropped", logger.get("dropped_count")
                    ),
                }
            )
    cells = []
    for row in matrix["rows"]:
        flag = row["flag"]
        root = flag.partition(".")[0]
        if row["status"] == "unsupported_verified":
            scope, identifiers = "unsupported", []
        elif row["namespace"] == "integration":
            scope, identifiers = "integration contract", []
        else:
            identifiers = profile_ids.get((row["framework"], root), [])
            expected_protocols = {
                "django": {"asgi", "wsgi"},
                "fastapi": {"asgi"},
                "flask": {"wsgi"},
            }[row["framework"]]
            if {key.split("/")[1] for key in identifiers} != expected_protocols:
                raise ValueError("missing applicable protocol profile for " + flag)
            scope = "active configuration" if flag == root else "parent option profile"
        cells.append(
            {key: row[key] for key in ("namespace", "framework", "flag", "status")}
            | {"cost_scope": scope, "cost_profiles": " ".join(identifiers)}
        )
    destination.mkdir(parents=True, exist_ok=True)
    for name, records in (
        ("profile-costs.csv", costs),
        ("behavior-and-cost.csv", cells),
    ):
        with (destination / name).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(records[0]))
            writer.writeheader()
            writer.writerows(records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("matrix", type=Path)
    parser.add_argument("profiles", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    write_report(
        json.loads(args.matrix.read_text(encoding="utf-8")),
        [json.loads(p.read_text(encoding="utf-8")) for p in args.profiles],
        args.output,
    )
