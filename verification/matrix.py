"""Join frozen test references to execution evidence without promoting partial coverage."""

from collections import defaultdict

from verification.platforms import assess

REQUIRED_ASPECTS = (
    "behavior",
    "default",
    "invalid_boundary",
    "lifetime",
    "application_invariants",
)


def evaluate(manifests, reports, source_sha256, contracts_sha256, tests_sha256):
    records = defaultdict(list)
    rejected = []
    execution_failures = []
    accepted_reports = []
    for report in reports:
        if any(
            report.get(key) != value
            for key, value in (
                ("source_sha256", source_sha256),
                ("contracts_sha256", contracts_sha256),
                ("tests_sha256", tests_sha256),
                ("source_unchanged", True),
            )
        ):
            rejected.append(report.get("artifact", "unknown"))
            continue
        if not report.get("execution_passed"):
            execution_failures.append(report["artifact"])
        ids = [record["test_id"] for record in report["records"]]
        if len(ids) != len(set(ids)):
            rejected.append(report["artifact"])
            continue
        accepted_reports.append(report)
        for record in report["records"]:
            records[record["test_id"]].append((report["artifact"], record))
    rows = []
    for namespace, manifest in manifests.items():
        for name, contract in manifest.items():
            contracts = [
                (name, contract),
                *contract.get("nested_contracts", {}).items(),
            ]
            for path, item in contracts:
                for framework in ("django", "flask", "fastapi"):
                    supported = framework in item.get(
                        "supported_frameworks",
                        contract.get(
                            "supported_frameworks",
                            ("django",)
                            if namespace == "native"
                            else ("flask", "fastapi"),
                        ),
                    )
                    refs = item.get("cases", {}).get(framework, [])
                    evidence, missing = [], []
                    for ref in refs:
                        matches = []
                        for artifact, record in records.get(ref["test_id"], ()):
                            actual = record.get("contract") or {}
                            instrument_argument = (
                                namespace == "integration"
                                and path == "instrument"
                                and actual.get("flag")
                                in contract.get("nested_contracts", {})
                            )
                            if actual.get("flag") != path and not instrument_argument:
                                continue
                            if actual.get("framework") != framework:
                                continue
                            if (
                                not supported
                                and actual.get("aspect") != "unsupported_rejection"
                            ):
                                continue
                            matches.append((artifact, record))
                        if not matches:
                            missing.append(ref["test_id"])
                        for artifact, record in matches:
                            evidence.append(
                                {
                                    **ref,
                                    "artifact": artifact,
                                    "outcome": record["outcome"],
                                    "subtests": record.get("subtests", []),
                                }
                            )
                    bad = [
                        entry
                        for entry in evidence
                        if entry["outcome"] != "passed"
                        or any(s["outcome"] != "passed" for s in entry["subtests"])
                    ]
                    aspects = {
                        entry["aspect"]
                        for entry in evidence
                        if entry["outcome"] == "passed"
                    }
                    required = set(
                        REQUIRED_ASPECTS if supported else ("unsupported_rejection",)
                    )
                    missing_aspects = sorted(required - aspects)
                    protocols = {ref.get("protocol", "unspecified") for ref in refs}
                    protocol_requirements = item.get("protocol_requirements", {}).get(
                        framework, {protocol: required for protocol in protocols}
                    )
                    missing_protocol_aspects = sorted(
                        f"{protocol}:{aspect}"
                        for protocol, requirements in protocol_requirements.items()
                        for aspect in requirements
                        if not any(
                            entry.get("protocol", "unspecified") == protocol
                            and entry["aspect"] == aspect
                            and entry["outcome"] == "passed"
                            for entry in evidence
                        )
                    )
                    status = (
                        "failed"
                        if bad
                        else "unverified"
                        if missing
                        or not refs
                        or missing_aspects
                        or missing_protocol_aspects
                        else "behavior_verified"
                        if supported
                        else "unsupported_verified"
                    )
                    rows.append(
                        {
                            "namespace": namespace,
                            "flag": path,
                            "framework": framework,
                            "expected_support": supported,
                            "status": status,
                            "missing_tests": missing,
                            "missing_aspects": missing_aspects,
                            "missing_protocol_aspects": missing_protocol_aspects,
                            "evidence": evidence,
                        }
                    )
    return {
        "schema_version": 1,
        "source_sha256": source_sha256,
        "rejected_artifacts": rejected,
        "rows": rows,
        "execution_failures": execution_failures,
        "local_contracts_passed": bool(rows)
        and not rejected
        and not execution_failures
        and all(
            r["status"] in ("behavior_verified", "unsupported_verified") for r in rows
        ),
        "platform_acceptance": assess(accepted_reports),
        "performance_acceptance": "not_evaluated",
        "assessment_scope": "flag_contracts_and_platforms",
        "release_accepted": None,
    }
