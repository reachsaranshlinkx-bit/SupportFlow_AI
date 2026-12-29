"""Auth0 OAuth 2.0 Device Authorization Flow for the bootstrap CLI."""

from __future__ import annotations

import time
from asyncio import sleep
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx

MAX_RESPONSE_BYTES = 64 * 1024
DEFAULT_POLL_INTERVAL = 5


class DeviceAuthorizationFlowError(RuntimeError):
    """Raised when device authorization cannot complete safely."""


@dataclass(frozen=True, slots=True)
class DeviceAuthorization:
    """Short-lived device authorization information."""

    device_code: str = field(repr=False)
    user_code: str
    verification_uri: str
    verification_uri_complete: str | None
    expires_in: int
    interval: int


@dataclass(frozen=True, slots=True)
class DeviceTokens:
    """Tokens returned after successful device authorization."""

    access_token: str = field(repr=False)
    id_token: str = field(repr=False)
    token_type: str
    expires_in: int
    scope: str | None = None


class Auth0DeviceFlowClient:
    """Request and poll Auth0 device authorization using a public client."""

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        *,
        issuer: str,
        client_id: str,
        audience: str,
        scope: str = "openid profile email platform:access",
    ) -> None:
        parsed = urlsplit(issuer)

        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or parsed.path not in ("", "/")
        ):
            raise DeviceAuthorizationFlowError(
                "Auth0 issuer must be an HTTPS tenant URL."
            )

        if not client_id or client_id != client_id.strip():
            raise DeviceAuthorizationFlowError(
                "Native application Client ID is missing."
            )

        if not audience or audience != audience.strip():
            raise DeviceAuthorizationFlowError("Platform API audience is missing.")

        requested_scopes = scope.split()

        if not {"openid", "platform:access"}.issubset(requested_scopes):
            raise DeviceAuthorizationFlowError(
                "Device flow requires openid and platform:access scopes."
            )

        self._http = http_client
        self._client_id = client_id
        self._audience = audience
        self._scope = scope

        origin = f"https://{parsed.netloc}"

        self._device_url = f"{origin}/oauth/device/code"
        self._token_url = f"{origin}/oauth/token"
        self._issuer_host = parsed.hostname.casefold()

    @staticmethod
    def _read_json(response: httpx.Response) -> dict:
        """Parse bounded JSON responses without exposing response contents."""

        if len(response.content) > MAX_RESPONSE_BYTES:
            raise DeviceAuthorizationFlowError(
                "Auth0 response exceeds the permitted size."
            )

        try:
            payload = response.json()
        except (ValueError, UnicodeError) as exc:
            raise DeviceAuthorizationFlowError(
                "Auth0 returned an invalid JSON response."
            ) from exc

        if not isinstance(payload, dict):
            raise DeviceAuthorizationFlowError(
                "Auth0 returned an invalid response structure."
            )

        return payload

    @staticmethod
    def _required_string(
        payload: dict,
        name: str,
        *,
        max_length: int = 8192,
    ) -> str:
        value = payload.get(name)

        if (
            not isinstance(value, str)
            or not value
            or value != value.strip()
            or len(value) > max_length
        ):
            raise DeviceAuthorizationFlowError(
                f"Auth0 response is missing a valid {name}."
            )

        return value

    @staticmethod
    def _positive_integer(payload: dict, name: str, default: int | None = None) -> int:
        value = payload.get(name, default)

        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise DeviceAuthorizationFlowError(
                f"Auth0 response contains an invalid {name}."
            )

        return value

    def _validate_verification_uri(self, value: str) -> str:
        try:
            parsed = urlsplit(value)
            hostname = parsed.hostname
        except ValueError as exc:
            raise DeviceAuthorizationFlowError(
                "Auth0 returned an invalid verification URL."
            ) from exc

        if (
            parsed.scheme != "https"
            or not hostname
            or hostname.casefold() != self._issuer_host
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
        ):
            raise DeviceAuthorizationFlowError(
                "Auth0 verification URL does not match the trusted issuer."
            )

        return value

    @staticmethod
    def _oauth_error(payload: dict) -> str:
        """Map OAuth errors to safe, non-sensitive CLI messages."""

        error = payload.get("error")

        messages = {
            "authorization_pending": "Authorization is still pending.",
            "slow_down": "Auth0 requested slower polling.",
            "access_denied": "Device authorization was denied.",
            "expired_token": "Device authorization code has expired.",
            "unauthorized_client": (
                "Native application is not authorized for Device Code grant."
            ),
            "invalid_scope": "Auth0 rejected the requested scopes.",
            "invalid_grant": "Auth0 rejected the device authorization request.",
        }

        return messages.get(
            error,
            "Auth0 rejected the device authorization request.",
        )

    async def request_device_authorization(self) -> DeviceAuthorization:
        """Request a short-lived user code and device code from Auth0."""

        try:
            response = await self._http.post(
                self._device_url,
                data={
                    "client_id": self._client_id,
                    "audience": self._audience,
                    "scope": self._scope,
                },
            )
        except httpx.HTTPError as exc:
            raise DeviceAuthorizationFlowError(
                "Unable to contact the Auth0 device authorization endpoint."
            ) from exc

        payload = self._read_json(response)

        if response.status_code != 200:
            raise DeviceAuthorizationFlowError(self._oauth_error(payload))

        device_code = self._required_string(payload, "device_code")
        user_code = self._required_string(
            payload,
            "user_code",
            max_length=64,
        )

        verification_uri = self._validate_verification_uri(
            self._required_string(payload, "verification_uri")
        )

        complete_uri = payload.get("verification_uri_complete")

        if complete_uri is not None:
            complete_uri = self._validate_verification_uri(complete_uri)

        expires_in = self._positive_integer(payload, "expires_in")
        interval = self._positive_integer(
            payload,
            "interval",
            DEFAULT_POLL_INTERVAL,
        )

        if expires_in > 3600:
            raise DeviceAuthorizationFlowError(
                "Auth0 device authorization lifetime is unexpectedly long."
            )

        return DeviceAuthorization(
            device_code=device_code,
            user_code=user_code,
            verification_uri=verification_uri,
            verification_uri_complete=complete_uri,
            expires_in=expires_in,
            interval=interval,
        )

    async def poll_for_tokens(
        self,
        authorization: DeviceAuthorization,
    ) -> DeviceTokens:
        """Poll until authorization succeeds, is denied, or expires."""

        deadline = time.monotonic() + authorization.expires_in
        interval = authorization.interval

        while time.monotonic() < deadline:
            remaining = deadline - time.monotonic()
            await sleep(min(interval, remaining))

            if time.monotonic() >= deadline:
                break

            try:
                response = await self._http.post(
                    self._token_url,
                    data={
                        "grant_type": ("urn:ietf:params:oauth:grant-type:device_code"),
                        "device_code": authorization.device_code,
                        "client_id": self._client_id,
                    },
                )
            except httpx.TransportError:
                # RFC 8628 recommends exponential backoff on transport errors.
                interval = min(interval * 2, 60)
                continue

            payload = self._read_json(response)

            if response.status_code == 200:
                access_token = self._required_string(
                    payload,
                    "access_token",
                )
                id_token = self._required_string(
                    payload,
                    "id_token",
                )

                token_type = self._required_string(
                    payload,
                    "token_type",
                    max_length=32,
                )

                if token_type.casefold() != "bearer":
                    raise DeviceAuthorizationFlowError(
                        "Auth0 returned an unsupported token type."
                    )

                expires_in = self._positive_integer(
                    payload,
                    "expires_in",
                )

                returned_scope = payload.get("scope")

                if returned_scope is not None and not isinstance(returned_scope, str):
                    raise DeviceAuthorizationFlowError(
                        "Auth0 returned an invalid token scope."
                    )

                return DeviceTokens(
                    access_token=access_token,
                    id_token=id_token,
                    token_type=token_type,
                    expires_in=expires_in,
                    scope=returned_scope,
                )

            error = payload.get("error")

            if error == "authorization_pending":
                continue

            if error == "slow_down":
                interval += 5
                continue

            raise DeviceAuthorizationFlowError(self._oauth_error(payload))

        raise DeviceAuthorizationFlowError(
            "Device authorization expired before approval."
        )
