from typing import Literal
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Application configuration managed via Pydantic Settings.
    Reads from environment variables and an optional .env file.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Core Application Info
    APP_NAME: str = "Crypto-Agility Orchestrator"
    APP_VERSION: str = "0.1.0"
    ENVIRONMENT: Literal["development", "testing", "production"] = "development"
    LOG_LEVEL: str = "INFO"
    HOST: str = "0.0.0.0"
    PORT: int = 8000

    # PostgreSQL Database
    DATABASE_URL: str = Field(
        default="postgresql+psycopg://postgres:postgres@localhost:5432/crypto_agility",
        description="Database connection URL",
    )
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10
    DB_POOL_TIMEOUT: int = 30
    DB_ECHO: bool = False

    # Kubernetes testbed (M8): the executor may only touch this namespace
    TESTBED_NAMESPACE: str = "crypto-testbed"
    ROLLOUT_TIMEOUT_SECONDS: int = 120

    # Prometheus (M8)
    PROMETHEUS_URL: str = "http://localhost:9090"

    # Closed loop (M9): "kubernetes" drives the real cluster, "simulation" drives the digital twin
    EXECUTION_MODE: Literal["kubernetes", "simulation"] = "simulation"
    SAFETY_POLICY_PATH: str = "config/safety_policy.yaml"
    ALLOW_FAULT_INJECTION: bool = True  # test-only failure injection for demos

    # RL (M10)
    RL_MODEL_PATH: str = "models/rl_planner_ppo.zip"


# Singleton settings instance
settings = Settings()
