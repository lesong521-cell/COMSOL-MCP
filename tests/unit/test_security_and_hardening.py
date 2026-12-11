"""Unit tests for v0.3.0 security controls, HTTP auth, and bounded JobManager."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from comsol_mcp.backends.mock import MockBackend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.jobs import JobManager, JobUnavailableError
from comsol_mcp.models import ok_response
from comsol_mcp.security import (
    StaticBearerTokenVerifier,
    safe_ident,
    validate_file_path,
    validate_http_security,
    validate_tag,
)
from comsol_mcp.server import create_server


def test_validate_tag_and_safe_ident() -> None:
    assert validate_tag("blk_1") == "blk_1"
    for bad in ["", "1abc", "blk-1", "a.b", "x = 1; import os"]:
        with pytest.raises(ValueError):
            validate_tag(bad)

    ident = safe_ident("feat", "blk-1; import os")
    assert ident.isidentifier()
    assert ";" not in ident


def test_validate_file_path_enforces_workspace_and_suffixes(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    inside = ws / "model.mph"
    assert (
        validate_file_path(str(inside), workspace_dir=ws, allowed_suffixes={".mph"})
        == inside.resolve()
    )

    # Path traversal outside workspace
    outside = tmp_path / "escape.mph"
    with pytest.raises(PermissionError):
        validate_file_path(str(outside), workspace_dir=ws, allowed_suffixes={".mph"})

    # Sibling directory prefix trick (workspace_evil vs workspace)
    sibling = tmp_path / "workspace_evil" / "bad.mph"
    with pytest.raises(PermissionError):
        validate_file_path(str(sibling), workspace_dir=ws, allowed_suffixes={".mph"})

    directory = ws / "directory.mph"
    directory.mkdir()
    with pytest.raises(ValueError, match="regular file"):
        validate_file_path(str(directory), workspace_dir=ws, allowed_suffixes={".mph"})

    # Disallowed extension inside workspace
    bad_ext = ws / "authorized_keys"
    with pytest.raises(ValueError):
        validate_file_path(str(bad_ext), workspace_dir=ws, allowed_suffixes={".mph"})


def test_validate_http_security_policy() -> None:
    # Loopback without auth is allowed
    assert (
        validate_http_security(
            ComsolMcpConfig(backend="mock", transport="streamable-http", host="127.0.0.1")
        )
        == []
    )
    # Non-loopback without auth is refused
    with pytest.raises(ValueError):
        validate_http_security(
            ComsolMcpConfig(backend="mock", transport="streamable-http", host="0.0.0.0")
        )
    # Non-loopback with auth_token is allowed
    assert (
        validate_http_security(
            ComsolMcpConfig(
                backend="mock",
                transport="streamable-http",
                host="0.0.0.0",
                auth_token="s3cr3t",
            )
        )
        == []
    )
    with pytest.raises(ValueError, match="Bearer token character set"):
        validate_http_security(
            ComsolMcpConfig(transport="streamable-http", auth_token="invalid token")
        )

    # Non-loopback with explicit unsafe_no_auth returns warning
    warns = validate_http_security(
        ComsolMcpConfig(
            backend="mock",
            transport="streamable-http",
            host="0.0.0.0",
            unsafe_no_auth=True,
        )
    )
    assert len(warns) == 1


def test_streamable_http_bearer_auth_asgi() -> None:
    verifier = StaticBearerTokenVerifier("top-secret-token")
    assert asyncio.run(verifier.verify_token("wrong")) is None
    assert asyncio.run(verifier.verify_token("caf\u00e9")) is None
    tok = asyncio.run(verifier.verify_token("top-secret-token"))
    assert tok is not None and tok.client_id == "comsol-mcp-client"

    mcp = create_server(
        ComsolMcpConfig(
            backend="mock",
            transport="streamable-http",
            host="0.0.0.0",
            port=8123,
            auth_token="top-secret-token",
        )
    )
    app = mcp.streamable_http_app()

    async def _call_asgi(headers: list[tuple[bytes, bytes]]) -> int:
        status_code = 0

        async def receive() -> dict[str, Any]:
            return {"type": "http.request", "body": b"{}", "more_body": False}

        async def send(message: dict[str, Any]) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])

        scope: dict[str, Any] = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/mcp",
            "raw_path": b"/mcp",
            "query_string": b"",
            "headers": headers,
            "client": ("127.0.0.1", 50000),
            "server": ("127.0.0.1", 8123),
        }
        await app(scope, receive, send)
        return status_code

    # Unauthenticated request must be rejected with 401
    unauth_status = asyncio.run(
        _call_asgi([(b"content-type", b"application/json"), (b"host", b"127.0.0.1:8123")])
    )
    assert unauth_status == 401

    # Wrong bearer token must also be rejected with 401
    bad_status = asyncio.run(
        _call_asgi(
            [
                (b"authorization", b"Bearer wrong-token"),
                (b"content-type", b"application/json"),
                (b"host", b"127.0.0.1:8123"),
            ]
        )
    )
    assert bad_status == 401

    mcp._comsol_job_manager.shutdown()  # type: ignore[attr-defined]
    mcp._comsol_backend.shutdown()  # type: ignore[attr-defined]


def test_mock_backend_rejects_bad_tags_and_workspace_escape(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    backend = MockBackend(ComsolMcpConfig(backend="mock", workspace_dir=ws))
    created = backend.model_create("SafeTest")
    mid = created["data"]["model_id"]

    bad_tag = backend.geom_add_primitive(mid, "Block", "bad-tag!", {"size": ["0.1", "0.1", "0.1"]})
    assert bad_tag["ok"] is False

    bad_save = backend.model_save(mid, str(tmp_path / "outside.mph"))
    assert bad_save["ok"] is False

    good_save = backend.model_save(mid, str(ws / "inside.mph"))
    assert good_save["ok"] is True

    reopened = backend.model_open(str(ws / "inside.mph"))
    assert reopened["ok"] is True
    assert reopened["data"]["solved"] is True
    assert "client.load(" in backend.get_model_script(reopened["data"]["model_id"])


def test_job_manager_evicts_oldest_completed_jobs() -> None:
    jm = JobManager(max_completed_jobs=3)
    try:
        ids: list[str] = []
        for idx in range(6):
            rec = jm.submit("m1", f"std{idx}", lambda i=idx: ok_response({"i": i}))  # type: ignore[misc]
            ids.append(rec.job_id)
        for _ in range(80):
            if jm.get_status(ids[-1]) and jm.get_status(ids[-1])["status"] == "succeeded":  # type: ignore[index]
                break
            time.sleep(0.01)
        # First 3 should be evicted, last 3 retained
        assert jm.get_status(ids[0]) is None
        assert jm.get_status(ids[2]) is None
        assert jm.get_status(ids[-1]) is not None
    finally:
        jm.shutdown()


def test_embedded_http_app_requires_auth_on_a_non_loopback_host() -> None:
    server = create_server(ComsolMcpConfig(backend="mock", host="0.0.0.0"))
    try:
        with pytest.raises(ValueError, match="without authentication"):
            server.streamable_http_app()
    finally:
        server._comsol_job_manager.shutdown()
        server._comsol_backend.shutdown()


def test_http_models_survive_client_reconnect_until_application_shutdown() -> None:
    server = create_server(
        ComsolMcpConfig(backend="mock", transport="streamable-http", auth_token="test-token")
    )
    server.settings.json_response = True

    app = server.streamable_http_app()

    async def exercise_lifecycle() -> None:
        async with app.router.lifespan_context(app), AsyncClient(
            transport=ASGITransport(app), base_url="http://127.0.0.1:8000"
        ) as client:

            async def connect() -> dict[str, str]:
                headers = {
                    "Accept": "application/json, text/event-stream",
                    "Authorization": "Bearer test-token",
                }
                initialized = await client.post(
                    "/mcp",
                    headers=headers,
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2025-11-25",
                            "capabilities": {},
                            "clientInfo": {"name": "Lifecycle test", "version": "1.0"},
                        },
                    },
                )
                initialized.raise_for_status()
                headers["mcp-session-id"] = initialized.headers["mcp-session-id"]
                headers["mcp-protocol-version"] = initialized.json()["result"]["protocolVersion"]
                notified = await client.post(
                    "/mcp", headers=headers, json={"jsonrpc": "2.0", "method": "notifications/initialized"}
                )
                notified.raise_for_status()
                return headers

            first = await connect()
            response = await client.post(
                "/mcp",
                headers=first,
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "model_create", "arguments": {"name": "ReconnectTest"}},
                },
            )
            response.raise_for_status()
            assert "ReconnectTest" in response.text

            closed = await client.delete("/mcp", headers=first)
            closed.raise_for_status()
            second = await connect()
            listed = await client.post(
                "/mcp",
                headers=second,
                json={
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "model_manage", "arguments": {"action": "list"}},
                },
            )
            listed.raise_for_status()
            assert "ReconnectTest" in listed.text
            assert server._comsol_backend.model_list()["data"]["count"] == 1
    asyncio.run(exercise_lifecycle())

    assert server._comsol_backend.model_list()["data"]["count"] == 0


def test_job_manager_bounds_pending_solves() -> None:
    release = Event()
    finished = Event()
    manager = JobManager(max_pending_jobs=2)

    def wait_for_release() -> dict[str, Any]:
        assert release.wait(5)
        return ok_response()

    def complete() -> dict[str, Any]:
        finished.set()
        return ok_response()

    try:
        manager.submit("m1", "std1", wait_for_release)
        manager.submit("m1", "std2", complete)
        with pytest.raises(JobUnavailableError, match="queue is full"):
            manager.submit("m1", "std3", complete)
        release.set()
        assert finished.wait(5)
    finally:
        release.set()
        manager.shutdown()

    with pytest.raises(JobUnavailableError, match="shutting down"):
        manager.submit("m1", "std4", complete)


def test_model_edit_requires_rebuild_and_new_solution() -> None:
    backend = MockBackend(ComsolMcpConfig(backend="mock"))
    mid = backend.model_create("EditedModel")["data"]["model_id"]
    assert backend.geom_add_primitive(mid, "Block", "blk1", {"size": ["0.1", "0.1", "0.1"]})["ok"]
    assert backend.geom_build(mid)["ok"]
    assert backend.mesh_build(mid)["ok"]
    assert backend.study_solve(mid)["ok"]
    assert backend.field_evaluate(mid, "T", unit="K")["ok"]

    assert backend.param_set(mid, {"L": "0.2 [m]"})["ok"]
    assert not backend.field_evaluate(mid, "T", unit="K")["ok"]
    assert not backend.study_solve(mid)["ok"]
    assert not backend.mesh_build(mid)["ok"]

    assert backend.geom_build(mid)["ok"]
    assert backend.mesh_build(mid)["ok"]
    assert backend.study_solve(mid)["ok"]
    assert backend.field_evaluate(mid, "T", unit="K")["ok"]
