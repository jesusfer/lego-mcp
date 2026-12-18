"""Framework authentication with a constant-time static API key check."""

import hashlib
import logging
import secrets
from contextvars import ContextVar

from fastmcp.server.auth import (
    AccessToken,
    AuthProvider,
    MultiAuth,
    RemoteAuthProvider,
    TokenVerifier,
)
from fastmcp.server.auth.providers.jwt import JWTVerifier
from pydantic import SecretStr

from lego_mcp.settings import Settings

logger = logging.getLogger(__name__)


class APIKeyVerifier(TokenVerifier):
    def __init__(self, api_key: SecretStr) -> None:
        super().__init__()
        self._key_digest = hashlib.sha256(api_key.get_secret_value().encode()).digest()

    async def verify_token(self, token: str) -> AccessToken | None:
        if secrets.compare_digest(hashlib.sha256(token.encode()).digest(), self._key_digest):
            return AccessToken(token=token, client_id="api-key", scopes=[])
        logger.debug("Static API key did not match")
        return None


class JWTValidationLogger(logging.Logger):
    def __init__(self, reason_logged: ContextVar[bool]) -> None:
        super().__init__("lego_mcp.jwt_validation", logging.DEBUG)
        self.reason_logged = reason_logged

    def handle(self, record: logging.LogRecord) -> None:
        message = record.getMessage()
        if message.startswith(("Token validation failed:", "Bearer token rejected")):
            self.reason_logged.set(True)
            logger.log(max(record.levelno, logging.INFO), "%s", message)
        else:
            logger.log(record.levelno, "%s", message)


class ExpiringJWTVerifier(JWTVerifier):
    def __init__(
        self,
        *,
        api_key_verifier: APIKeyVerifier,
        issuer: str,
        audience: str,
        jwks_uri: str,
        required_scopes: list[str] | None,
    ) -> None:
        super().__init__(
            issuer=issuer,
            audience=audience,
            jwks_uri=jwks_uri,
            algorithm="RS256",
            required_scopes=required_scopes,
        )
        self.api_key_verifier = api_key_verifier
        self.reason_logged: ContextVar[bool] = ContextVar("jwt_validation_reason", default=False)
        self.logger = JWTValidationLogger(self.reason_logged)

    async def verify_token(self, token: str) -> AccessToken | None:
        if await self.api_key_verifier.verify_token(token) is not None:
            return None
        if token.count(".") != 2:
            logger.info("JWT rejected: bearer credential is not a three-segment JWT")
            return None

        context_token = self.reason_logged.set(False)
        try:
            access_token = await super().verify_token(token)
            if access_token is None and not self.reason_logged.get():
                logger.warning("JWT rejected: reason unavailable; encoded token: %r", token)
        except Exception as error:
            logger.error("JWT verification failed unexpectedly: %s", type(error).__name__)
            raise
        finally:
            self.reason_logged.reset(context_token)
        if access_token is not None and access_token.expires_at is None:
            logger.warning("JWT rejected: expiration claim is required")
            return None
        return access_token


def create_authentication(settings: Settings) -> AuthProvider:
    api_key_verifier = APIKeyVerifier(settings.api_key)
    if settings.oauth_issuer is None:
        return api_key_verifier

    assert settings.oauth_audience is not None
    assert settings.oauth_jwks_url is not None
    assert settings.oauth_authorization_server_url is not None
    assert settings.public_base_url is not None
    jwt_verifier = ExpiringJWTVerifier(
        api_key_verifier=api_key_verifier,
        issuer=str(settings.oauth_issuer),
        audience=settings.oauth_audience,
        jwks_uri=str(settings.oauth_jwks_url),
        required_scopes=settings.oauth_scope_list,
    )
    return MultiAuth(
        server=RemoteAuthProvider(
            token_verifier=jwt_verifier,
            authorization_servers=[settings.oauth_authorization_server_url],
            base_url=settings.public_base_url,
            resource_base_url=settings.resource_base_url,
            scopes_supported=settings.oauth_scope_list,
            required_scopes=[],
            resource_name="LEGO catalog",
        ),
        verifiers=[api_key_verifier],
    )
