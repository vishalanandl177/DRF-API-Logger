"""Valid native option shapes for the Flask and FastAPI configuration boundary."""

DECISIONS = {
    "log": False,
    "database": False,
    "signal": False,
    "headers": False,
    "request_body": False,
    "response_body": False,
    "mask_keys": ["account"],
    "reason": "unit-test",
    "policy_error": True,
}

SELECTORS = {
    "method": "POST",
    "route": "/echo/<int:item>",
    "url_name": "echo",
    "namespace": "example",
    "app_name": "example",
    "view_name": "example:echo",
    "status_code": 201,
    "status_class": "2xx",
}


def actor_type(*args, **kwargs):
    return {"actor_type": "user"}


def business_action(*args, **kwargs):
    return {"business_action": "read"}


def resource_type(*args, **kwargs):
    return {"resource_type": "account"}


def flow_name(*args, **kwargs):
    return {"flow_name": "lookup"}


def is_sensitive_route(*args, **kwargs):
    return {"is_sensitive_route": True}


def native_examples():
    policy = {
        "default": {"default": {"log": False}},
        "rules": {"rules": [{"method": "POST", "log": False}]},
    }
    for key, value in DECISIONS.items():
        policy["default." + key] = {"default": {key: value}}
        policy["rules[]." + key] = {"rules": [{key: value}]}
    for key, value in SELECTORS.items():
        plural = "status_classes" if key == "status_class" else key + "s"
        policy["rules[]." + key] = {"rules": [{key: value, "log": False}]}
        policy["rules[]." + plural] = {"rules": [{plural: [value], "log": False}]}
    policy["rules[].path_prefix"] = {"rules": [{"path_prefix": "/echo/", "log": False}]}
    callbacks = (
        actor_type,
        business_action,
        resource_type,
        flow_name,
        is_sensitive_route,
    )
    labels = (
        "method route view_name url_name app_name namespace status_code status_class "
        "exception_class auth_scheme reason severity category rule_id event_type attack_type "
        "location payload queue_name worker_name outcome feature storage_backend "
        "throttle_scope renderer middleware_name logging_enabled"
    ).split()
    rules = (
        "admin_probe auth_abuse business_logic_hooks data_exfiltration object_id_enumeration "
        "payload_attack_patterns resource_abuse route_scan token_abuse"
    ).split()
    return {
        "DRF_API_LOGGER_METRICS_EXPORTER": {k: k for k in ("none", "prometheus")},
        "DRF_API_LOGGER_PATH_TYPE": {
            k: k for k in ("ABSOLUTE", "RAW_URI", "FULL_PATH", "ROUTE_TEMPLATE")
        },
        "DRF_API_LOGGER_METRICS_LABELS": {k: [k] for k in labels},
        "DRF_API_LOGGER_METRICS_GROUPS": {
            k: [k] for k in ("api", "logger", "pipeline", "profiling", "security")
        },
        "DRF_API_LOGGER_POLICY": policy,
        "DRF_API_LOGGER_SECURITY_RULES": {
            k: {k: k == "business_logic_hooks"} for k in rules
        },
        "DRF_API_LOGGER_SECURITY_ACTOR_TRACKING": {
            "enabled": {"enabled": True},
            "strategy": {"strategy": "hmac_fingerprint"},
            **{
                k: {k: True}
                for k in ("include_ip", "include_user_id", "include_user_agent_family")
            },
        },
        "DRF_API_LOGGER_SECURITY_BODY_INSPECTION": {
            "enabled": {"enabled": True},
            "max_body_bytes": {"max_body_bytes": 256},
            "inspect_request_body": {"inspect_request_body": True},
            "inspect_response_body": {"inspect_response_body": True},
        },
        "DRF_API_LOGGER_SECURITY_CONTEXT_GETTER": {
            func.__name__: f"{__name__}.{func.__name__}" for func in callbacks
        },
    }
