"""Project configuration constants."""

SUPPORTED_SOURCES: dict[str, list[str]] = {
    "chase": ["checking", "credit"],
    "capitalone": ["credit"],
    "amex": ["credit"],
    "wealthfront": ["cash", "cash_greendot"],
    "sofi": ["bank"],
    "deserve": ["credit"],
}

LOG_NAME = "ledgerlift.log"
LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
