.. _drf-api-logger:

API request logging for Django REST Framework, Flask and FastAPI
================================================================

.. meta::
   :description: Set up request and response logging in Django REST Framework, Flask or FastAPI. Choose a framework tutorial and find settings for masking, storage and monitoring.

.. only:: html

   .. image:: https://img.shields.io/pypi/v/drf-api-logger.svg
      :target: https://pypi.org/project/drf-api-logger/
      :alt: Published PyPI version
   .. image:: https://static.pepy.tech/personalized-badge/drf-api-logger?period=total&units=none&left_color=black&right_color=orange&left_text=Downloads%20Total
      :target: https://pepy.tech/project/drf-api-logger
      :alt: Downloads
   .. image:: https://img.shields.io/badge/license-Apache%202.0-red.svg
      :target: https://opensource.org/licenses/Apache-2.0
      :alt: License

DRF API Logger records HTTP requests and responses. These guides cover version
|release|. Install the package in the environment where your application runs.

.. code-block:: bash

   pip install drf-api-logger

Start with your framework
-------------------------

* :doc:`Django REST Framework <quickstart>` — Enable middleware, send a request
  and inspect the log in Django admin, or deliver it to a signal listener.
* :doc:`Flask <flask_tutorial>` — Instrument a Flask app, capture a JSON body
  and mask a field in its terminal output.
* :doc:`FastAPI <fastapi_tutorial>` — Serve the instrumented ASGI app and use
  a request ID to find its JSON log.

Configure production logging
----------------------------

Use the :doc:`Django settings reference <django_reference>` or the
:doc:`Flask and FastAPI configuration reference <universal_logger>` for defaults.
See :doc:`compliance` for masking and data retention, :doc:`operations` for
queue health, and :doc:`framework_certification` for framework support and benchmarks.

.. only:: html

   .. raw:: html

      <details id="django-reference-topics"><summary>Browse Django reference topics</summary>

.. toctree::
   :maxdepth: 3

   django_reference

.. only:: html

   .. raw:: html

      </details>
      <script>
        // Keep bookmarks to sections that moved from the homepage.
        function followDjangoBookmark() {
          const topic = Array.from(document.querySelectorAll('#django-reference-topics a'))
            .find(link => link.hash && link.hash === window.location.hash);
          if (topic) window.location.replace(topic.href);
        }
        followDjangoBookmark();
        window.addEventListener('hashchange', followDjangoBookmark);
      </script>

.. toctree::
   :maxdepth: 2
   :hidden:

   quickstart
   asgi
   universal_logger
   universal_migration
   framework_certification
   observability_integrations
   metrics
   security_signals
   policy_controls
   ai_readiness
   comparison_and_migration
   tutorials
   operations
   compliance
   developer_testing
   release_checklist
