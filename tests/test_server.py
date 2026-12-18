import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.server.auth.providers.jwt import JWTVerifier, RSAKeyPair
from joserfc import jwk, jwt
from pydantic import SecretStr
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from lego_mcp.auth import APIKeyVerifier, ExpiringJWTVerifier
from lego_mcp.server import create_server
from lego_mcp.settings import Settings
from tests.conftest import running_http

API_KEY = "test-api-key-not-a-real-secret"
ISSUER = "https://identity.example"
AUDIENCE = "lego-test"


@pytest.mark.parametrize(
    ("oauth_enabled", "expected_methods"),
    [(False, "API key"), (True, "API key, OAuth JWT")],
)
async def test_startup_logs_enabled_authentication_methods(
    data_directory: Path,
    caplog: pytest.LogCaptureFixture,
    oauth_enabled: bool,
    expected_methods: str,
) -> None:
    settings = Settings(
        api_key=SecretStr(API_KEY),
        data_dir=data_directory,
        oauth_issuer=ISSUER if oauth_enabled else None,
        oauth_audience=AUDIENCE if oauth_enabled else None,
        oauth_jwks_url="https://identity.example/keys" if oauth_enabled else None,
        oauth_authorization_server_url=ISSUER if oauth_enabled else None,
        public_base_url="https://lego.example" if oauth_enabled else None,
    )
    caplog.set_level(logging.INFO, logger="lego_mcp.server")
    server = create_server(settings)
    async with running_http(server.http_app(path="/mcp", stateless_http=True)):
        messages = [
            record.getMessage() for record in caplog.records if record.name == "lego_mcp.server"
        ]
        assert f"Enabled authentication methods: {expected_methods}" in messages
        assert all(API_KEY not in message for message in messages)


@pytest.fixture
async def api_url(data_directory: Path) -> AsyncIterator[str]:
    server = create_server(Settings(api_key=SecretStr(API_KEY), data_dir=data_directory))
    async with running_http(server.http_app(path="/mcp", stateless_http=True)) as url:
        yield url


async def test_real_http_mcp_initialization_discovery_and_tools(api_url: str) -> None:
    transport = StreamableHttpTransport(f"{api_url}/mcp", auth=API_KEY)
    async with Client(transport) as client:
        assert await client.ping()
        tools = await client.list_tools()
        assert {tool.name for tool in tools} == {
            "search_sets",
            "search_themes",
            "search_minifigures",
        }
        assert all(tool.outputSchema is not None for tool in tools)
        assert all(tool.annotations and tool.annotations.readOnlyHint for tool in tools)
        sets = await client.call_tool("search_sets", {"query": {"theme_name": "Space", "limit": 1}})
        assert sets.structured_content is not None
        assert sets.structured_content["total"] == 4
        assert sets.structured_content["next_offset"] == 1
        assert [theme["id"] for theme in sets.structured_content["matched_themes"]] == [2, 3, 4]
        themes = await client.call_tool("search_themes", {"query": {"parent_id": 1}})
        assert themes.structured_content is not None
        assert themes.structured_content["items"][0]["id"] == 2
        figures = await client.call_tool("search_minifigures", {"query": {"name": "captain"}})
        assert figures.structured_content is not None
        assert figures.structured_content["total"] == 2
        invalid = await client.call_tool(
            "search_sets",
            {"query": {"minimum_year": 2026, "maximum_year": 2025}},
            raise_on_error=False,
        )
        assert invalid.is_error
        invalid_type = await client.call_tool(
            "search_sets", {"query": {"year": "2025"}}, raise_on_error=False
        )
        assert invalid_type.is_error


@pytest.mark.parametrize("token", [None, "wrong-key"])
async def test_missing_and_invalid_credentials_return_401(api_url: str, token: str | None) -> None:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient() as client:
        response = await client.post(f"{api_url}/mcp", headers=headers, json={})
    assert response.status_code == 401
    assert "www-authenticate" in response.headers
    assert API_KEY not in response.text


@pytest.fixture
def signing_key() -> RSAKeyPair:
    return RSAKeyPair.generate()


