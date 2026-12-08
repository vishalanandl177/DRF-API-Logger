# Universal API Logger

Development preview, built locally from this repository. The distribution name
is provisional and is not an instruction to install an unrelated public package.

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
immediate size validation. Performance certification remains incomplete.

See the repository's `docs/universal_logger.rst` for lifecycle, configuration,
privacy, compatibility and operational limitations. Public release remains gated
on the validation and project-ownership checks in the implementation plan.
