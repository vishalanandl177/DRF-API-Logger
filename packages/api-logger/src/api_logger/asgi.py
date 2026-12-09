import asyncio
import time

from .context import current
from .metadata import MetadataPlan
from .pipeline import RequestState, selected
from .processing import headers


class ASGILogger:
    def __init__(self, app, runtime, framework="asgi", routes=None):
        self.app, self.runtime, self.framework = app, runtime, framework
        self.routes = routes or {}
        self.metadata = MetadataPlan.select(runtime, framework)
        self.always_selected = self.metadata is not None and self.metadata.always_selected
        self.observe_response_headers = (
            runtime.config.capture_headers or runtime.config.capture_response_body
        )

    async def __call__(self, scope, receive, send):
        config = self.runtime.config
        if not config.enabled:
            return await self.app(scope, receive, send)
        if scope["type"] == "lifespan":
            with self.runtime.lifespan_owner() as owner:
                started = False

                async def lifespan_send(message):
                    nonlocal started
                    if message["type"] == "lifespan.startup.complete":
                        self.runtime.start(owner)
                        started = True
                    elif message["type"] in (
                        "lifespan.startup.failed",
                        "lifespan.shutdown.complete",
                        "lifespan.shutdown.failed",
                    ):
                        await asyncio.to_thread(self.runtime.close, owner)
                        started = False
                    await send(message)

                try:
                    return await self.app(scope, receive, lifespan_send)
                finally:
                    if started:
                        await asyncio.to_thread(self.runtime.close, owner)
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        method = scope.get("method", "")
        log = self.always_selected or selected(config, method, scope.get("path", ""))
        if not log and not config.enable_logging_context:
            return await self.app(scope, receive, send)
        if log:
            self.runtime.start()
        observed, replay = headers(
            scope.get("headers", ()), config, self.runtime.request_header_names,
            wire_names=self.metadata.asgi_names if self.metadata is not None else None,
        )
        if replay is not scope.get("headers"):
            scope = dict(scope, headers=replay)
        if self.metadata is not None:
            state = self.metadata.state(method, observed)
        else:
            state = RequestState(
                self.runtime,
                self.framework,
                scope.get("method", ""),
                scope.get("path", ""),
                observed,
                scope.get("query_string", b""),
                (scope.get("client") or (None,))[0],
                log,
            )
        del observed
        token = current.set(state.ids) if config.enable_logging_context else None
        trailers = False

        def route():
            # Only setup-verified route objects and endpoint mappings are trusted.
            if not self.routes:
                return
            candidate = scope.get("route")
            value = self.routes.get(id(candidate)) if candidate is not None else None
            if value is None and candidate is not None:
                details = scope.get("fastapi")
                if isinstance(details, dict):
                    context = details.get("effective_route_context")
                    value = self.routes.get((id(candidate), id(context)))
            if value is None:
                value = self.routes.get(id(scope.get("endpoint")))
            state.route = value

        if config.capture_request_body:
            async def observed_receive():
                message = await receive()
                if message["type"] == "http.request":
                    state.request.observe(
                        message.get("body", b""), not message.get("more_body", False)
                    )
                elif message["type"] == "http.disconnect":
                    state.request.omit("disconnect")
                return message
        else:
            observed_receive = receive

        async def observed_send(message):
            nonlocal trailers
            kind = message["type"]
            observed_headers = None
            if kind == "http.response.start" and self.observe_response_headers:
                observed_headers, replay_headers = headers(
                    message.get("headers", ()),
                    config,
                    self.runtime.response_header_names,
                )
                if replay_headers is not message.get("headers"):
                    message = dict(message, headers=replay_headers)
            await send(message)
            if kind == "http.response.start":
                state.status_code = message["status"]
                state.response_started = time.perf_counter()
                if observed_headers is not None:
                    state.response_headers = observed_headers
                trailers = message.get("trailers", False)
            elif kind == "http.response.body":
                if config.capture_response_body:
                    state.response.observe(
                        message.get("body", b""), not message.get("more_body", False)
                    )
                if not message.get("more_body", False) and not trailers:
                    route()
                    state.finish()
            elif kind == "http.response.trailers" and not message.get(
                "more_trailers", False
            ):
                route()
                state.finish()
            elif kind in ("http.response.pathsend", "http.response.zerocopysend"):
                state.response.omit("optimized_transfer")
                if not trailers and (
                    kind.endswith("pathsend") or not message.get("more_body", False)
                ):
                    route()
                    state.finish()

        try:
            await self.app(
                scope,
                observed_receive,
                observed_send,
            )
        except BaseException:
            if state.done:
                self.runtime.diagnostic("post_response_application_error")
            else:
                route()
                state.finish("application_error")
            raise
        finally:
            if not state.done:
                route()
                state.finish("incomplete")
            if token is not None:
                current.reset(token)
