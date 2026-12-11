Log your first Flask request
============================

.. meta::
   :description: Add JSON request logging to a Flask order endpoint, capture its response and verify that the pickup code is masked in terminal output.

Build a small Flask app that accepts an order, returns a receipt and writes a
JSON log to the server terminal. The log will show the item ordered and mask
the pickup code.

Install the packages
--------------------

Use Python 3.10 or newer. In a virtual environment, install Flask and the
logger. Flask support is included in ``drf-api-logger`` starting with 1.5.0.

.. code-block:: console

   python -m pip install "drf-api-logger>=1.5.0" Flask

To try the example from a 1.5.0 source checkout, run
``python -m pip install . Flask`` from the repository root.

Create the app
--------------

Save this as ``flask_app.py``.

.. code-block:: python

   from flask import Flask, request
   from api_logger import LoggerConfig, instrument, shutdown

   app = Flask(__name__)

   @app.post("/orders")
   def order():
       order_data = request.get_json()
       return {"item": order_data["item"], "status": "received"}, 201

   @app.get("/health")
   def health():
       return {"ok": True}

   config = LoggerConfig(
       capture_request_body=True,
       capture_response_body=True,
       max_request_body_bytes=1024,
       max_response_body_bytes=1024,
       sensitive_keys=("pickup_code",),
       capture_headers=True,
       exclude_paths=("/health",),
   )
   instrument(app, config=config)

   if __name__ == "__main__":
       try:
           app.run()
       finally:
           shutdown(app)

``instrument(app)`` recognizes the Flask instance and attaches the logger.
Body capture is off by default. Here it captures complete JSON bodies of up
to 1,024 bytes each. ``sensitive_keys`` adds the pickup code to the built-in
masking rules. ``capture_headers`` records request and response headers within
the configured limits, masking sensitive headers such as ``Authorization``.
Leave it off if you only need the request ID. Correlation reads that ID by default.

Send an order
-------------

Start the server with ``python flask_app.py``. In a second terminal, save this
sample as ``order.json``.

.. code-block:: json

   {"item":"notebook","pickup_code":"demo-only"}

Send the file with curl. In Windows PowerShell, use ``curl.exe``.

.. code-block:: console

   curl -i -H "Content-Type: application/json" -H "X-Request-ID: demo-flask-1" --data-binary "@order.json" http://127.0.0.1:5000/orders

The response has HTTP status ``201`` and body
``{"item":"notebook","status":"received"}``. The server prints one JSON event
to standard output. It includes the following fields.

.. code-block:: json

   {
     "framework": "flask",
     "method": "POST",
     "route": "/orders",
     "status_code": 201,
     "request_id": "demo-flask-1",
     "request_body": {"item": "notebook", "pickup_code": "***FILTERED***"},
     "response_body": {"item": "notebook", "status": "received"}
   }

The event also includes timing and header fields. For example,
``request_headers`` includes ``["Content-Type", "application/json"]``.
Run ``curl http://127.0.0.1:5000/health`` to see ``{"ok":true}``. Flask
serves it normally and the logger skips it because of ``exclude_paths``.

Press Ctrl+C to stop the example. In a production WSGI server, call
``shutdown(app)`` from each worker's exit hook so it can flush pending logs.
See :doc:`universal_logger` for all capture options and delivery limits.

Try every supported flag
------------------------

Save `order_logging.py <order_logging.py>`_ next to ``flask_app.py``. Replace
the original ``config = LoggerConfig(...)`` and ``instrument(app, ...)``
lines with the following. Keep the routes and shutdown code.

.. code-block:: python

   from api_logger import JsonConsoleSink
   from order_logging import order_config

   instrument(app, framework="flask", protocol="wsgi",
              config=order_config("/orders"), sink=JsonConsoleSink())

Restart the app. Repeat the POST above with ``?source=kiosk`` appended to
the URL. Look for the captured query, the original request ID and
``policy_reason`` set to ``order-created``. The pickup code stays masked.
To try filtering, change ``status_codes`` to ``(500,)`` and restart.
The same order still returns 201 and produces no request log.

Open the `complete Python example <order_logging.py>`_ to see the capture,
filtering, correlation, policy, queue and recovery flags. The HTML and PDF
guides also show the file inline. The byte and time limits are example values.
Global capture flags control what a policy can record. Rules use the route
template, apply in order and can add masking keys.

.. literalinclude:: order_logging.py
   :language: python
