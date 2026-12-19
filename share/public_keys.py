"""Public bearer keys. Owner sessions and API credentials have separate formats."""
import re
import secrets

_SHORT = r"[A-Za-z0-9_-]{22}"
PUBLICATION_PATH = re.compile(rf"/s/({_SHORT}|[A-Za-z0-9_-]{{43}})/?")
MACSHOT_KEY = re.compile(r"[a-z0-9]{56}")
VIDEO_KEY = re.compile(rf"{_SHORT}|{MACSHOT_KEY.pattern}")


def new_key() -> str:
    return secrets.token_urlsafe(16)
