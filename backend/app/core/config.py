"""VivaIQ Core Configuration Settings."""

import logging
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Any, List, Literal, Optional, Union

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

KNOWN_SECRET_PLACEHOLDERS = {
    "dev-secret-key-vivaiq-change-in-production-only",
    "replace-this-with-a-secure-random-secret-key-in-production",
    "change-me",
    "",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # Application
    PROJECT_NAME: str = "VivaIQ"
    ENVIRONMENT: Literal["development", "testing", "production"] = "development"
    DEBUG: bool = False
    DEMO_MODE: bool = False
    API_V1_STR: str = "/api/v1"
    CORS_ORIGINS: Union[List[str], str] = ["http://localhost:3000", "http://127.0.0.1:3000"]

    # Security
    SECRET_KEY: str = ""
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    # Browser sessions use httpOnly cookies. Secure defaults to on in production (HTTPS only).
    AUTH_COOKIE_SECURE: Optional[bool] = None
    AUTH_COOKIE_SAMESITE: Literal["lax", "strict", "none"] = "lax"
    AUTH_COOKIE_DOMAIN: Optional[str] = None
    AUDIO_RETENTION_DAYS: int = 30
    # Students are created by teachers/admins (CSV import). Public sign-up stays off unless enabled.
    ALLOW_SELF_REGISTRATION: bool = False

    # Database
    DATABASE_URL: str = "sqlite+aiosqlite:///./vivaiq.db"

    # Storage Paths
    DATA_DIR: Path = Path("./data")
    AUDIO_STORAGE_PATH: Path = Path("./data/audio")
    # Proctoring snapshots (taken only at flagged moments); deleted with the audio after AUDIO_RETENTION_DAYS.
    PROCTORING_STORAGE_PATH: Path = Path("./data/proctoring")
    # Networks for the voice and photo checks; filled by app.scripts.download_identity_models.
    IDENTITY_MODELS_PATH: Path = Path("./data/models")
    DOCUMENT_STORAGE_PATH: Path = Path("./data/documents")
    CHROMA_PERSIST_PATH: Path = Path("./data/chromadb")

    # LLM Gateway
    LLM_PROVIDER: Literal["ollama", "gemini", "grok", "mock"] = "ollama"
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "gemma2:2b"
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-3.5-flash-lite"
    GROK_API_KEY: str = ""
    GROK_MODEL: str = "grok-beta"

    # Separate models for the two jobs. The examiner (asks questions) and the grader (scores
    # answers) each fall back to LLM_PROVIDER and that provider's model when left empty, so a
    # fast local model can ask while a stronger one grades, and no model grades its own questions.
    EXAMINER_LLM_PROVIDER: Optional[Literal["ollama", "gemini", "grok", "mock"]] = None
    EXAMINER_MODEL: str = ""
    # High: varied, less predictable questions.
    EXAMINER_TEMPERATURE: float = 0.9
    GRADER_LLM_PROVIDER: Optional[Literal["ollama", "gemini", "grok", "mock"]] = None
    GRADER_MODEL: str = ""
    # Low: the same answer gets the same score.
    GRADER_TEMPERATURE: float = 0.1
    # A Gemini key per role, each from its own Google Cloud project so each has its own rate limit.
    # Empty: the role uses GEMINI_API_KEY.
    EXAMINER_GEMINI_API_KEY: str = ""
    GRADER_GEMINI_API_KEY: str = ""

    # STT Configuration
    STT_PROVIDER: Literal["whisper", "mock"] = "whisper"
    WHISPER_MODEL: str = "base.en"
    WHISPER_DEVICE: Literal["cuda", "cpu"] = "cuda"
    WHISPER_COMPUTE_TYPE: str = "float16"
    WHISPER_LANGUAGE: str = "en"
    WHISPER_BEAM_SIZE: int = 1

    # TTS Configuration
    TTS_PROVIDER: Literal["browser", "piper", "kokoro", "edge", "mock"] = "browser"
    PIPER_MODEL_PATH: str = ""
    PDF_FONT_PATH: str = ""  # Unicode .ttf for PDF reports; auto-detected (DejaVu/Arial) when empty
    EDGE_TTS_VOICE: str = "en-US-JennyNeural"  # e.g. en-IN-NeerjaNeural for Indian English

    # RAG & Embeddings
    EMBEDDING_MODEL: str = "sentence-transformers/all-MiniLM-L6-v2"
    TOP_K_RETRIEVAL: int = 4

    # Viva Session Defaults
    MIN_QUESTIONS: int = 6
    MAX_QUESTIONS: int = 10
    # Questions other students in the same subject were asked in this many days are not repeated,
    # and the material they started from is used last. 0 turns the class-wide check off.
    CLASS_HISTORY_DAYS: int = 30
    # At most this many of those questions (the most recent) are checked.
    CLASS_HISTORY_LIMIT: int = 400

    # Where the single-page frontend is served (LTI launches redirect the browser there).
    FRONTEND_URL: str = "http://localhost:3000"

    # Moodle (LTI 1.3). Integration is on when LTI_ISSUER and LTI_CLIENT_ID are set; both, and the
    # deployment id, are shown by Moodle after the tool is registered (Site admin > Plugins >
    # External tool > Manage tools > the tool's "View configuration details").
    LTI_ISSUER: str = ""  # Moodle's "Platform ID": its wwwroot, e.g. https://lms.university.edu
    LTI_CLIENT_ID: str = ""
    LTI_DEPLOYMENT_IDS: Union[List[str], str] = []
    # Derived from the issuer for Moodle when left empty (mod/lti/auth.php, token.php, certs.php).
    LTI_AUTH_LOGIN_URL: str = ""
    LTI_AUTH_TOKEN_URL: str = ""
    LTI_PLATFORM_JWKS_URL: str = ""
    # Public base URL of this backend as Moodle reaches it, e.g. https://viva.university.edu.
    # Empty: taken from the incoming request (fine for local testing, not behind a proxy).
    LTI_TOOL_BASE_URL: str = ""
    # The tool's RSA signing key (PEM). Generated on first use when the file does not exist;
    # it must persist across restarts and be shared by every backend instance.
    LTI_PRIVATE_KEY_PATH: Optional[Path] = None
    # Send each completed viva's score to the Moodle gradebook (and again after a teacher override).
    LTI_SEND_GRADES: bool = True

    @field_validator("EXAMINER_LLM_PROVIDER", "GRADER_LLM_PROVIDER", mode="before")
    @classmethod
    def empty_provider_is_unset(cls, v: Any) -> Any:
        # EXAMINER_LLM_PROVIDER= (blank in .env) means "use LLM_PROVIDER".
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("EXAMINER_TEMPERATURE", "GRADER_TEMPERATURE")
    @classmethod
    def temperature_in_range(cls, v: float) -> float:
        if not 0.0 <= v <= 2.0:
            raise ValueError("LLM temperatures must be between 0.0 and 2.0.")
        return v

    def llm_provider_for(self, role: Literal["examiner", "grader"]) -> str:
        """The provider name a role uses: its own setting, else LLM_PROVIDER."""
        own = self.EXAMINER_LLM_PROVIDER if role == "examiner" else self.GRADER_LLM_PROVIDER
        return own or self.LLM_PROVIDER

    def gemini_key_for(self, role: Literal["examiner", "grader"]) -> str:
        """The Gemini API key a role uses: its own key, else GEMINI_API_KEY."""
        own = self.EXAMINER_GEMINI_API_KEY if role == "examiner" else self.GRADER_GEMINI_API_KEY
        return own or self.GEMINI_API_KEY

    def llm_model_for(self, role: Literal["examiner", "grader"]) -> str:
        """The model a role uses: its own setting, else the default model of its provider."""
        own = self.EXAMINER_MODEL if role == "examiner" else self.GRADER_MODEL
        if own:
            return own
        return {
            "ollama": self.OLLAMA_MODEL,
            "gemini": self.GEMINI_MODEL,
            "grok": self.GROK_MODEL,
        }.get(self.llm_provider_for(role), "mock")

    @property
    def lti_enabled(self) -> bool:
        return bool(self.LTI_ISSUER and self.LTI_CLIENT_ID)

    @field_validator("LTI_DEPLOYMENT_IDS", mode="before")
    @classmethod
    def assemble_deployment_ids(cls, v: Any) -> List[str]:
        # pydantic-settings JSON-decodes list settings read from the environment, so a single Moodle
        # deployment id such as LTI_DEPLOYMENT_IDS=1 arrives as the number 1, not "1".
        if v is None:
            return []
        if isinstance(v, (int, float)):
            return [str(v)]
        if isinstance(v, str):
            v = v.strip()
            if v.startswith("["):
                import json

                return [str(i) for i in json.loads(v)]
            return [i.strip() for i in v.split(",") if i.strip()]
        return [str(i) for i in v]

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: Union[str, List[str]]) -> List[str]:
        if isinstance(v, str) and not v.startswith("["):
            return [i.strip() for i in v.split(",")]
        elif isinstance(v, list):
            return v
        import json

        return json.loads(v)

    @model_validator(mode="after")
    def validate_secrets_and_providers(self) -> "Settings":
        # Check SECRET_KEY in production
        if self.ENVIRONMENT == "production":
            if not self.SECRET_KEY or self.SECRET_KEY in KNOWN_SECRET_PLACEHOLDERS:
                raise ValueError(
                    "CRITICAL: Production environment cannot use default or placeholder SECRET_KEY. "
                    "Set a secure random SECRET_KEY in your production environment variables."
                )
        else:
            # Generate random dev key if placeholder or empty
            if not self.SECRET_KEY or self.SECRET_KEY in KNOWN_SECRET_PLACEHOLDERS:
                self.SECRET_KEY = secrets.token_hex(32)
                logging.getLogger("uvicorn").warning(
                    "WARNING: Using ephemeral random SECRET_KEY for non-production environment. Set SECRET_KEY in .env for persistent sessions."
                )

        if "*" in self.CORS_ORIGINS:
            raise ValueError("CORS_ORIGINS must list explicit origins; '*' is not allowed.")

        if self.AUTH_COOKIE_SECURE is None:
            self.AUTH_COOKIE_SECURE = self.ENVIRONMENT == "production"
        if self.AUTH_COOKIE_SAMESITE == "none" and not self.AUTH_COOKIE_SECURE:
            raise ValueError(
                "AUTH_COOKIE_SAMESITE='none' requires AUTH_COOKIE_SECURE=true (browsers refuse it otherwise)."
            )

        if self.LTI_ISSUER:
            self.LTI_ISSUER = self.LTI_ISSUER.rstrip("/")
            self.LTI_AUTH_LOGIN_URL = self.LTI_AUTH_LOGIN_URL or f"{self.LTI_ISSUER}/mod/lti/auth.php"
            self.LTI_AUTH_TOKEN_URL = self.LTI_AUTH_TOKEN_URL or f"{self.LTI_ISSUER}/mod/lti/token.php"
            self.LTI_PLATFORM_JWKS_URL = self.LTI_PLATFORM_JWKS_URL or f"{self.LTI_ISSUER}/mod/lti/certs.php"
        if self.LTI_PRIVATE_KEY_PATH is None:
            self.LTI_PRIVATE_KEY_PATH = self.DATA_DIR / "lti" / "tool_private_key.pem"
        self.FRONTEND_URL = self.FRONTEND_URL.rstrip("/")
        self.LTI_TOOL_BASE_URL = self.LTI_TOOL_BASE_URL.rstrip("/")
        if self.ENVIRONMENT == "production" and self.lti_enabled:
            if not self.LTI_DEPLOYMENT_IDS:
                raise ValueError("LTI_DEPLOYMENT_IDS must be set when the Moodle integration is enabled.")
            if not self.LTI_TOOL_BASE_URL.startswith("https://"):
                raise ValueError("LTI_TOOL_BASE_URL must be the backend's public https:// URL in production.")

        if self.ENVIRONMENT == "production" and self.DEMO_MODE:
            raise ValueError("DEMO_MODE cannot be enabled in production (it permits mock STT/LLM).")

        # Enforce that mock STT / LLM is only permitted in testing or when DEMO_MODE=True
        if not self.DEMO_MODE and self.ENVIRONMENT != "testing":
            if self.STT_PROVIDER == "mock":
                raise ValueError(
                    "STT_PROVIDER='mock' is only permitted when ENVIRONMENT='testing' or DEMO_MODE=True. "
                    "Set STT_PROVIDER='whisper' or configure DEMO_MODE=True."
                )
            for name, value in (
                ("LLM_PROVIDER", self.LLM_PROVIDER),
                ("EXAMINER_LLM_PROVIDER", self.EXAMINER_LLM_PROVIDER),
                ("GRADER_LLM_PROVIDER", self.GRADER_LLM_PROVIDER),
            ):
                if value == "mock":
                    raise ValueError(
                        f"{name}='mock' is only permitted when ENVIRONMENT='testing' or DEMO_MODE=True. "
                        f"Set {name} to 'ollama', 'gemini', or 'grok', or configure DEMO_MODE=True."
                    )

        return self


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    # Ensure local data directories exist
    settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
    settings.AUDIO_STORAGE_PATH.mkdir(parents=True, exist_ok=True)
    settings.PROCTORING_STORAGE_PATH.mkdir(parents=True, exist_ok=True)
    settings.DOCUMENT_STORAGE_PATH.mkdir(parents=True, exist_ok=True)
    settings.CHROMA_PERSIST_PATH.mkdir(parents=True, exist_ok=True)
    return settings


settings = get_settings()
