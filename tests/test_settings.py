import pytest
from pydantic import SecretStr, ValidationError

from lego_mcp.settings import Settings


@pytest.mark.parametrize("key", ["", " ", "two words", "key\n"])
def test_invalid_api_key_does_not_expose_input(key: str) -> None:
    with pytest.raises(ValidationError) as failure:
        Settings(api_key=SecretStr(key))
    assert "input_value" not in str(failure.value)


def test_api_key_required_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LEGO_MCP_API_KEY", raising=False)
    with pytest.raises(ValidationError, match="api_key"):
        Settings()
    monkeypatch.setenv("LEGO_MCP_API_KEY", "environment-test-key")
    assert Settings().api_key.get_secret_value() == "environment-test-key"


def test_partial_oauth_configuration_fails() -> None:
    with pytest.raises(ValidationError, match="OAuth requires"):
        Settings(api_key=SecretStr("key"), oauth_audience="lego")


@pytest.mark.parametrize(
    "values",
    [{"oauth_issuer": " https://issuer.example"}, {"oauth_audience": "   "}],
)
def test_oauth_claim_configuration_rejects_whitespace(values: dict[str, str]) -> None:
    with pytest.raises(ValidationError, match="whitespace"):
        Settings.model_validate({"api_key": SecretStr("key"), **values})


def test_oauth_issuer_is_preserved_exactly() -> None:
    settings = Settings(
        api_key=SecretStr("key"),
        oauth_issuer="https://issuer.example",
        oauth_audience="lego",
        oauth_jwks_url="https://issuer.example/keys",
        oauth_authorization_server_url="https://issuer.example",
        public_base_url="https://lego.example",
    )
    assert settings.oauth_issuer == "https://issuer.example"


def test_oauth_scopes_are_optional_and_normalized() -> None:
    settings = Settings(
        api_key=SecretStr("key"),
        oauth_issuer="https://issuer.example",
        oauth_audience="lego",
        oauth_jwks_url="https://issuer.example/keys",
        oauth_authorization_server_url="https://issuer.example",
        public_base_url="https://lego.example",
        oauth_scopes="  lego.read   sets.read ",
    )
    assert settings.oauth_scopes == "lego.read sets.read"
    assert settings.oauth_scope_list == ["lego.read", "sets.read"]


@pytest.mark.parametrize("scopes", ["", "   ", "lego.read lego.read", 'bad"scope', "bad\\scope"])
def test_invalid_oauth_scopes_are_rejected(scopes: str) -> None:
    with pytest.raises(ValidationError, match="scope"):
        Settings(
            api_key=SecretStr("key"),
            oauth_issuer="https://issuer.example",
            oauth_audience="lego",
            oauth_jwks_url="https://issuer.example/keys",
            oauth_authorization_server_url="https://issuer.example",
            public_base_url="https://lego.example",
            oauth_scopes=scopes,
        )


def test_oauth_scopes_require_oauth_configuration() -> None:
    with pytest.raises(ValidationError, match="OAUTH_SCOPES requires"):
        Settings(api_key=SecretStr("key"), oauth_scopes="lego.read")


def test_resource_base_url_requires_oauth_configuration() -> None:
    with pytest.raises(ValidationError, match="RESOURCE_BASE_URL requires"):
        Settings(api_key=SecretStr("key"), resource_base_url="https://resource.example")


@pytest.mark.parametrize(
    "resource_base_url", ["https://resource.example", "https://resource.example/"]
)
def test_resource_base_url_is_preserved_as_string(resource_base_url: str) -> None:
    settings = Settings(
        api_key=SecretStr("key"),
        oauth_issuer="https://issuer.example",
        oauth_audience="lego",
        oauth_jwks_url="https://issuer.example/keys",
        oauth_authorization_server_url="https://issuer.example",
        public_base_url="https://lego.example",
        resource_base_url=resource_base_url,
    )
    assert isinstance(settings.resource_base_url, str)
    assert settings.resource_base_url == resource_base_url


@pytest.mark.parametrize(
    "url",
    [
        "invalid URL",
        "https://user:password@resource.example",
        "https://resource.example?query=value",
        "https://resource.example#fragment",
        " https://resource.example",
    ],
)
def test_invalid_resource_base_url_is_rejected(url: str) -> None:
    with pytest.raises(ValidationError):
        Settings(api_key=SecretStr("key"), resource_base_url=url)


def test_oauth_scopes_load_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEGO_MCP_API_KEY", "environment-test-key")
    monkeypatch.setenv("LEGO_MCP_OAUTH_ISSUER", "https://issuer.example")
    monkeypatch.setenv("LEGO_MCP_OAUTH_AUDIENCE", "lego")
    monkeypatch.setenv("LEGO_MCP_OAUTH_JWKS_URL", "https://issuer.example/keys")
    monkeypatch.setenv("LEGO_MCP_OAUTH_AUTHORIZATION_SERVER_URL", "https://issuer.example")
    monkeypatch.setenv("LEGO_MCP_PUBLIC_BASE_URL", "https://lego.example")
    monkeypatch.setenv("LEGO_MCP_OAUTH_SCOPES", "lego.read sets.read")
    assert Settings().oauth_scope_list == ["lego.read", "sets.read"]


@pytest.mark.parametrize(
    "url",
    [
        "not a URL",
        "https://user:password@issuer.example/keys",
        "https://issuer.example/keys?secret=value",
        "https://issuer.example/keys#fragment",
    ],
)
def test_invalid_oauth_urls(url: str) -> None:
    with pytest.raises(ValidationError):
        Settings(api_key=SecretStr("key"), oauth_jwks_url=url)
