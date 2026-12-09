"""Deterministic pairwise configurations plus real-adapter response invariants."""

import json
import unittest
from dataclasses import fields
from itertools import combinations, product

from contract_fixtures import FrameworkFixture, json_body

from api_logger import LoggerConfig

# These are representative levels, not an enumeration of arbitrary user values.
LEVELS = {
    "enabled": (False, True),
    "capture_headers": (False, True),
    "capture_query": (False, True),
    "max_query_bytes": (4096, 8192),
    "max_query_fields": (10, 100),
    "capture_request_body": (False, True),
    "capture_response_body": (False, True),
    "capture_client_ip": (False, True),
    "max_request_body_bytes": (4096, 8192),
    "max_response_body_bytes": (4096, 8192),
    "sensitive_keys": ((), ("account",)),
    "sample_rate": (0.0, 1.0),
    "exclude_paths": ((), ("/echo/1",)),
    "exclude_path_prefixes": ((), ("/echo/",)),
    "methods": ((), ("GET",)),
    "status_codes": ((), (200,)),
    "enable_correlation": (False, True),
    "enable_logging_context": (False, True),
    "request_id_headers": (("X-Request-ID",), ("X-Other-ID",)),
    "trace_id_headers": (("traceparent",), ("X-Trace-ID",)),
    "generate_request_id": (False, True),
    "policy": (None, {"default": {"mask_keys": ["account"], "reason": "pairwise"}}),
    "max_header_count": (32, 64),
    "max_header_bytes": (4096, 8192),
    "max_metadata_chars": (128, 256),
    "max_json_depth": (8, 32),
    "max_json_nodes": (128, 4096),
    "queue_capacity": (2, 8),
    "queue_max_bytes": (16384, 32768),
    "capture_budget_bytes": (16384, 32768),
    "capture_max_age_seconds": (5.0, 10.0),
    "capture_max_buffers": (4, 8),
    "processing_concurrency": (1, 2),
    "max_event_bytes": (4096, 8192),
    "flush_timeout_seconds": (1.0, 2.0),
    "recovery_enabled": (False, True),
    "recovery_initial_backoff_seconds": (0.1, 0.2),
    "recovery_max_backoff_seconds": (1.0, 2.0),
    "worker_restart_limit": (1, 3),
    "worker_restart_window_seconds": (100.0, 300.0),
    "sink_stall_seconds": (5.0, 10.0),
}


def selected_levels():
    # Distinct nonzero GF(2) columns give every two-column combination.
    names = list(LEVELS)
    rows = []
    for row in range(64):
        levels = {
            name: (row & (column + 1)).bit_count() % 2
            for column, name in enumerate(names)
        }
        if not levels["enable_correlation"]:
            levels["enable_logging_context"] = 0
        rows.append(levels)
    # Repair pairs affected by the correlation prerequisite, deterministically.
    for left, right in combinations(names, 2):
        for a, b in product((0, 1), repeat=2):
            desired = {left: a, right: b}
            if (
                desired.get("enable_correlation") == 0
                and desired.get("enable_logging_context") == 1
            ):
                continue
            if any(
                all(row[name] == value for name, value in desired.items())
                for row in rows
            ):
                continue
            row = dict.fromkeys(names, 0)
            row.update(desired)
            if row["enable_logging_context"]:
                row["enable_correlation"] = 1
            rows.append(row)
    return rows


CASES = selected_levels()


class PairwiseContracts(unittest.TestCase):
    def test_coverage_of_all_permitted_pairs(self):
        self.assertEqual(set(LEVELS), {field.name for field in fields(LoggerConfig)})
        for left, right in combinations(LEVELS, 2):
            observed = {(row[left], row[right]) for row in CASES}
            wanted = set(product((0, 1), repeat=2))
            if (left, right) == ("enable_correlation", "enable_logging_context"):
                wanted.remove((0, 1))
            self.assertEqual(observed, wanted, (left, right))

    def exercise(self, framework, levels):
        options = {name: LEVELS[name][level] for name, level in levels.items()}
        fixture = FrameworkFixture(framework, options)
        try:
            fixture.request(
                body=json_body({"password": "pair-secret", "account": "opaque"}),
                path="/echo/1?token=pair-secret",
                headers={"Authorization": "pair-secret", "X-Request-ID": "pair-id"},
            )
            accepted = (
                options["enabled"]
                and options["sample_rate"] == 1
                and not any(
                    options[key]
                    for key in (
                        "methods",
                        "status_codes",
                        "exclude_paths",
                        "exclude_path_prefixes",
                    )
                )
            )
            if accepted:
                event = fixture.event()
                self.assertNotIn("pair-secret", json.dumps(event))
                self.assertEqual(event["status_code"], 201)
                for flag, key in (
                    ("capture_request_body", "request_body"),
                    ("capture_response_body", "response_body"),
                    ("capture_headers", "request_headers"),
                    ("capture_query", "query"),
                    ("capture_client_ip", "client_ip"),
                ):
                    self.assertEqual(key in event, options[flag])
            else:
                self.assertEqual(fixture.runtime.status()["accepted"], 0)
            fixture.assert_released(self)
            self.assertEqual(len(fixture.events), int(bool(accepted)))
        finally:
            fixture.finish()


def add_case(framework, index, levels):
    def test(self):
        self.exercise(framework, levels)

    test.__name__ = f"test_{framework}__pairwise_{index:03d}"
    test.contract = {
        "framework": framework,
        "flag": "interaction.pairwise",
        "aspect": "interaction",
        "levels": levels,
    }
    setattr(PairwiseContracts, test.__name__, test)


for _framework in ("flask", "fastapi"):
    for _index, _levels in enumerate(CASES):
        add_case(_framework, _index, _levels)
