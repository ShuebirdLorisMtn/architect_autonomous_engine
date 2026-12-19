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
    policy_autonomy_enabled: bool = os.getenv("ARCHITECT_POLICY_AUTONOMY_ENABLED", "false").lower() == "true"
    policy_max_single_action_usd: float = float(os.getenv("ARCHITECT_POLICY_MAX_SINGLE_ACTION_USD", "0"))
    policy_daily_action_budget_usd: float = float(os.getenv("ARCHITECT_POLICY_DAILY_ACTION_BUDGET_USD", "0"))
    policy_allowed_actions: tuple = tuple(
        item.strip() for item in os.getenv("ARCHITECT_POLICY_ALLOWED_ACTIONS", "").split(",")
        if item.strip()
    )
    policy_approval_required_above_usd: float = float(os.getenv("ARCHITECT_POLICY_APPROVAL_REQUIRED_ABOVE_USD", "0"))
    policy_max_emails_per_hour: int = int(os.getenv("ARCHITECT_POLICY_MAX_EMAILS_PER_HOUR", "20"))
    policy_max_emails_per_contact_per_day: int = int(os.getenv("ARCHITECT_POLICY_MAX_EMAILS_PER_CONTACT_PER_DAY", "2"))
    policy_health_failures_before_rollback: int = int(os.getenv("ARCHITECT_POLICY_HEALTH_FAILURES_BEFORE_ROLLBACK", "3"))
    policy_max_deployment_rollbacks_per_window: int = int(os.getenv("ARCHITECT_POLICY_MAX_DEPLOYMENT_ROLLBACKS_PER_WINDOW", "2"))
    policy_demand_min_independent_sources: int = int(os.getenv("ARCHITECT_POLICY_DEMAND_MIN_INDEPENDENT_SOURCES", "3"))
    policy_demand_min_conversion_events: int = int(os.getenv("ARCHITECT_POLICY_DEMAND_MIN_CONVERSION_EVENTS", "10"))
    policy_supplier_min_verified_quotes: int = int(os.getenv("ARCHITECT_POLICY_SUPPLIER_MIN_VERIFIED_QUOTES", "2"))
    policy_min_roas: float = float(os.getenv("ARCHITECT_POLICY_MIN_ROAS", "1.5"))
    policy_max_cac_usd: float = float(os.getenv("ARCHITECT_POLICY_MAX_CAC_USD", "0"))
    policy_dataset_auto_promote_enabled: bool = os.getenv("ARCHITECT_POLICY_DATASET_AUTO_PROMOTE_ENABLED", "false").lower() == "true"
    policy_dataset_min_records: int = int(os.getenv("ARCHITECT_POLICY_DATASET_MIN_RECORDS", "10"))
    policy_dataset_max_missing_ratio: float = float(os.getenv("ARCHITECT_POLICY_DATASET_MAX_MISSING_RATIO", "0.02"))
    policy_dataset_max_outlier_ratio: float = float(os.getenv("ARCHITECT_POLICY_DATASET_MAX_OUTLIER_RATIO", "0.05"))

SETTINGS = Settings()
