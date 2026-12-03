"""Seleção de provedor da FluirIA (Gemini / NVIDIA) e erros sem vazamento de chave."""
import json
import logging
from unittest.mock import MagicMock

import pytest
import requests
from flask import Flask

from services import consultor_provider as provider
from services.consultor_errors import ConsultorError

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
NVIDIA_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
NVIDIA_MODELO = "nvidia/nemotron-3.5-super-vl-120b-a12b"
CHAVE = "chave-ficticia-gemini-123"
VARIAVEIS = ("CONSULTOR_PROVIDER", "GEMINI_API_KEY", "CONSULTOR_API_KEY", "NVIDIA_API_KEY",
             "NVIDIA_KEY", "CONSULTOR_BASE_URL", "CONSULTOR_MODEL")


@pytest.fixture
def app():
    aplicacao = Flask(__name__)
    # Tudo explícito: o .env local não pode influenciar o teste.
    aplicacao.config.update({nome: "" for nome in VARIAVEIS})
    with aplicacao.app_context():
        yield aplicacao


@pytest.mark.parametrize("env,esperado", [
    ({"GEMINI_API_KEY": "g", "NVIDIA_API_KEY": "n"}, ("g", GEMINI_URL, "gemini-3.5-flash-lite")),
    ({"NVIDIA_API_KEY": "n"}, ("n", NVIDIA_URL, NVIDIA_MODELO)),
    ({"GEMINI_API_KEY": "g", "NVIDIA_API_KEY": "n", "CONSULTOR_PROVIDER": "NVIDIA"},
     ("n", NVIDIA_URL, NVIDIA_MODELO)),
    # .env antigo com endereço e modelo da NVIDIA: a chave Gemini não pode ir para lá.
    ({"GEMINI_API_KEY": "g", "CONSULTOR_API_KEY": "x",
      "CONSULTOR_BASE_URL": "https://integrate.api.nvidia.com/v1",
      "CONSULTOR_MODEL": "meta/llama-3.2-90b"}, ("g", GEMINI_URL, "gemini-3.5-flash-lite")),
    ({"NVIDIA_API_KEY": "n", "CONSULTOR_BASE_URL": GEMINI_URL, "CONSULTOR_MODEL": "gemini-3.5-flash-lite"},
     ("n", NVIDIA_URL, NVIDIA_MODELO)),
    ({"GEMINI_API_KEY": "g", "CONSULTOR_MODEL": "gemini-3.8-flash", "CONSULTOR_BASE_URL": GEMINI_URL},
     ("g", GEMINI_URL, "gemini-3.8-flash")),
    ({"CONSULTOR_API_KEY": "x", "CONSULTOR_BASE_URL": "https://ia.exemplo.test/v1", "CONSULTOR_MODEL": "m"},
     ("x", "https://ia.exemplo.test/v1/chat/completions", "m")),
])
def test_selecao_de_provedor(app, env, esperado):
    app.config.update(env)
    assert provider.configuracao() == esperado


@pytest.mark.parametrize("env", [
    {},
    {"CONSULTOR_PROVIDER": "gemini", "NVIDIA_API_KEY": "n"},
    {"CONSULTOR_PROVIDER": "outro", "GEMINI_API_KEY": "g"},
    {"GEMINI_API_KEY": "g", "CONSULTOR_BASE_URL": "http://inseguro.test"},
])
def test_configuracao_incompleta_ou_invalida_e_503(app, env):
    app.config.update(env)
    with pytest.raises(ConsultorError) as erro:
        provider.configuracao()
    assert erro.value.status == 503


def _resposta(status, corpo=b""):
    resposta = MagicMock(status_code=status)
    resposta.iter_content.return_value = [corpo]
    resposta.__enter__.return_value = resposta
    return resposta


def test_chamada_ao_gemini(app, monkeypatch):
    app.config["GEMINI_API_KEY"] = f"  {CHAVE}\n"
    corpo = {"choices": [{"finish_reason": "stop", "message": {"content": '{"mensagem": "Oi", "acao": null}'}}]}
    post = MagicMock(return_value=_resposta(200, json.dumps(corpo).encode()))
    monkeypatch.setattr(provider.requests, "post", post)
    assert provider.gerar_resposta("oi", [])["mensagem"] == "Oi"
    assert post.call_args.args == (GEMINI_URL,)
    assert post.call_args.kwargs["headers"]["Authorization"] == f"Bearer {CHAVE}"
    enviado = post.call_args.kwargs["json"]
    assert enviado["model"] == "gemini-3.5-flash-lite" and enviado["reasoning_effort"] == "low"


@pytest.mark.parametrize("falha,status", [
    (_resposta(400, CHAVE.encode()), 502),
    (_resposta(401, CHAVE.encode()), 503),
    (_resposta(403, CHAVE.encode()), 503),
    (_resposta(429, CHAVE.encode()), 429),
    (_resposta(500, CHAVE.encode()), 502),
    (_resposta(503, CHAVE.encode()), 502),
    (requests.Timeout(CHAVE), 504),
    (requests.ConnectionError(CHAVE), 502),
    (requests.exceptions.InvalidHeader(CHAVE), 502),
])
def test_erro_do_provedor_nao_vaza_a_chave(app, monkeypatch, caplog, falha, status):
    app.config["GEMINI_API_KEY"] = CHAVE

    def post(*args, **kwargs):
        if isinstance(falha, Exception):
            raise falha
        return falha

    monkeypatch.setattr(provider.requests, "post", post)
    with caplog.at_level(logging.DEBUG), pytest.raises(ConsultorError) as erro:
        provider.gerar_resposta("oi", [])
    assert erro.value.status == status
    assert CHAVE not in str(erro.value) and CHAVE not in caplog.text
    assert erro.value.__cause__ is None
