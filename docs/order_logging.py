"""Example configuration for the Flask and FastAPI order tutorials."""

from api_logger import LoggerConfig


def order_config(route):
    return LoggerConfig(
        # Log all eligible requests during this demo. Use 0.1 to sample 10%.
        enabled=True,
        sample_rate=1.0,
        methods=("POST", "PUT"),
        status_codes=(201, 400, 422, 500),
        exclude_paths=("/health",),
        exclude_path_prefixes=("/internal/",),

        # Capture complete JSON and mask application-specific fields.
        capture_request_body=True,
        capture_response_body=True,
        max_request_body_bytes=4096,
        max_response_body_bytes=4096,
        max_json_depth=16,
        max_json_nodes=512,
        sensitive_keys=("pickup_code",),

        # Include bounded headers and query pairs, and the direct peer's IP.
        capture_headers=True,
        max_header_count=32,
        max_header_bytes=8192,
        capture_query=True,
        max_query_bytes=1024,
        max_query_fields=16,
        capture_client_ip=True,
        max_metadata_chars=256,

        # Reuse a caller's ID or generate one. Expose it via get_context().
        enable_correlation=True,
        request_id_headers=("X-Request-ID", "X-Order-Request-ID"),
        generate_request_id=True,
        trace_id_headers=("traceparent",),
        enable_logging_context=True,

        # Keep error metadata. Allow more detail for successful order creation.
        policy={
            "default": {
                "log": True, "headers": False, "query": False, "client_ip": False,
                "request_body": False, "response_body": False,
                "mask_keys": ["customer_email"], "reason": "metadata",
            },
            "rules": [
                {
                    "match": {"method": "POST", "route": route, "status_code": 201},
                    "set": {
                        "headers": True, "query": True, "client_ip": True,
                        "request_body": True, "response_body": True,
                        "mask_keys": ["customer_phone"], "reason": "order-created",
                    },
                },
                {
                    "match": {"methods": ["POST", "PUT"], "routes": [route],
                              "status_classes": ["4xx", "5xx"]},
                    "set": {"reason": "order-error"},
                },
                {
                    "match": {"path_prefix": "/drafts/", "status_class": "4xx",
                              "status_codes": [400, 422]},
                    "set": {"log": False},
                },
            ],
        },

        # Bound capture memory, simultaneous buffers and processing per worker.
        capture_budget_bytes=512 * 1024,
        capture_max_buffers=32,
        capture_max_age_seconds=3.0,
        processing_concurrency=2,

        # Limit encoded event size and pending output. Allow a bounded flush.
        max_event_bytes=32 * 1024,
        queue_capacity=128,
        queue_max_bytes=1024 * 1024,
        flush_timeout_seconds=2.0,

        # Probe future delivery after a failure. Limit worker restarts.
        recovery_enabled=True,
        recovery_initial_backoff_seconds=0.5,
        recovery_max_backoff_seconds=10.0,
        worker_restart_limit=3,
        worker_restart_window_seconds=60.0,
        sink_stall_seconds=5.0,  # Mark slow output in health diagnostics.
    )
