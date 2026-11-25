import os
import hmac
from functools import wraps

from flask import request, jsonify, current_app


def _autenticar_n8n(func, variavel, distinta_de=None):
    @wraps(func)
    def wrapper(*args, **kwargs):
        chave_esperada = os.getenv(variavel)
        chave_recebida = request.headers.get("X-N8N-API-KEY", "")

        chave_compartilhada = os.getenv(distinta_de) if distinta_de else None
        if not chave_esperada or (
            chave_compartilhada and hmac.compare_digest(chave_esperada, chave_compartilhada)
        ):
            current_app.logger.error("%s ausente ou sem isolamento no servidor", variavel)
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


def n8n_api_key_required(func):
    return _autenticar_n8n(func, "N8N_API_KEY")


def n8n_reagendamento_api_key_required(func):
    return _autenticar_n8n(func, "N8N_REAGENDAMENTO_API_KEY", distinta_de="N8N_API_KEY")
