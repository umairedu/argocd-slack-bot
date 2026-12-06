import os

from dotenv import load_dotenv

load_dotenv()


def _flag(name):
    return os.getenv(name, "false").lower() == "true"


def _list(name):
    return [v.strip() for v in os.getenv(name, "").split(",") if v.strip()]


class Config:
    SLACK_TOKEN = os.getenv("SLACK_TOKEN")
    SLACK_SIGNING_SECRET = os.getenv("SIGNING_SECRET")
    # only set this to point the bot at something other than slack.com
    SLACK_API_URL = os.getenv("SLACK_API_URL", "https://slack.com/api/")

    ARGOCD_URL = os.getenv("ARGOCD_URL", "").rstrip("/")
    ARGOCD_TOKEN = os.getenv("ARGOCD_TOKEN")
    ARGOCD_VERIFY_SSL = _flag("ARGOCD_VERIFY_SSL")
    ARGOCD_LOG_TAIL_LINES = int(os.getenv("ARGOCD_LOG_TAIL_LINES", "50"))

    # Slack user IDs that may run commands. Empty means everyone in the workspace.
    ALLOWED_USERS = _list("ALLOWED_USERS")
    # extra columns in the rollback table, taken from the Helm parameters of each revision
    ROLLBACK_TABLE_FIELDS = _list("ROLLBACK_TABLE_FIELDS")
    AUTO_DISABLE_SYNC_ON_ROLLBACK = _flag("AUTO_DISABLE_SYNC_ON_ROLLBACK")

    BOT_NAME = os.getenv("BOT_NAME", "ArgoCD Deployment Bot")
    BOT_DESCRIPTION = os.getenv(
        "BOT_DESCRIPTION",
        "designed to assist you with production deployment, rollback procedures, "
        "and status checks for current deployments and tags.",
    )

    FLASK_HOST = os.getenv("FLASK_HOST", "0.0.0.0")
    FLASK_PORT = int(os.getenv("FLASK_PORT", "5000"))
    FLASK_DEBUG = _flag("FLASK_DEBUG")

    @classmethod
    def is_user_authorized(cls, user_id):
        return not cls.ALLOWED_USERS or user_id in cls.ALLOWED_USERS

    @classmethod
    def missing(cls):
        required = {
            "SLACK_TOKEN": cls.SLACK_TOKEN,
            "SIGNING_SECRET": cls.SLACK_SIGNING_SECRET,
            "ARGOCD_TOKEN": cls.ARGOCD_TOKEN,
            "ARGOCD_URL": cls.ARGOCD_URL,
        }
        return [name for name, value in required.items() if not value]
