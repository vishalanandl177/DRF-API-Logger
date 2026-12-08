"""Native scalar passthrough must keep its legacy zero-configuration-work path."""

from unittest.mock import patch

from django.test import SimpleTestCase

from drf_api_logger.utils import mask_sensitive_data


class MaskingFastPath(SimpleTestCase):
    def test_empty_containers_and_urls_without_assignments_skip_key_resolution(self):
        with patch(
            "drf_api_logger.utils._get_sensitive_keys",
            side_effect=AssertionError("unnecessary key resolution"),
        ):
            for value in ({}, []):
                masked = mask_sensitive_data(value)
                self.assertEqual(masked, value)
                self.assertIsNot(masked, value)
            for value in ("https://example.test/items/42", "/items?no-value", "plain"):
                self.assertIs(
                    mask_sensitive_data(value, mask_api_parameters=True), value
                )

    def test_scalar_passthrough_does_not_resolve_mask_keys(self):
        for value in (None, False, 0, 1.5, "plain", b"bytes", ("tuple",)):
            with (
                self.subTest(value=value),
                patch(
                    "drf_api_logger.utils._get_sensitive_keys",
                    side_effect=AssertionError(
                        "scalar passthrough resolved masking settings"
                    ),
                ),
            ):
                self.assertIs(mask_sensitive_data(value), value)

    def test_url_and_nested_keys_still_use_live_masking_settings(self):
        for keys in (["private"], ["other"]):
            with patch(
                "drf_api_logger.utils._get_sensitive_keys", return_value=keys
            ) as lookup:
                self.assertEqual(
                    mask_sensitive_data(
                        {"private": "value", "items": [{"other": "nested"}]}
                    ),
                    {
                        "private": "***FILTERED***" if "private" in keys else "value",
                        "items": [
                            {"other": "***FILTERED***" if "other" in keys else "nested"}
                        ],
                    },
                )
                lookup.assert_called_once_with(None)
            with patch("drf_api_logger.utils._get_sensitive_keys", return_value=keys):
                self.assertEqual(
                    mask_sensitive_data("/?private=value", True),
                    "/?private=" + ("***FILTERED***" if "private" in keys else "value"),
                )
