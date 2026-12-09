# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2020-2026 Vishal Anand

import re

import setuptools


VERSION = "1.5.0"
REPOSITORY = "https://github.com/vishalanandl177/DRF-API-Logger"


def get_long_desc():
    with open("README.md", "r", encoding="utf-8") as fh:
        readme = fh.read()

    def release_link(match):
        path = match.group(1)
        if path.startswith("screenshots/"):
            return f"](https://raw.githubusercontent.com/vishalanandl177/DRF-API-Logger/{VERSION}/{path})"
        view = "tree" if path == "examples/universal" else "blob"
        return f"]({REPOSITORY}/{view}/{VERSION}/{path})"

    # PyPI renders relative links against its own domain. Keep the repository
    # README branch-relative and give the published copy release-specific URLs.
    return re.sub(r"\]\((?![#/]|[a-zA-Z][\w+.-]*:)([^)\s]+)\)", release_link, readme)


setuptools.setup(
    name="drf-api-logger",
    version=VERSION,
    author="Vishal Anand",
    author_email="vishalanandl177@gmail.com",
    description="API request and response logging for Django REST Framework, Flask, and FastAPI.",
    long_description=get_long_desc(),
    long_description_content_type="text/markdown",
    url=REPOSITORY,
    packages=setuptools.find_packages(include=["drf_api_logger", "drf_api_logger.*"])
    + ["api_logger"],
    package_dir={"api_logger": "packages/api-logger/src/api_logger"},
    install_requires=[
        "Django>=4.2",
        "djangorestframework>=3.16",
        "bleach>=3.1.5",
    ],
    extras_require={
        "prometheus": ["prometheus-client>=0.20"],
    },
    license="Apache-2.0",
    python_requires='>=3.10',
    project_urls={
        "Documentation": "https://drf-api-logger.readthedocs.io/en/latest/",
        "Maintainer Tutorial": "https://coderssecret.com/blog/drf-api-logger-django-rest-framework",
        "Operations Guide": "https://github.com/vishalanandl177/DRF-API-Logger/blob/main/docs/operations.rst",
        "AI Guidance": "https://github.com/vishalanandl177/DRF-API-Logger/blob/main/llms.txt",
        "Source": "https://github.com/vishalanandl177/DRF-API-Logger",
        "Issue Tracker": "https://github.com/vishalanandl177/DRF-API-Logger/issues",
    },
    include_package_data=False,
    package_data={
        "drf_api_logger": [
            "templates/*.html",
            "static/drf_api_logger/css/*.css",
            "static/drf_api_logger/js/*.js",
        ],
    },
    classifiers=[
        'Programming Language :: Python :: 3',
        'Programming Language :: Python :: 3 :: Only',
        'Programming Language :: Python :: 3.10',
        'Programming Language :: Python :: 3.11',
        'Programming Language :: Python :: 3.12',
        'Programming Language :: Python :: 3.13',
        'Framework :: Django',
        'Framework :: Django :: 4.2',
        'Framework :: Django :: 5.0',
        'Framework :: Django :: 5.1',
        'Framework :: Django :: 5.2',
        'Framework :: Django :: 6.0',
        'Framework :: FastAPI',
        'Framework :: Flask',
        "Operating System :: OS Independent",
        "Topic :: Internet :: WWW/HTTP",
        "Topic :: Software Development :: Libraries :: Python Modules",
    ],
)
