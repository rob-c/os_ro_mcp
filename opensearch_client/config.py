"""Typed OpenSearch settings (.env + SecretStr) and fast `orjson` serializer."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import orjson
from opensearchpy import JSONSerializer, SerializationError
from pydantic import AnyHttpUrl, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Transient HTTP codes retried automatically by opensearch-py's transport layer.
RETRYABLE_HTTP_CODES: tuple[int, ...] = (429, 500, 502, 503, 504)

# Repo root `.env` (resolved relative to package so desktop MCP hosts running from `/` find it).
ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


class OpenSearchSettings(BaseSettings):
    """Typed OpenSearch credentials loaded from environment variables and `.env`."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    os_cluster: AnyHttpUrl = Field(description="Base HTTPS URL of the OpenSearch cluster.")
    os_user: str = Field(min_length=1, description="Read-only OpenSearch username.")
    os_pass: SecretStr = Field(description="Read-only OpenSearch password (masked in repr/logs).")

    @field_validator("os_pass")
    @classmethod
    def _non_empty_password(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value():
            raise ValueError("OS_PASS cannot be empty.")
        return value


class OrjsonSerializer(JSONSerializer):
    """Drop-in opensearch-py serializer backed by `orjson` for fast, strict JSON I/O."""

    def loads(self, s: str | bytes) -> Any:
        try:
            return orjson.loads(s)
        except (orjson.JSONDecodeError, TypeError) as exc:
            raise SerializationError(s, exc) from exc

    def dumps(self, data: Any) -> str:
        if isinstance(data, str):
            return data
        try:
            return orjson.dumps(data, default=self.default).decode("utf-8")
        except (TypeError, ValueError) as exc:
            raise SerializationError(data, exc) from exc
