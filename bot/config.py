"""Настройки бота. Всё берётся из переменных окружения / файла .env."""
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # env_ignore_empty: пустые значения (например ADMIN_ID=) считаются незаданными
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", env_ignore_empty=True
    )

    bot_token: SecretStr
    content_path: Path = Path("content.yaml")
    admin_id: int | None = None
    log_level: str = "INFO"
    # SQLite со счетами. В Docker это примонтированная папка, чтобы база пережила пересборку.
    data_dir: Path = Path("data")

    # Platega: без ключей бот работает, просто команды счетов отвечают «не настроено»
    platega_merchant_id: str | None = None
    platega_secret: SecretStr | None = None
    platega_api_url: str = "https://api.payplatform.cc"
    platega_currency: str = "RUB"
    pay_success_url: str = "https://qyvrex.github.io/pay/success/"
    pay_fail_url: str = "https://qyvrex.github.io/pay/fail/"

    @property
    def platega_enabled(self) -> bool:
        return bool(self.platega_merchant_id and self.platega_secret)


def load_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
