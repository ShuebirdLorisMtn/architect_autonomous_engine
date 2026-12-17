from dataclasses import dataclass
from pathlib import Path
import os

@dataclass(frozen=True)
class Settings:
    root: Path = Path(__file__).resolve().parents[1]
    host: str = os.getenv("ARCHITECT_HOST", "127.0.0.1")
    port: int = int(os.getenv("ARCHITECT_PORT", "8787"))
    database: Path = Path(os.getenv("ARCHITECT_DB_PATH", str(Path(__file__).resolve().parents[1] / "data" / "architect.db")))
    workspace: Path = Path(os.getenv("ARCHITECT_WORKSPACE", str(Path(__file__).resolve().parents[1] / "workspaces")))
    model_base_url: str = os.getenv("ARCHITECT_MODEL_BASE_URL", "").rstrip("/")
    model_name: str = os.getenv("ARCHITECT_MODEL", "llama3.2")
    model_api_key: str = os.getenv("ARCHITECT_MODEL_API_KEY", "")
    owner_token: str = os.getenv("ARCHITECT_OWNER_TOKEN", "")
    allow_remote: bool = os.getenv("ARCHITECT_ALLOW_REMOTE", "false").lower() == "true"
    discovery_interval_minutes: int = int(os.getenv("ARCHITECT_DISCOVERY_INTERVAL_MINUTES", "1440"))

SETTINGS = Settings()
