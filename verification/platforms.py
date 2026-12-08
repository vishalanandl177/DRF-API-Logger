"""Required OS/dependency matrix acceptance, separate from behavioral aggregation."""

ENVIRONMENTS = {
    "py310-django42-drf316": (
        "3.10",
        "native",
        {"Django": "4.2", "djangorestframework": "3.16"},
    ),
    "py311-django42-drf316": (
        "3.11",
        "native",
        {"Django": "4.2", "djangorestframework": "3.16"},
    ),
    "py312-django52-drf316": (
        "3.12",
        "native",
        {"Django": "5.2", "djangorestframework": "3.16"},
    ),
    "py313-django60-drf317": (
        "3.13",
        "native",
        {"Django": "6.0", "djangorestframework": "3.17"},
    ),
    "py313-django61-drf318": (
        "3.13",
        "native",
        {"Django": "6.1", "djangorestframework": "3.18"},
    ),
    "universal-min": (
        "3.10",
        "universal",
        {"flask": "3.0", "fastapi": "0.115", "starlette": "0.41", "httpx": "0.27"},
    ),
    "universal-current": (
        "3.13",
        "universal",
        {"flask": "3.1", "fastapi": "0.165", "starlette": "1.10", "httpx": "0.29"},
    ),
    "universal-core": ("3.10", "core", {}),
    "standalone-native": (
        "3.12",
        "standalone",
        {"Django": "5.2", "djangorestframework": "3.16"},
    ),
}
FORK_TESTS = frozenset(
    {
        "test_lifecycle.Lifecycle.test_fork_drops_parent_queue_and_replaces_inherited_locks",
        "test_worker_fork.ForkedWorker.test_sink_fork_does_not_reconcile_parent_event",
    }
)


def assess(reports):
    rows = []
    for system in ("Windows", "Linux"):
        for environment, (python, suite, dependencies) in ENVIRONMENTS.items():
            matches = [
                r
                for r in reports
                if r.get("environment") == environment
                and r.get("platform", "").startswith(system)
            ]
            problems = []
            if len(matches) != 1:
                problems.append("missing or duplicate environment evidence")
            else:
                report = matches[0]
                if (
                    not report.get("python", "").startswith(python + ".")
                    or report.get("suite") != suite
                ):
                    problems.append("interpreter or suite mismatch")
                if any(
                    not str(report.get("versions", {}).get(k)).startswith(v + ".")
                    for k, v in dependencies.items()
                ):
                    problems.append("dependency range mismatch")
                if (
                    not report.get("execution_passed")
                    or not report.get("installed_runtime")
                    or not report.get("runtime_matches_checkout")
                ):
                    problems.append("installed runtime execution did not pass")
                versions = report.get("versions", {})
                if not all(
                    versions.get(k)
                    for k in ("drf-api-logger", "Django", "djangorestframework")
                ):
                    problems.append(
                        "unified package or its Django dependencies missing"
                    )
                if versions.get("drf-api-logger-core") is not None:
                    problems.append("separate logger distribution in environment")
                if suite == "core" and any(
                    versions.get(k) for k in ("flask", "fastapi", "starlette")
                ):
                    problems.append("optional web framework in core environment")
                for record in report.get("records", []):
                    if record["outcome"] == "passed":
                        continue
                    allowed = (
                        system == "Windows"
                        and record["test_id"] in FORK_TESTS
                        and record["outcome"] == "skipped"
                    )
                    counterpart = any(
                        r.get("environment") == environment
                        and r.get("platform", "").startswith("Linux")
                        and any(
                            c["test_id"] == record["test_id"]
                            and c["outcome"] == "passed"
                            for c in r.get("records", [])
                        )
                        for r in reports
                    )
                    if not allowed or not counterpart:
                        problems.append(
                            "required case did not pass: " + record["test_id"]
                        )
            rows.append(
                {
                    "system": system,
                    "environment": environment,
                    "status": "passed" if not problems else "unverified",
                    "problems": problems,
                }
            )
    return {
        "status": "passed"
        if all(r["status"] == "passed" for r in rows)
        else "unverified",
        "rows": rows,
    }
