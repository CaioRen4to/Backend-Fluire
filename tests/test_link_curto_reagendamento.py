import re
from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from flask import Flask
from PIL import ImageDraw
from psycopg2.errors import UniqueViolation

from controllers import reagendamento_controller as controller
from models import reagendamento_envio_model as modelo
from services.cobranca_card_service import gerar_card_cobranca
from services.token_reagendamento_service import TokenReagendamentoService as Tokens
from services.token_reagendamento_service import agora_sao_paulo

BASE = "https://exemplo.test"
CODIGO = "k9Xm2pQ7wR1a"
ROTAS = [
    controller.consultar_reagendamento_controller,
    controller.listar_opcoes_reagendamento_controller,
    controller.confirmar_reagendamento_controller,
]


@pytest.fixture(autouse=True)
def ambiente(monkeypatch):
    monkeypatch.setenv("REAGENDAMENTO_SECRET_KEY", "chave-somente-de-teste")
    monkeypatch.setenv("REAGENDAMENTO_FRONTEND_URL", BASE + "/")


def _token(horas=3):
    return Tokens.gerar_token(1, 2, agora_sao_paulo() + timedelta(hours=horas), novo_envio=True)


def _simular_busca(monkeypatch, valor):
    busca = MagicMock(return_value=valor)
    monkeypatch.setattr(modelo.ReagendamentoEnvioModel, "buscar_token_por_codigo_curto", busca)
    return busca


def test_card_usa_chaves_pix_no_plural(monkeypatch):
    textos = []
    original = ImageDraw.ImageDraw.text

    def capturar(self, xy, text, *args, **kwargs):
        textos.append(text)
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", capturar)
    png = gerar_card_cobranca(
        nome="Aluna Teste", plano="Plano Teste", vencimento="2026-12-01",
        saldo="100.00", pix_disponivel=True,
    )

    assert png.startswith(b"\x89PNG")
    assert "As chaves Pix estão na mensagem abaixo." in textos
    assert "A chave Pix está na mensagem abaixo." not in textos


def test_links_curto_e_longo():
    assert Tokens.montar_link_curto(CODIGO) == f"{BASE}/r/{CODIGO}"
    assert Tokens.montar_link_reagendamento("a.b") == BASE + "/reagendar/a.b"
    assert not Tokens.eh_codigo_curto(_token())
    assert not Tokens.eh_codigo_curto("abcdefgh\n")


def _autorizar(monkeypatch, falhas):
    """Executa autorizar() com banco simulado e `falhas` colisões no UPDATE."""
    cursor = MagicMock()
    updates = []

    def executar(sql, params=None):
        if "SET status = 'autorizado'" in sql:
            updates.append(params)
            if len(updates) <= falhas:
                raise UniqueViolation()

    cursor.execute.side_effect = executar
    # reserva, vínculo travado, auditoria (nenhum envio), linha autorizada
    cursor.fetchone.side_effect = [
        {"turma_aluno_id": 2, "aluno_id": 1, "data_aula": agora_sao_paulo().date()}, {"id": 2}, None, {"id": "r"},
    ]
    conexao = MagicMock()
    conexao.cursor.return_value.__enter__.return_value = cursor
    monkeypatch.setattr(modelo, "get_connection", lambda: conexao)
    agora = agora_sao_paulo()
    monkeypatch.setattr(modelo, "_dados_atuais", lambda *a, **k: (
        {"aluno_nome": "Aluna"}, agora.date() + timedelta(days=1), agora.time(),
        agora + timedelta(hours=20), "5511999999999",
    ))
    envio = modelo.ReagendamentoEnvioModel.autorizar("r", "exec")
    return envio, updates, [c.args[0] for c in cursor.execute.call_args_list]


@pytest.mark.parametrize("falhas", [0, 4])
def test_autorizar_grava_codigo_de_12_chars_e_token(monkeypatch, falhas):
    envio, updates, sqls = _autorizar(monkeypatch, falhas)
    codigo, token, reserva_id = updates[-1]

    assert re.fullmatch(r"[A-Za-z0-9_-]{12}", codigo)
    assert envio["link"] == f"{BASE}/r/{codigo}"
    assert reserva_id == "r"
    assert Tokens.validar_token(token)["aluno_id"] == 1
    assert len({u[0] for u in updates}) == falhas + 1
    assert sqls.count("ROLLBACK TO SAVEPOINT codigo_curto") == falhas


def test_autorizar_desiste_apos_cinco_colisoes(monkeypatch):
    with pytest.raises(UniqueViolation):
        _autorizar(monkeypatch, 5)


@pytest.mark.parametrize("linha, esperado", [({"token_assinado": "a.b"}, "a.b"), (None, None)])
def test_busca_por_codigo_curto(monkeypatch, linha, esperado):
    conexao = MagicMock()
    cursor = conexao.cursor.return_value.__enter__.return_value
    cursor.fetchone.return_value = linha
    monkeypatch.setattr(modelo, "get_connection", lambda: conexao)

    assert modelo.ReagendamentoEnvioModel.buscar_token_por_codigo_curto(CODIGO) == esperado
    assert cursor.execute.call_args.args[1] == (CODIGO,)


def test_resolver_token_curto_e_legado(monkeypatch):
    longo = _token()
    busca = _simular_busca(monkeypatch, longo)

    assert controller._resolver_token(longo) == longo
    busca.assert_not_called()
    assert controller._resolver_token(CODIGO) == longo
    busca.assert_called_once_with(CODIGO)


@pytest.mark.parametrize("rota", ROTAS)
@pytest.mark.parametrize("expirado", [False, True])
def test_codigo_desconhecido_ou_expirado_retorna_410(monkeypatch, rota, expirado):
    _simular_busca(monkeypatch, _token(horas=-1) if expirado else None)
    with Flask(__name__).test_request_context(method="POST", json={}):
        _, status = rota(CODIGO)
    assert status == 410


@pytest.mark.parametrize("rota", ROTAS)
@pytest.mark.parametrize("curto", [True, False])
def test_rotas_aceitam_codigo_curto_e_link_antigo(monkeypatch, rota, curto):
    longo = _token()
    _simular_busca(monkeypatch, longo)
    recebido = []

    def parar(*args, **kwargs):
        recebido.append((args, kwargs))
        raise controller.ReagendamentoError("parada do teste")

    monkeypatch.setattr(controller.TurmasAlunoModel, "buscar_contexto_reagendamento", parar)
    monkeypatch.setattr(controller.TurmasAlunoModel, "confirmar_reagendamento_atomico", parar)
    with Flask(__name__).test_request_context(
        method="POST", json={"turma_id": 3, "data": "2026-12-01"}
    ):
        rota(CODIGO if curto else longo)
    assert recebido, "o identificador deveria passar pela validação do token"
