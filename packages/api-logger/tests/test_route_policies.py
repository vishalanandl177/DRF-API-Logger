import unittest

from api_logger import CallbackSink, LoggerConfig, instrument, shutdown


class RoutePolicies(unittest.TestCase):
    def test_flask_early_response_uses_matched_rule(self):
        from flask import Flask

        app = Flask(__name__)
        events = []

        @app.before_request
        def early_response():
            return {"label": "demo"}, 202

        @app.get("/items/<int:item>")
        def item(item):
            self.fail("the before_request hook handles this request")

        config = LoggerConfig(
            capture_response_body=True,
            policy={
                "rules": [
                    {
                        "match": {"route": "/items/<int:item>"},
                        "set": {"mask_keys": ["label"]},
                    }
                ]
            },
        )
        instrument(app, config=config, sink=CallbackSink(events.append))
        self.addCleanup(shutdown, app)
        response = app.test_client().get("/items/42", buffered=True)
        self.assertEqual(
            (response.status_code, response.json), (202, {"label": "demo"})
        )
        shutdown(app)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["route"], "/items/<int:item>")
        self.assertEqual(events[0]["response_body"], {"label": "***FILTERED***"})

    def test_fastapi_reused_included_router_applies_each_prefix_policy(self):
        from fastapi import APIRouter, FastAPI
        from starlette.testclient import TestClient

        api = FastAPI()
        items = APIRouter()
        group = APIRouter()
        events = []

        @items.get("/items/{item}")
        def item(item: int):
            return {"label": "demo", "item": item}

        group.include_router(items, prefix="/v1")
        api.include_router(group, prefix="/hidden")
        api.include_router(group, prefix="/visible")
        hidden = "/hidden/v1/items/{item}"
        visible = "/visible/v1/items/{item}"
        config = LoggerConfig(
            capture_response_body=True,
            policy={
                "rules": [
                    {"match": {"route": hidden}, "set": {"log": False}},
                    {"match": {"route": visible}, "set": {"mask_keys": ["label"]}},
                ]
            },
        )
        app = instrument(api, config=config, sink=CallbackSink(events.append))
        with TestClient(app) as client:
            for prefix in ("/hidden", "/visible"):
                response = client.get(prefix + "/v1/items/42")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {"label": "demo", "item": 42})
        self.assertEqual([event["route"] for event in events], [visible])
        self.assertEqual(
            events[0]["response_body"], {"label": "***FILTERED***", "item": 42}
        )
