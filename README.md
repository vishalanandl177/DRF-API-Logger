# DRF API Logger for Django, Flask and FastAPI

See which API endpoint was called, how long it took, and what status code it returned.
In Django REST Framework (DRF), you can search those requests in Django admin.
In Flask and FastAPI, each request produces a JSON log in your server's output.

## Install

Version 1.5.0 adds Flask and FastAPI support to the existing Python 3.10+ package.
Install it in the environment where your application runs.

```bash
pip install drf-api-logger
```

To try this version from a source checkout, run `python -m pip install .` at
the repository root.

Choose your framework below. An existing DRF project keeps its middleware and
settings. For Flask or FastAPI, pass the application to `instrument()` once
during setup. It recognizes the actual app even when several frameworks are installed.

[Django REST Framework](#django-rest-framework) · [Flask](#flask) · [FastAPI](#fastapi) · [Feature comparison](#feature-support-by-framework)

## Django REST Framework

Add the logger to the existing lists in `settings.py` and enable database logging.

```python
INSTALLED_APPS += ["drf_api_logger"]
MIDDLEWARE += ["drf_api_logger.middleware.api_logger_middleware.APILoggerMiddleware"]

DRF_API_LOGGER_DATABASE = True
```

Create the log table, then send a request to an API endpoint in your project.

```bash
python manage.py migrate
```

Sign in to Django admin and open **API Logs** to inspect the request. For a production
setup, choose which fields to mask, set body size limits and decide how long to keep
logs. Upgrading older, large MySQL or MariaDB log tables takes additional planning.
[Django settings and examples](docs/quickstart.rst) · [Database upgrades](docs/operations.rst#upgrading-large-mysql-or-mariadb-log-tables)

## Flask and FastAPI quick start

Use your project's usual framework. To try the examples from scratch, install Flask
or FastAPI as shown below. Both use the same logger you installed above.
Its existing Django, Django REST Framework and bleach dependencies are included
for DRF compatibility. Running a Flask or FastAPI app requires no Django settings
or database migrations.

### Flask

Save this as `flask_app.py`. The logger attaches to the Flask app in place.

```python
from flask import Flask
from api_logger import instrument

app = Flask(__name__)

@app.get("/hello")
def hello():
    return {"message": "hello"}

instrument(app)
```

```bash
python -m pip install flask
python -m flask --app flask_app:app run
```

Open <http://127.0.0.1:5000/hello>. You'll see `{"message":"hello"}` in the
browser and a JSON request log in the terminal.

### FastAPI

Save this as `fastapi_app.py`. Define your routes first, then serve the app that
`instrument()` returns.

```python
from fastapi import FastAPI
from api_logger import instrument

api = FastAPI()

@api.get("/hello")
async def hello():
    return {"message": "hello"}

app = instrument(api)
```

```bash
python -m pip install fastapi uvicorn
python -m uvicorn fastapi_app:app
```

Open <http://127.0.0.1:8000/hello>. You'll see the same response and a JSON
request log. Body capture is off by default for both Flask and FastAPI.
[Capture options, output and shutdown](docs/universal_logger.rst)

## Feature support by framework

| Feature | Django REST Framework | Flask | FastAPI |
|---|---|---|---|
| Connect the logger | Django middleware on WSGI or ASGI | `instrument(app)` on WSGI | `instrument(api)` on ASGI |
| Request method, status and duration | Yes | Yes | Yes |
| Request and response bodies | JSON and configured text types | JSON, opt-in | JSON, opt-in |
| Sensitive field masking | Built-in and custom keys | Built-in and custom keys | Built-in and custom keys |
| Filtering and route rules | Method, status, URL name, namespace and callbacks | Method, status, path and path prefix | Same as Flask |
| Request IDs and trace IDs | Opt-in | On by default | On by default |
| Where logs go | Database, signal listeners or both | JSON to stdout, Python logger or callback | Same as Flask |
| Background queue | Database batches, optional byte limit | Event and byte limits | Event and byte limits |
| Admin search, charts, CSV and retention | Yes | No | No |
| SQL profiling and slow API diagnosis | Yes | No | No |
| Built-in Prometheus metrics and security signals | Opt-in | No | No |

Tests cover 222 settings, option values and integrations on each framework.
DRF supports 152 entries and rejects 70. Flask and FastAPI each support 75 and
reject 147. All 666 checks passed. [Flag verification and benchmarks](docs/framework_certification.rst)

## In production

- **Django.** Inspect a slow request in admin or enable SQL profiling to find repeated
  queries. Set a retention period for stored logs. Check the configuration with
  `python manage.py drf_api_logger_doctor --fail-level warning`. [Operations guide](docs/operations.rst)
- **Flask and FastAPI.** A background worker writes logs. If output stalls and the
  queue fills, the logger counts dropped events. Use `get_status(app)` to monitor
  delivery. Call `shutdown(app)` from the Flask worker's exit hook. For FastAPI,
  serve the returned app with ASGI lifespan enabled. [Adapter guide](docs/universal_logger.rst)
- **Performance.** In the reference benchmarks, metadata logging reduced peak
  throughput by 22% to 26% for Flask and 16% to 20% for FastAPI. Native Django was
  compared with the previous release on both WSGI and ASGI. [Measurements and test conditions](docs/framework_certification.rst)

### Django admin screenshots

![Django admin dashboard showing API request and response statistics](https://raw.githubusercontent.com/vishalanandl177/DRF-API-Logger/main/screenshots/01-admin-dashboard.png)

[Browse API logs](screenshots/02-api-logs-list.png) · [Masked request data](screenshots/06-api-log-detail-echo-masked.png) · [Slow SQL](screenshots/03-api-log-detail-slow-sql.png) · [Repeated queries](screenshots/05-api-log-detail-n-plus-one.png) · [Middleware timing](screenshots/04-api-log-detail-login-masked.png)

## Documentation and support

- **Django configuration** covers signal-only logging, correlation IDs, masking and
  endpoint rules. [Quickstart](docs/quickstart.rst) · [Endpoint policies](docs/policy_controls.rst) · [Upgrade guide](docs/universal_migration.rst)
- **Django integrations** cover Prometheus, OpenTelemetry and Sentry. [Integration examples](docs/observability_integrations.rst)
- **More examples** include Flask and FastAPI app factories and Django tutorials.
  [Runnable examples](examples/universal) · [Tutorials](docs/tutorials.rst) · [Full documentation](https://drf-api-logger.readthedocs.io/en/latest/)
- **Project support** includes a maintainer's production guide and community discussion.
  [CodersSecret guide](https://coderssecret.com/blog/drf-api-logger-django-rest-framework) · [Report an issue](https://github.com/vishalanandl177/DRF-API-Logger/issues) · [Discord](https://discord.gg/eeYansFDCT) · [Support maintenance](https://buymeacoffee.com/riptechlead)

[Contributing](CONTRIBUTING.md) · [Testing](TESTING.md) · [Apache 2.0 license](LICENSE)
