Log a FastAPI request and response
==================================

.. meta::
   :description: Instrument a FastAPI order endpoint, serve it with Uvicorn, mask JSON fields and use a request ID to find the matching log event.

Build a small order API that writes one JSON log event per request. You will
mask a pickup code and use a request ID to find the event for a specific order.

Install and run the app
-----------------------

In an empty directory, use Python 3.10 or later to create an environment with
``python -m venv .venv``. Activate it with ``source .venv/bin/activate`` on
macOS or Linux, or ``.\.venv\Scripts\Activate.ps1`` in Windows PowerShell.
Install FastAPI, Uvicorn and the logger.

.. code-block:: bash

   python -m pip install "drf-api-logger>=1.5.0" fastapi uvicorn

To use a checkout of version 1.5.0, run ``python -m pip install . fastapi
uvicorn`` from the repository root. Save the following as ``fastapi_app.py``
in your example directory.

.. code-block:: python

   from fastapi import FastAPI
   from pydantic import BaseModel

   from api_logger import LoggerConfig, get_context, instrument

   api = FastAPI()


   class Order(BaseModel):
       item: str
       pickup_code: str


   @api.post("/orders/{order_id}", status_code=201)
   async def place_order(order_id: int, order: Order):
       return {
           "order_id": order_id,
           "item": order.item,
           "request_id": get_context()["request_id"],
       }


   app = instrument(
       api,
       config=LoggerConfig(
           capture_request_body=True,
           capture_response_body=True,
           max_request_body_bytes=4096,
           max_response_body_bytes=4096,
           sensitive_keys=("pickup_code",),
           enable_logging_context=True,
       ),
   )

Register your routes before calling ``instrument(api)``. Uvicorn serves the
returned ``app``, and its lifespan events start and stop the logger.

.. code-block:: bash

   python -m uvicorn fastapi_app:app --lifespan on --no-access-log

Send an order and read the log
------------------------------

Create ``order.json`` in the same directory with this sample data.

.. code-block:: json

   {"item":"notebook","pickup_code":"demo-123"}

Open a second terminal in that directory and run this command. In Windows
PowerShell, use ``curl.exe`` for the executable name.

.. code-block:: bash

   curl -i -H "Content-Type: application/json" -H "X-Request-ID: order-demo-42" --data-binary "@order.json" http://127.0.0.1:8000/orders/42

The API returns HTTP 201 and this body. The handler reads the incoming request
ID using ``get_context()`` and includes it in the response.

.. code-block:: json

   {"order_id":42,"item":"notebook","request_id":"order-demo-42"}

In the Uvicorn terminal, the logger prints a JSON event to standard output.
These are the fields to look for.

.. code-block:: json

   {
     "framework": "fastapi",
     "method": "POST",
     "route": "/orders/{order_id}",
     "status_code": 201,
     "request_id": "order-demo-42",
     "request_body": {"item": "notebook", "pickup_code": "***FILTERED***"},
     "response_body": {"order_id": 42, "item": "notebook", "request_id": "order-demo-42"}
   }

The 4 KiB limits apply to captured log bodies. If a body exceeds its limit,
the logger omits that body and the API can still process the order. Press
Ctrl+C to stop Uvicorn. See :doc:`universal_logger` for capture rules and
output options.

Try every supported flag
------------------------

Save `order_logging.py <order_logging.py>`_ next to ``fastapi_app.py``.
Replace the original ``app = instrument(...)`` block below the route with
this code. Keep serving the returned ``app`` with Uvicorn.

.. code-block:: python

   from api_logger import JsonConsoleSink
   from order_logging import order_config

   app = instrument(api, framework="fastapi", protocol="asgi",
                    config=order_config("/orders/{order_id}"), sink=JsonConsoleSink())

Restart Uvicorn and repeat the POST above with ``?source=kiosk`` appended to
the URL. The success event includes the captured query and
``policy_reason`` set to ``order-created``. To try the error rule, send
``{"item":"notebook"}`` as the request body. FastAPI returns 422 for the
missing pickup code. The logger records ``order-error`` and omits both bodies.

Open the `complete Python example <order_logging.py>`_ to see the same capture,
filtering, correlation, policy, queue and recovery flags available to Flask.
The HTML and PDF guides also show the file inline. The route
selector takes FastAPI's template ``/orders/{order_id}``. The resource
limits illustrate per-worker settings you can adjust for your deployment.

.. literalinclude:: order_logging.py
   :language: python
