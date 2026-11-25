import os
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

# O armazenamento não é fixado aqui: este módulo é importado antes de o app.py carregar o .env.
# init_limiter lê RATELIMIT_STORAGE_URI na hora de iniciar o app.
limiter = Limiter(
    key_func=get_remote_address,
    default_limits=[],
    headers_enabled=True,
    strategy="fixed-window",
    # Se o Redis cair, cada processo volta a contar em memória em vez de derrubar as rotas.
    in_memory_fallback_enabled=True,
)


def init_limiter(app):
    # Com mais de um processo (gunicorn --workers 2), memory:// conta separado em cada um.
    # Em produção, use um armazenamento compartilhado, como redis://.
    app.config.setdefault(
        "RATELIMIT_STORAGE_URI", os.getenv("RATELIMIT_STORAGE_URI", "memory://")
    )
    limiter.init_app(app)
