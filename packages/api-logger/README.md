# Universal API Logger

`drf-api-logger-core` 1.5.0 provides request logging for Flask and FastAPI
without a Django dependency. The matching wheel is included in the project's
GitHub Release when published. To install from this repository:

```bash
python -m pip install ./packages/api-logger
```

```python
from api_logger import instrument, LoggerConfig
app = instrument(app, config=LoggerConfig())
```

Recognized Flask, FastAPI and Starlette application instances select their adapter
once during setup. Generic applications require `protocol="asgi"` or `"wsgi"`.
Django uses its existing native configuration. No framework is imported by the
base package. Payload capture is off by default. Output is JSON on stdout from a
bounded background worker. Failed events are counted and discarded, never replayed.

Metadata-only requests freeze their event at response completion and encode it
on the delivery worker within the queue byte budget. Small event limits retain
immediate size validation.

Use ASGI lifespan for FastAPI and call `shutdown(app)` in the WSGI worker
shutdown hook for Flask. Monitor `get_status(app)` for failed and dropped
events. The repository's `docs/universal_logger.rst` covers configuration and
shutdown. `docs/framework_certification.rst` reports observed throughput and latency.
