"""Hoard's settings, from the environment (``HOARD_`` names) or the
repository's ``.env`` in development."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from seneschal_core.sessions import load_private_key
from seneschal_core.sign_in import Sealer, issuer_for

#: ``apps/hoard/backend``, which the image lays out the same way.
BACKEND_ROOT = Path(__file__).resolve().parents[2]
#: The repository, whose ``.env`` development reads.
_REPOSITORY_ENV = BACKEND_ROOT.parents[2] / ".env"


class DatabaseSettings(BaseSettings):
    """The two logins, which migrations read on their own."""

    model_config = SettingsConfigDict(
        env_prefix="HOARD_", env_file=_REPOSITORY_ENV, extra="ignore", populate_by_name=True
    )

    #: The owner login, which runs migrations and never serves a request.
    database_url: str
    #: The serving login.
    database_url_app: str


class Settings(DatabaseSettings):
    #: Initiative's API, where its plug-in platform publishes its keys:
    #: ``https://initiative.example.com/api/v1``, or its address inside the deployment.
    initiative_api_url: str
    #: Initiative's API as stores reach it, under which Initiative receives
    #: Hoard's webhooks, and whose token URL Hoard's assertions name:
    #: ``https://initiative.example.com/api/v1``. Unset, it is
    #: :attr:`initiative_api_url`.
    initiative_public_url: str | None = None
    #: Initiative's origin, the only page besides its phone apps that may frame
    #: Hoard's. Unset, framing is not restricted, as in development.
    embed_parent_origin: str | None = None
    #: Where people's browsers load Hoard's pages. An ``https`` origin marks the
    #: session cookie secure and sends it to the pages Initiative frames.
    app_origin: str = "http://localhost:8300"
    #: The Ed25519 private key (PKCS#8 PEM) Hoard signs its sessions with; one
    #: line with literal ``\n`` between the PEM's lines will do.
    session_private_key_pem: str
    #: The Ed25519 private key (PKCS#8 PEM) Hoard calls Initiative's plug-in API
    #: with, whose public half the deployment registers for Hoard; one line with
    #: literal ``\n`` between the PEM's lines will do. Unset, Initiative is not
    #: called: members go unnamed and contacts unread.
    plugin_private_key_pem: str | None = None
    #: Billing's statement key (SPKI PEM), from the deployment. Unset, every
    #: statement is refused. Its name is the plug-in platform's, without the prefix.
    entitlement_issuer_key_pem: str | None = Field(
        default=None, validation_alias="INITIATIVE_ENTITLEMENT_ISSUER_KEY_PEM"
    )
    #: The secret Hoard seals what it must read back unchanged with: a
    #: sign-in's renewal and Initiative's refresh token beside it. At least 32
    #: characters. Unset, nobody signs in at Hoard's own address, and its
    #: pages open only inside Initiative.
    sealing_key: str | None = None
    #: The Bearer token a metrics scrape presents to read ``/api/v1/metrics``,
    #: which the deployment makes under the name Hoard's listing declares
    #: (``scripts/export_plugin.py``), without the prefix. Unset, that route
    #: answers 404.
    metrics_token: str | None = Field(default=None, validation_alias="METRICS_TOKEN")
    #: The built pages, served from Hoard's own origin.
    static_dir: Path = BACKEND_ROOT / "static"
    #: The phone app's web bundle the image carries, which it takes over the
    #: air (``seneschal_core.native``): ``apps/hoard/ota``.
    ota_dir: Path = BACKEND_ROOT.parent / "ota"

    @field_validator("session_private_key_pem", "plugin_private_key_pem")
    @classmethod
    def _signing_key(cls, value: str | None) -> str | None:
        if value is not None:
            load_private_key(value)
        return value

    @field_validator(
        "plugin_private_key_pem",
        "entitlement_issuer_key_pem",
        "initiative_public_url",
        "embed_parent_origin",
        "sealing_key",
        "metrics_token",
        mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        return value.strip() or None if isinstance(value, str) else value

    @field_validator("sealing_key")
    @classmethod
    def _sealing_key(cls, value: str | None) -> str | None:
        if value is not None:
            Sealer(value)
        return value

    @property
    def initiative_origin(self) -> str:
        """Initiative's own address, which issues its sign-ins' ID tokens:
        the origin that frames Hoard's pages, else its public API's."""
        return self.embed_parent_origin or issuer_for(self.public_api_url)

    @property
    def public_api_url(self) -> str:
        """Initiative's API as stores reach it."""
        return self.initiative_public_url or self.initiative_api_url

    @property
    def cookie_secure(self) -> bool:
        return self.app_origin.startswith("https://")


@lru_cache
def get_settings() -> Settings:
    return Settings()
