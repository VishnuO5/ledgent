from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    sf_client_id: str = ""
    sf_client_secret: str = ""
    sf_username: str = ""
    sf_domain: str = "login"  # use "test" for a sandbox org

    # JWT Bearer flow (preferred, no password ever stored or transmitted).
    # Generate a private key + self-signed cert, upload the cert to the
    # Connected App under "Use digital signatures", and either paste the
    # PEM contents into SF_PRIVATE_KEY or point SF_PRIVATE_KEY_FILE at a
    # local path (e.g. a Secret Manager-mounted file in production).
    sf_private_key: str = ""
    sf_private_key_file: str = ""

    # Password flow is kept ONLY as a documented local-dev fallback for
    # people who haven't set up a Connected App certificate yet. It is
    # never used if a private key is configured. See ADR-0006.
    sf_password: str = ""
    sf_security_token: str = ""

    billing_service_url: str = "http://localhost:8001"

    # Phase 1's second downstream system (ADR-0021) — a real, separate
    # service, same pattern as billing_service_url above.
    notification_service_url: str = "http://localhost:8002"

    redis_url: str = "redis://localhost:6379/0"

    # Postgres in production (see docker/docker-compose.yml); falls back to
    # a local SQLite file when unset, matching the fakeredis pattern used
    # for Redis in tests (ADR-0013). Tests override this to an in-memory
    # SQLite URL via app.audit.db.configure_engine(), never touching the
    # file below.
    database_url: str = "sqlite:///./ledgent.db"

    # Dev-only default so tests and local runs work out of the box.
    # MUST be overridden via env var in any real deployment.
    hmac_secret: str = "dev-only-change-me-in-production"

    # Phase 5 (ADR-0022): signs Agent Identity credential tokens issued by
    # app/identity/tokens.py. Deliberately a separate secret from
    # hmac_secret above -- domain separation means a signature valid for
    # one purpose (approval callbacks) can never also be mistaken for
    # valid for the other (agent identity), even if one secret were ever
    # compromised. MUST be overridden via env var in any real deployment,
    # same as hmac_secret.
    identity_token_secret: str = "dev-only-identity-secret-change-me-in-production"


settings = Settings()