@pytest.fixture
async def oauth_url(
    data_directory: Path, signing_key: RSAKeyPair, request: pytest.FixtureRequest
) -> AsyncIterator[str]:
    public_key = jwk.RSAKey.import_key(signing_key.public_key)
    public_data = public_key.as_dict(private=False)
    public_data["kid"] = "test-key"

    async def keys(request: Request) -> JSONResponse:
        return JSONResponse({"keys": [public_data]})

    async with running_http(Starlette(routes=[Route("/keys", keys)])) as issuer_url:
        settings = Settings(
            api_key=SecretStr(API_KEY),
            data_dir=data_directory,
            oauth_issuer=ISSUER,
            oauth_audience=AUDIENCE,
            oauth_jwks_url=f"{issuer_url}/keys",
            oauth_authorization_server_url=ISSUER,
            public_base_url="https://lego.example",
            oauth_scopes=getattr(request, "param", None),
        )
        server = create_server(settings)
        async with running_http(server.http_app(path="/mcp", stateless_http=True)) as url:
            yield url


async def test_api_key_and_jwt_both_work_with_identical_access(
    oauth_url: str, signing_key: RSAKeyPair
) -> None:
    token = signing_key.create_token(issuer=ISSUER, audience=AUDIENCE, kid="test-key")
    results: list[object] = []
    for credential in (API_KEY, token):
        async with Client(StreamableHttpTransport(f"{oauth_url}/mcp", auth=credential)) as client:
            result = await client.call_tool("search_sets", {"query": {"year": 2025}})
            results.append(result.structured_content)
    assert results[0] == results[1]
    assert results[0] is not None


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        ("expired", "token expired"),
        ("issuer", "issuer mismatch"),
        ("audience", "audience mismatch"),
        ("signature", "signature/format invalid"),
        ("missing-expiry", "expiration claim is required"),
        ("algorithm", "signature/format invalid"),
    ],
)
async def test_invalid_jwts_return_401(
    oauth_url: str,
    signing_key: RSAKeyPair,
    failure: str,
    reason: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    if failure == "algorithm":
        token = jwt.encode(
            {"alg": "HS256", "kid": "test-key"},
            {"iss": ISSUER, "aud": AUDIENCE, "exp": int(time.time()) + 3600},
            jwk.OctKey.generate_key(256),
            algorithms=["HS256"],
        )
    elif failure == "missing-expiry":
        token = jwt.encode(
            {"alg": "RS256", "kid": "test-key"},
            {"iss": ISSUER, "aud": AUDIENCE},
            jwk.RSAKey.import_key(signing_key.private_key.get_secret_value()),
            algorithms=["RS256"],
        )
    else:
        key = RSAKeyPair.generate() if failure == "signature" else signing_key
        token = key.create_token(
            issuer="https://wrong.example" if failure == "issuer" else ISSUER,
            audience="wrong-audience" if failure == "audience" else AUDIENCE,
            expires_in_seconds=-60 if failure == "expired" else 3600,
            kid="test-key",
        )
    async with httpx.AsyncClient() as client:
        response = await client.post(
            f"{oauth_url}/mcp", json={}, headers={"Authorization": f"Bearer {token}"}
        )
    assert response.status_code == 401
    assert token not in response.text
    assert reason in caplog.text
    assert token not in caplog.text


async def test_unknown_jwt_failure_logs_token_but_not_api_key(
    oauth_url: str,
    monkeypatch: pytest.MonkeyPatch,
    signing_key: RSAKeyPair,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def unknown_failure(verifier: JWTVerifier, token: str) -> None:
        return None

    monkeypatch.setattr(JWTVerifier, "verify_token", unknown_failure)
    caplog.set_level(logging.INFO)
    token = signing_key.create_token(issuer=ISSUER, audience=AUDIENCE, kid="test-key")
    async with httpx.AsyncClient() as client:
        response = await client.post(
            f"{oauth_url}/mcp", json={}, headers={"Authorization": f"Bearer {token}"}
        )
        key_response = await client.post(
            f"{oauth_url}/mcp", json={}, headers={"Authorization": f"Bearer {API_KEY}"}
        )
    assert response.status_code == 401
    assert key_response.status_code != 401
    assert "reason unavailable" in caplog.text
    assert token in caplog.text
    assert API_KEY not in caplog.text


async def test_jwt_shaped_api_key_is_not_logged_on_unknown_failure(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def unknown_failure(verifier: JWTVerifier, token: str) -> None:
        return None

    monkeypatch.setattr(JWTVerifier, "verify_token", unknown_failure)
    api_key = "api.key.secret"
    verifier = ExpiringJWTVerifier(
        api_key_verifier=APIKeyVerifier(SecretStr(api_key)),
        issuer=ISSUER,
        audience=AUDIENCE,
        jwks_uri="https://identity.example/keys",
        required_scopes=None,
    )
    caplog.set_level(logging.INFO)
    assert await verifier.verify_token(api_key) is None
    assert api_key not in caplog.text


async def test_jwks_key_lookup_failure_is_logged(
    oauth_url: str, signing_key: RSAKeyPair, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    token = signing_key.create_token(issuer=ISSUER, audience=AUDIENCE, kid="missing-key")
    async with httpx.AsyncClient() as client:
        response = await client.post(
            f"{oauth_url}/mcp", json={}, headers={"Authorization": f"Bearer {token}"}
        )
    assert response.status_code == 401
    assert "missing-key" in caplog.text
    assert "not found in JWKS" in caplog.text
    assert token not in caplog.text


async def test_concurrent_jwt_failures_track_reasons_separately(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    known_reason_logged = asyncio.Event()
    unknown_failure_finished = asyncio.Event()

    async def failures(verifier: JWTVerifier, token: str) -> None:
        if token == "known.jwt.token":
            verifier.logger.warning("Bearer token rejected: known reason")
            known_reason_logged.set()
            await unknown_failure_finished.wait()
        else:
            await known_reason_logged.wait()
            unknown_failure_finished.set()
        return None

    monkeypatch.setattr(JWTVerifier, "verify_token", failures)
    verifier = ExpiringJWTVerifier(
        api_key_verifier=APIKeyVerifier(SecretStr(API_KEY)),
        issuer=ISSUER,
        audience=AUDIENCE,
        jwks_uri="https://identity.example/keys",
        required_scopes=None,
    )
    caplog.set_level(logging.INFO)
    await asyncio.gather(
        verifier.verify_token("known.jwt.token"), verifier.verify_token("unknown.jwt.token")
    )
    assert "Bearer token rejected: known reason" in caplog.text
    assert caplog.text.count("JWT rejected: reason unavailable") == 1
    assert "unknown.jwt.token" in caplog.text
    assert "'known.jwt.token'" not in caplog.text


async def test_unexpected_jwt_failure_is_logged_without_exception_contents(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def unexpected_failure(verifier: JWTVerifier, token: str) -> None:
        raise RuntimeError(token)

    monkeypatch.setattr(JWTVerifier, "verify_token", unexpected_failure)
    verifier = ExpiringJWTVerifier(
        api_key_verifier=APIKeyVerifier(SecretStr(API_KEY)),
        issuer=ISSUER,
        audience=AUDIENCE,
        jwks_uri="https://identity.example/keys",
        required_scopes=None,
    )
    token = "unexpected.jwt.token"
    with pytest.raises(RuntimeError):
        await verifier.verify_token(token)
    assert "JWT verification failed unexpectedly: RuntimeError" in caplog.text
    assert token not in caplog.text


async def test_oauth_discovery_is_public_and_advertises_public_url(oauth_url: str) -> None:
    async with httpx.AsyncClient() as client:
        unauthorized = await client.post(f"{oauth_url}/mcp", json={})
        response = await client.get(f"{oauth_url}/.well-known/oauth-protected-resource/mcp")
    assert unauthorized.status_code == 401
    assert "resource_metadata=" in unauthorized.headers["www-authenticate"]
    assert response.status_code == 200
    assert response.json()["resource"] == "https://lego.example/mcp"
    assert response.json()["authorization_servers"] == [f"{ISSUER}/"]
    assert response.json().get("scopes_supported", []) == []
    assert API_KEY not in json.dumps(response.json())


async def test_resource_base_url_environment_controls_oauth_metadata(
    data_directory: Path, monkeypatch: pytest.MonkeyPatch, signing_key: RSAKeyPair
) -> None:
    async def verification_key(verifier: ExpiringJWTVerifier, token: str) -> str:
        return signing_key.public_key

    monkeypatch.setattr(ExpiringJWTVerifier, "_get_verification_key", verification_key)
    monkeypatch.setenv("LEGO_MCP_API_KEY", API_KEY)
    monkeypatch.setenv("LEGO_MCP_OAUTH_ISSUER", ISSUER)
    monkeypatch.setenv("LEGO_MCP_OAUTH_AUDIENCE", AUDIENCE)
    monkeypatch.setenv("LEGO_MCP_OAUTH_JWKS_URL", "https://identity.example/keys")
    monkeypatch.setenv("LEGO_MCP_OAUTH_AUTHORIZATION_SERVER_URL", ISSUER)
    monkeypatch.setenv("LEGO_MCP_PUBLIC_BASE_URL", "https://lego.example")
    monkeypatch.setenv("LEGO_MCP_RESOURCE_BASE_URL", "https://resource.example/lego")
    server = create_server(Settings(data_dir=data_directory))
    async with running_http(server.http_app(path="/mcp", stateless_http=True)) as url:
        async with httpx.AsyncClient() as client:
            unauthorized = await client.post(f"{url}/mcp", json={})
            metadata = await client.get(f"{url}/.well-known/oauth-protected-resource/lego/mcp")
        assert unauthorized.status_code == 401
        assert (
            'resource_metadata="https://resource.example/.well-known/'
            'oauth-protected-resource/lego/mcp"' in unauthorized.headers["www-authenticate"]
        )
        assert metadata.status_code == 200
        assert metadata.json()["resource"] == "https://resource.example/lego/mcp"
        assert metadata.json()["authorization_servers"] == [f"{ISSUER}/"]
        async with Client(StreamableHttpTransport(f"{url}/mcp", auth=API_KEY)) as client:
            result = await client.call_tool("search_sets", {"query": {"year": 2025}})
        assert result.structured_content is not None
        assert result.structured_content["total"] == 3
        token = signing_key.create_token(issuer=ISSUER, audience=AUDIENCE)
        async with Client(StreamableHttpTransport(f"{url}/mcp", auth=token)) as client:
            result = await client.call_tool("search_sets", {"query": {"year": 2025}})
        assert result.structured_content is not None
        assert result.structured_content["total"] == 3


@pytest.mark.parametrize("oauth_url", ["lego.read sets.read"], indirect=True)
async def test_optional_oauth_scopes_are_advertised_and_enforced(
    oauth_url: str, signing_key: RSAKeyPair, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    async with httpx.AsyncClient() as client:
        metadata = await client.get(f"{oauth_url}/.well-known/oauth-protected-resource/mcp")
    assert metadata.status_code == 200
    assert metadata.json()["scopes_supported"] == ["lego.read", "sets.read"]

    insufficient_token = signing_key.create_token(
        issuer=ISSUER,
        audience=AUDIENCE,
        scopes=["lego.read"],
        kid="test-key",
    )
    async with httpx.AsyncClient() as client:
        denied = await client.post(
            f"{oauth_url}/mcp",
            json={},
            headers={"Authorization": f"Bearer {insufficient_token}"},
        )
    assert denied.status_code == 401
    assert "missing required scopes" in caplog.text
    assert insufficient_token not in caplog.text

    valid_token = signing_key.create_token(
        issuer=ISSUER,
        audience=AUDIENCE,
        scopes=["lego.read", "sets.read"],
        kid="test-key",
    )
    for credential in (API_KEY, valid_token):
        async with Client(StreamableHttpTransport(f"{oauth_url}/mcp", auth=credential)) as client:
            result = await client.call_tool("search_sets", {"query": {"year": 2025}})
        assert result.structured_content is not None
        assert result.structured_content["total"] == 3
