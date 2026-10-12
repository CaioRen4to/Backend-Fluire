import os
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

limiter = Limiter(
    key_func=get_remote_address,
    storage_uri=os.getenv("RATELIMIT_STORAGE_URI", "memory://"),
    default_limits=[],
    headers_enabled=True,
    strategy="fixed-window",
)


def init_limiter(app):
    limiter.init_app(app)
