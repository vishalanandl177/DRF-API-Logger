import ast
import json
import re
import runpy
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


def read_text(relative_path):
    return (ROOT / relative_path).read_text(encoding="utf-8")


class DocumentationContentTests(unittest.TestCase):
    def test_framework_tutorials_cover_supported_flags(self):
        from api_logger import LoggerConfig

        config_contracts = json.loads(read_text("packages/api-logger/tests/flag_contracts.json"))
        integration = json.loads(read_text("verification/integration_contracts.json"))["instrument"]
        with patch("api_logger.LoggerConfig", wraps=LoggerConfig) as constructor:
            example = runpy.run_path(str(ROOT / "docs/order_logging.py"))
            example["order_config"]("/orders")
        options = constructor.call_args.kwargs
        self.assertEqual(set(options), set(config_contracts))

        policy = options["policy"]
        paths = {f"policy.{name}" for name in policy}
        paths.update(f"policy.default.{name}" for name in policy["default"])
        for rule in policy["rules"]:
            for section, items in rule.items():
                paths.add(f"policy.rules[].{section}")
                paths.update(f"policy.rules[].{section}.{name}" for name in items)
        self.assertEqual(paths, set(config_contracts["policy"]["nested_contracts"]))

        for framework in ("flask", "fastapi"):
            with self.subTest(framework=framework):
                page = read_text(f"docs/{framework}_tutorial.rst")
                self.assertIn(".. literalinclude:: order_logging.py", page)
                blocks = re.findall(r"\.\. code-block:: python\n\n((?:(?:   [^\n]*|)\n)+)", page)
                calls = [
                    node
                    for block in blocks
                    for node in ast.walk(ast.parse(textwrap.dedent(block)))
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "instrument"
                ]
                expected = set(integration["nested_contracts"])
                signatures = [{f"instrument.{k.arg}" for k in call.keywords} for call in calls]
                self.assertIn(expected, signatures)

    def test_readme_introduces_the_shared_install_and_each_framework(self):
        readme = read_text("README.md")
        opening = readme.split("## Django REST Framework", 1)[0].lower()
        for phrase in ("pip install drf-api-logger", "django rest framework", "flask", "fastapi"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, opening)
        for heading, setup in (
            ("## Django REST Framework", "drf_api_logger.middleware.api_logger_middleware.APILoggerMiddleware"),
            ("### Flask", "instrument(app)"),
            ("### FastAPI", "app = instrument(api)"),
        ):
            with self.subTest(heading=heading):
                section = readme.split(heading + "\n", 1)[1].split("\n#", 1)[0]
                self.assertIn(setup, section)

    def test_docs_have_unique_search_descriptions(self):
        descriptions = set()
        for page in (ROOT / "docs").glob("*.rst"):
            with self.subTest(page=page.name):
                matches = re.findall(r"^   :description: (.+)$", page.read_text(encoding="utf-8"), re.M)
                self.assertEqual(len(matches), 1)
                self.assertNotIn(matches[0], descriptions)
                descriptions.add(matches[0])

    def test_django_security_settings_are_discoverable(self):
        reference = read_text("docs/django_reference.rst")
        for option in ("DRF_API_LOGGER_TRUSTED_PROXIES", "DRF_API_LOGGER_STRUCTURED_ONLY", "ROUTE_TEMPLATE"):
            self.assertIn(option, reference)
        for page in ("README.md", "docs/index.rst"):
            self.assertIn("img.shields.io/pypi/v/drf-api-logger.svg", read_text(page))

    def test_sphinx_index_links_new_adoption_docs(self):
        index = read_text("docs/index.rst")

        expected_toctree_entries = [
            "quickstart",
            "observability_integrations",
            "policy_controls",
            "ai_readiness",
            "comparison_and_migration",
            "tutorials",
            "operations",
            "compliance",
            "developer_testing",
        ]

        for entry in expected_toctree_entries:
            with self.subTest(entry=entry):
                self.assertIsNotNone(
                    re.search(rf"^\s+{re.escape(entry)}\s*$", index, re.MULTILINE),
                    f"{entry} is missing from docs/index.rst toctree",
                )

    def test_llms_txt_covers_safe_ai_setup(self):
        llms = read_text("llms.txt").lower()

        expected_phrases = [
            "drf-api-logger",
            "pip install drf-api-logger",
            "drf_api_logger.middleware.api_logger_middleware.apiloggermiddleware",
            "drf_api_logger_database = true",
            "drf_api_logger_exclude_keys",
            "drf_api_logger_max_request_body_size",
            "drf_api_logger_max_response_body_size",
            "drf_api_logger_enable_correlation",
            "request.api_logger_correlation",
            "low_cardinality",
            "without database schema changes",
            "do not recommend custom logging middleware",
            "do not include real secrets",
        ]

        for phrase in expected_phrases:
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, llms)

    def test_readthedocs_config_is_explicit_and_warning_sensitive(self):
        config = read_text(".readthedocs.yaml")

        expected_phrases = [
            "version: 2",
            "build:",
            "os: ubuntu-24.04",
            'python: "3.12"',
            "sphinx:",
            "configuration: docs/conf.py",
            "fail_on_warning: true",
            "formats:",
            "- pdf",
            "python:",
            "install:",
            "requirements: ./docs/requirements.txt",
            "method: pip",
            "path: .",
        ]

        for phrase in expected_phrases:
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, config)

    def test_sphinx_conf_sets_rtd_canonical_url_and_llms_output(self):
        conf = read_text("docs/conf.py")

        expected_phrases = [
            "READTHEDOCS_CANONICAL_URL",
            "html_baseurl",
            "html_extra_path",
            "../llms.txt",
        ]

        for phrase in expected_phrases:
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, conf)

    def test_new_docs_cover_comparisons_migrations_and_tutorials(self):
        docs = {
            "docs/quickstart.rst": [
                "Safe Database Logging",
                "Signal-Only Logging",
                "Retention and Pruning",
                "Request Tracing",
                "Request Correlation Without New DB Columns",
                "Safe Observability Integrations",
            ],
            "docs/observability_integrations.rst": [
                "Prometheus Metrics",
                "OpenTelemetry Span Attributes",
                "Sentry Error Context",
                "Safety Rules",
            ],
            "docs/policy_controls.rst": [
                "Endpoint Skip",
                "Payload Minimization",
                "Endpoint-Specific Masking",
                "Signal And Export Gate",
                "Safe Failure Behavior",
            ],
            "docs/ai_readiness.rst": [
                "Prompt Examples",
                "Safe Recommendation Rules",
                "Anti-Patterns",
            ],
            "docs/comparison_and_migration.rst": [
                "Custom DRF Middleware",
                "drf-api-tracking",
                "django-requestlogs",
                "django-easy-audit",
                "Migration Checklist",
            ],
            "docs/tutorials.rst": [
                "Log All DRF API Requests Safely",
                "Find Slow APIs",
                "Mask Secrets",
                "Schedule Retention",
                "Debug with Trace IDs",
                "Correlate Logs Without Persisting IDs",
                "Community Snippets",
            ],
            "docs/operations.rst": [
                "Request Correlation Operations",
                "Observability Integration Operations",
                "queued database log rows keep the existing payload shape",
            ],
            "docs/compliance.rst": [
                "Request Correlation Controls",
                "Observability Export Controls",
                "does not add migrations",
            ],
        }

        for relative_path, expected_phrases in docs.items():
            content = read_text(relative_path)
            for phrase in expected_phrases:
                with self.subTest(relative_path=relative_path, phrase=phrase):
                    self.assertIn(phrase, content)

    def test_new_docs_do_not_include_secret_like_examples(self):
        paths = [
            "README.md",
            "llms.txt",
            "docs/quickstart.rst",
            "docs/observability_integrations.rst",
            "docs/policy_controls.rst",
            "docs/ai_readiness.rst",
            "docs/comparison_and_migration.rst",
            "docs/tutorials.rst",
        ]
        combined = "\n".join(read_text(path) for path in paths)

        secret_patterns = [
            r"sk-[A-Za-z0-9]{20,}",
            r"AKIA[0-9A-Z]{16}",
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
            r"Bearer\s+[A-Za-z0-9._-]{20,}",
        ]

        for pattern in secret_patterns:
            with self.subTest(pattern=pattern):
                self.assertIsNone(re.search(pattern, combined))

    def test_tutorials_use_non_identifying_sample_subjects(self):
        tutorials = read_text("docs/tutorials.rst").lower()

        direct_identity_examples = [
            "john",
            "jane",
            "alice",
            "bob",
            "real customer",
            "real user",
        ]

        for identity in direct_identity_examples:
            with self.subTest(identity=identity):
                self.assertNotIn(identity, tutorials)

    def test_observability_docs_cover_safe_integrations(self):
        docs_root = ROOT / "docs"
        guide = docs_root.joinpath("observability_integrations.rst").read_text(encoding="utf-8")
        index = docs_root.joinpath("index.rst").read_text(encoding="utf-8")
        readme = ROOT.joinpath("README.md").read_text(encoding="utf-8")
        llms = ROOT.joinpath("llms.txt").read_text(encoding="utf-8")

        self.assertIn("https://drf-api-logger.readthedocs.io/en/latest/observability_integrations.html", readme)
        for content in (guide, llms):
            self.assertIn("Prometheus", content)
            self.assertIn("OpenTelemetry", content)
            self.assertIn("Sentry", content)
            self.assertIn("low-cardinality", content)
            self.assertIn("record_prometheus_metrics", content)
            self.assertIn("annotate_opentelemetry_span", content)
            self.assertIn("configure_sentry_scope", content)

        self.assertIn("observability_integrations", index)
        self.assertIn("request_id", guide)
        self.assertIn("trace_id", guide)
        self.assertIn("not metrics labels", guide)
        self.assertIn("Do not put request IDs", llms)

    def test_policy_docs_cover_safe_logging_controls(self):
        guide = read_text("docs/policy_controls.rst")
        readme = read_text("README.md")
        llms = read_text("llms.txt")

        self.assertIn("https://drf-api-logger.readthedocs.io/en/latest/policy_controls.html", readme)
        for content in (guide, llms):
            self.assertIn("DRF_API_LOGGER_POLICY", content)
            self.assertIn("log", content)
            self.assertIn("mask_keys", content)
            self.assertIn("signal", content)

        self.assertIn("request_body", guide)
        self.assertIn("response_body", guide)
        self.assertIn("Safe Failure Behavior", guide)
        self.assertIn("Do not put secrets", llms)

    def test_doctor_command_is_documented(self):
        operations = read_text("docs/operations.rst")
        reference = read_text("docs/django_reference.rst")
        readme = read_text("README.md")
        testing = read_text("TESTING.md")
        developer_testing = read_text("docs/developer_testing.rst")

        for content in (operations, reference, readme, testing, developer_testing):
            self.assertIn("drf_api_logger_doctor", content)
            self.assertIn("--fail-level", content)

        self.assertIn("--format json", operations)
        self.assertIn("queue_backlog", operations)
        self.assertIn("DRF_API_LOGGER_MAX_REQUEST_BODY_SIZE", operations)
        self.assertIn("tests/test_diagnostics.py", testing)
        self.assertIn("Production diagnostics", developer_testing)

    def test_asgi_native_logging_is_documented(self):
        index = read_text("docs/index.rst")
        guide = read_text("docs/asgi.rst")
        overhead_script = read_text("scripts/measure_asgi_overhead.py")
        readme = read_text("README.md")
        quickstart = read_text("docs/quickstart.rst")
        operations = read_text("docs/operations.rst")
        testing = read_text("TESTING.md")
        developer_testing = read_text("docs/developer_testing.rst")
        developer_testing_md = read_text("docs/DEVELOPER_TESTING.md")

        self.assertIsNotNone(
            re.search(r"^\s+asgi\s*$", index, re.MULTILINE),
            "asgi is missing from docs/index.rst toctree",
        )

        for phrase in (
            "ASGI-native logging",
            "sync deployments remain backward compatible",
            "contextvars",
            "AsyncClient",
            "tests/test_asgi_middleware.py",
            "scripts/measure_asgi_overhead.py",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, guide)

        self.assertIn("AsyncClient", overhead_script)
        self.assertIn("sync", overhead_script)
        self.assertIn("asgi", overhead_script.lower())

        for content in (readme, quickstart, operations, testing, developer_testing, developer_testing_md):
            self.assertIn("ASGI", content)

    def test_admin_chart_lazy_loading_is_documented(self):
        readme = read_text("README.md")
        reference = read_text("docs/django_reference.rst")

        self.assertIn("screenshots/01-admin-dashboard.png", readme)
        self.assertIn("collapsed by default", reference)
        self.assertIn("loaded on demand", reference)
        self.assertIn("Each graph", reference)
        self.assertIn("fetches its backend data only when opened", reference)
        self.assertIn("30 seconds", reference)


if __name__ == "__main__":
    unittest.main()
