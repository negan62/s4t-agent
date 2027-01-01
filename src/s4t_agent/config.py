"""Settings, read from environment variables or the .env file."""

from pathlib import Path

from pydantic import AnyHttpUrl, Field, PositiveFloat, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    api_url: AnyHttpUrl = Field(validation_alias="S4T_API_URL")
    auth_url: AnyHttpUrl = Field(validation_alias="OS_AUTH_URL")
    username: str = Field(validation_alias="OS_USERNAME", min_length=1)
    password: SecretStr = Field(validation_alias="OS_PASSWORD", min_length=1)
    project_name: str = Field(validation_alias="OS_PROJECT_NAME", min_length=1)

    policy_file: Path = Field(Path("policy.toml"), validation_alias="S4T_POLICY_FILE")
    # The approvals and the audit log
    state_folder: Path = Field(Path(".s4t"), validation_alias="S4T_STATE_FOLDER")

    # The language model runs on this computer, in Ollama.
    ollama_url: AnyHttpUrl = Field(
        AnyHttpUrl("http://127.0.0.1:11434"), validation_alias="OLLAMA_URL"
    )
    llm_model: str = Field("qwen3.5:9b", validation_alias="LLM_MODEL", min_length=1)
    llm_context: int = Field(16384, validation_alias="LLM_CONTEXT", ge=4096)  # tokens
    # Thinking takes extra time, which is long on a laptop.
    llm_think: bool = Field(False, validation_alias="LLM_THINK")

    connect_timeout: PositiveFloat = Field(5, validation_alias="S4T_CONNECT_TIMEOUT")
    read_timeout: PositiveFloat = Field(30, validation_alias="S4T_READ_TIMEOUT")
    # IoTronic itself waits up to 120 seconds for a board.
    board_timeout: PositiveFloat = Field(130, validation_alias="S4T_BOARD_TIMEOUT")
    read_attempts: int = Field(3, validation_alias="S4T_READ_ATTEMPTS", ge=1, le=10)
