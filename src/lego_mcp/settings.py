"""Runtime settings, supplied through environment variables."""

from pathlib import Path
from typing import Self

from pydantic import AnyHttpUrl, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="LEGO_MCP_", extra="forbid", hide_input_in_errors=True
    )

    api_key: SecretStr
    data_dir: Path = Path("data")
    host: str = "0.0.0.0"
    port: int = Field(default=8000, ge=1, le=65535)
    oauth_issuer: str | None = None
    oauth_audience: str | None = Field(default=None, min_length=1)
    oauth_scopes: str | None = None
    oauth_jwks_url: AnyHttpUrl | None = None
    oauth_authorization_server_url: AnyHttpUrl | None = None
    public_base_url: AnyHttpUrl | None = None
    resource_base_url: str | None = None

    @field_validator("api_key")
    @classmethod
    def validate_api_key(cls, value: SecretStr) -> SecretStr:
        raw_value = value.get_secret_value()
        if not raw_value or any(character.isspace() for character in raw_value):
            raise ValueError("API key must be nonempty and contain no whitespace")
        return value

    @field_validator("oauth_jwks_url", "oauth_authorization_server_url", "public_base_url")
    @classmethod
    def validate_url(cls, value: AnyHttpUrl | None) -> AnyHttpUrl | None:
        if value is not None and (
            value.username or value.password or value.query or value.fragment
        ):
            raise ValueError("URLs must not contain credentials, query strings, or fragments")
        return value

    @field_validator("oauth_issuer")
    @classmethod
    def validate_issuer(cls, value: str | None) -> str | None:
        if value is not None:
            if value != value.strip():
                raise ValueError("OAuth issuer must not have surrounding whitespace")
            cls.validate_url(AnyHttpUrl(value))
        return value

    @field_validator("resource_base_url")
    @classmethod
    def validate_resource_base_url(cls, value: str | None) -> str | None:
        if value is not None:
            if value != value.strip():
                raise ValueError("Resource base URL must not have surrounding whitespace")
            cls.validate_url(AnyHttpUrl(value))
        return value

    @field_validator("oauth_audience")
    @classmethod
    def validate_audience(cls, value: str | None) -> str | None:
        if value is not None and (not value.strip() or value != value.strip()):
            raise ValueError("OAuth audience must be nonempty without surrounding whitespace")
        return value

    @field_validator("oauth_scopes")
    @classmethod
    def validate_oauth_scopes(cls, value: str | None) -> str | None:
        if value is None:
            return None
        scopes = value.split()
        if not scopes:
            raise ValueError("OAuth scopes must contain at least one scope")
        if len(set(scopes)) != len(scopes):
            raise ValueError("OAuth scopes must not contain duplicates")
        if any(
            not all(character.isascii() and 0x21 <= ord(character) <= 0x7E for character in scope)
            or '"' in scope
            or "\\" in scope
            for scope in scopes
        ):
            raise ValueError("OAuth scopes must be valid space-separated scope tokens")
        return " ".join(scopes)

    @property
    def oauth_scope_list(self) -> list[str] | None:
        return self.oauth_scopes.split() if self.oauth_scopes is not None else None

    @model_validator(mode="after")
    def validate_oauth_configuration(self) -> Self:
        oauth_values = (
            self.oauth_issuer,
            self.oauth_audience,
            self.oauth_jwks_url,
            self.oauth_authorization_server_url,
            self.public_base_url,
        )
        if any(value is not None for value in oauth_values) and any(
            value is None for value in oauth_values
        ):
            raise ValueError(
                "OAuth requires OAUTH_ISSUER, OAUTH_AUDIENCE, OAUTH_JWKS_URL, "
                "OAUTH_AUTHORIZATION_SERVER_URL, and PUBLIC_BASE_URL "
                "(each prefixed with LEGO_MCP_)"
            )
        if self.oauth_scopes is not None and all(value is None for value in oauth_values):
            raise ValueError("OAUTH_SCOPES requires the OAuth JWT configuration")
        if self.resource_base_url is not None and all(value is None for value in oauth_values):
            raise ValueError("RESOURCE_BASE_URL requires the OAuth JWT configuration")
        return self
