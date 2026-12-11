"""Refresh reviewed case references, not verification outcomes. Review the diff."""

import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "packages/api-logger/tests"))

from verification.inventory import discover_settings
from verification.provenance import MANIFESTS


def cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from cases(item)
        else:
            yield item


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tests.test_settings")
    import django

    django.setup()
    from api_logger.policy import BOOL_KEYS, SELECTORS

    from drf_api_logger.metrics.security import enabled_rules
    from drf_api_logger.metrics.settings import ALLOWED_LABELS
    from drf_api_logger.policy import MATCH_RULE_KEYS, LoggingPolicyDecision

    manifests = {
        key: json.loads(path.read_text(encoding="utf-8"))
        for key, path in MANIFESTS.items()
    }
    from verification.provenance import INTERACTIONS

    interactions = {
        "schema_version": 1,
        "construction": "Deterministic binary covering array; native includes admitted-request rows; universal repairs the correlation prerequisite. No random seed.",
        "cases": [],
        "levels": {},
    }
    reads, _ = discover_settings(ROOT / "drf_api_logger")
    for namespace, manifest in manifests.items():
        for name, contract in manifest.items():
            contract["contract_id"] = namespace + "." + name
            contract["cases"] = {}
            contract["nested_contracts"] = {}
            if namespace == "native":
                contract["source_reads"] = reads[name]

    def nested(namespace, parent, path):
        return manifests[namespace][parent]["nested_contracts"].setdefault(
            path,
            {
                "contract_id": namespace + "." + path,
                "behavior": "Inherits parent contract; verify this key independently",
                "cases": {},
            },
        )

    for position in ("default", "rules[]"):
        for key in LoggingPolicyDecision.__dataclass_fields__:
            nested(
                "native",
                "DRF_API_LOGGER_POLICY",
                f"DRF_API_LOGGER_POLICY.{position}.{key}",
            )
    for key in [key for aliases in MATCH_RULE_KEYS.values() for key in aliases] + [
        "path_prefix"
    ]:
        nested(
            "native", "DRF_API_LOGGER_POLICY", "DRF_API_LOGGER_POLICY.rules[]." + key
        )
    native_keys = {
        "DRF_API_LOGGER_POLICY": ("default", "rules"),
        "DRF_API_LOGGER_SECURITY_ACTOR_TRACKING": (
            "enabled",
            "strategy",
            "include_ip",
            "include_user_id",
            "include_user_agent_family",
        ),
        "DRF_API_LOGGER_SECURITY_BODY_INSPECTION": (
            "enabled",
            "max_body_bytes",
            "inspect_request_body",
            "inspect_response_body",
        ),
        "DRF_API_LOGGER_SECURITY_RULES": sorted(enabled_rules()),
        "DRF_API_LOGGER_SECURITY_CONTEXT_GETTER": (
            "actor_type",
            "business_action",
            "resource_type",
            "flow_name",
            "is_sensitive_route",
        ),
        "DRF_API_LOGGER_METRICS_GROUPS": (
            "api",
            "logger",
            "pipeline",
            "profiling",
            "security",
        ),
        "DRF_API_LOGGER_METRICS_LABELS": sorted(ALLOWED_LABELS),
        "DRF_API_LOGGER_METRICS_EXPORTER": ("none", "prometheus"),
        "DRF_API_LOGGER_PATH_TYPE": ("ABSOLUTE", "RAW_URI", "FULL_PATH", "ROUTE_TEMPLATE"),
    }
    for parent, keys in native_keys.items():
        for key in keys:
            nested("native", parent, parent + "." + key)
    for position in ("default", "rules[].set"):
        for key in sorted(BOOL_KEYS | {"mask_keys", "reason"}):
            nested("universal", "policy", f"policy.{position}.{key}")
    for key in sorted(SELECTORS):
        nested("universal", "policy", "policy.rules[].match." + key)
    for key in ("default", "rules", "rules[].match", "rules[].set"):
        nested("universal", "policy", "policy." + key)

    for folder in (ROOT / "tests", ROOT / "packages/api-logger/tests"):
        for case in cases(
            unittest.defaultTestLoader.discover(
                str(folder),
                top_level_dir=str(ROOT)
                if folder.name == "tests" and folder.parent == ROOT
                else None,
            )
        ):
            method = getattr(case, getattr(case, "_testMethodName", ""), None)
            meta = getattr(method, "contract", None)
            if meta and meta["flag"].startswith("interaction."):
                interactions["cases"].append({"test_id": case.id(), **meta})
                module = sys.modules[case.__class__.__module__]
                interactions["levels"][meta["framework"]] = module.LEVELS
                continue
            if not meta:
                continue
            name = meta["flag"]
            namespace = (
                "integration"
                if name.startswith("instrument.")
                else "native"
                if name.startswith("DRF_")
                else "universal"
            )
            parent = name.split(".")[0]
            if parent not in manifests[namespace]:
                raise ValueError("unregistered contract: " + name)
            target = (
                manifests[namespace][parent]
                if name == parent
                else nested(namespace, parent, name)
            )
            aspects = [meta["aspect"], *meta.get("additional_aspects", [])]
            for aspect in aspects:
                if aspect in (
                    "adapter_behavior",
                    "service_behavior",
                    "nested_behavior",
                ):
                    aspect = "behavior"
                target["cases"].setdefault(meta["framework"], []).append(
                    {
                        "test_id": case.id(),
                        "aspect": aspect,
                        "protocol": meta.get(
                            "protocol",
                            "wsgi" if meta["framework"] == "flask" else "asgi",
                        ),
                    }
                )
                if namespace == "integration":
                    manifests[namespace][parent]["cases"].setdefault(
                        meta["framework"], []
                    ).append(target["cases"][meta["framework"]][-1])
    for namespace, manifest in manifests.items():
        for contract in manifest.values():
            for item in (contract, *contract["nested_contracts"].values()):
                refs = item["cases"].get("django", [])
                protocols = {ref["protocol"] for ref in refs}
                if (
                    namespace == "native"
                    and "service" in protocols
                    and protocols & {"wsgi", "asgi"}
                ):
                    # Request contracts require both HTTP protocols. Worker configuration
                    # is checked at service construction and used by both database adapters.
                    from verification.matrix import REQUIRED_ASPECTS

                    worker = (
                        contract["contract_id"]
                        == "native.DRF_API_LOGGER_DEFAULT_DATABASE"
                    )
                    item["protocol_requirements"] = {
                        "django": {
                            protocol: list(REQUIRED_ASPECTS)
                            if (protocol == "service") == worker
                            else ["behavior"]
                            for protocol in protocols
                        }
                    }
            for path, child in contract["nested_contracts"].items():
                if namespace in ("native", "universal"):
                    targets = (
                        ("flask", "fastapi") if namespace == "native" else ("django",)
                    )
                    for framework in targets:
                        if not any(
                            ref["aspect"] == "unsupported_rejection"
                            for ref in child["cases"].get(framework, [])
                        ):
                            raise ValueError(
                                f"Missing direct rejection test for {framework} {path}"
                            )
        MANIFESTS[namespace].write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )
    INTERACTIONS.write_text(json.dumps(interactions, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
