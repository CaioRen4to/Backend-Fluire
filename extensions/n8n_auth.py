import os
import hmac
from functools import wraps

from flask import request, jsonify, current_app


def n8n_api_key_required(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        chave_esperada = os.getenv("N8N_API_KEY")
        chave_recebida = request.headers.get("X-N8N-API-KEY", "")

        if not chave_esperada:
            current_app.logger.error(
                "N8N_API_KEY não configurada no servidor"
            )

            return jsonify({
                "erro": "Integração n8n não configurada"
            }), 503

        if not chave_recebida or not hmac.compare_digest(
            chave_recebida,
            chave_esperada
        ):
            return jsonify({
                "erro": "Não autorizado"
            }), 401

        return func(*args, **kwargs)

    return wrapper