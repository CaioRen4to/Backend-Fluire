"""Fase 1 de performance: pool de conexões e filtros de /frequencias e /turmas-aluno."""
from datetime import date
from unittest.mock import MagicMock

import psycopg2
import psycopg2.extensions as ext
import pytest
from flask import Flask

from config import database
from controllers import frequencias_controller, turmas_aluno_controller
from models import frequencias_model
from services.frequencias_service import montar_filtros_frequencias


class ConexaoFalsa:
    def __init__(self):
        self.closed = 0
        self.status = ext.TRANSACTION_STATUS_IDLE
        self.rollbacks = self.commits = 0
        self.rollback_falha = False
        self.morta = False
        self.info = MagicMock()
        self.info.transaction_status = ext.TRANSACTION_STATUS_IDLE

    def get_transaction_status(self):
        return self.status

    def rollback(self):
        self.rollbacks += 1
        if self.rollback_falha:
            raise psycopg2.OperationalError("conexão perdida")
        self.status = self.info.transaction_status = ext.TRANSACTION_STATUS_IDLE

    def commit(self):
        self.commits += 1

    def cursor(self):
        cursor = MagicMock()
        if self.morta:
            cursor.__enter__.return_value.execute.side_effect = psycopg2.OperationalError("caiu")
        return cursor

    def close(self):
        self.closed = 1

    def __enter__(self):
        return self

    def __exit__(self, tipo, *_):
        self.rollback() if tipo else self.commit()


@pytest.fixture
def abertas(monkeypatch):
    criadas = []

    def conectar(*args, **kwargs):
        criadas.append(ConexaoFalsa())
        return criadas[-1]

    database.fechar_pool()
    monkeypatch.setattr(psycopg2, "connect", conectar)
    monkeypatch.setenv("DB_POOL_MIN", "1")
    monkeypatch.setenv("DB_POOL_MAX", "3")
    yield criadas
    database.fechar_pool()


def test_close_devolve_e_reusa_a_conexao(abertas):
    primeira = database.get_connection()
    primeira.close()
    primeira.close()
    segunda = database.get_connection()
    assert len(abertas) == 1 and not abertas[0].closed
    assert segunda.closed == 0 and primeira.closed == 1
    with pytest.raises(psycopg2.InterfaceError):
        primeira.cursor()


def test_pool_mantem_ate_o_maximo_de_ociosas(abertas):
    conexoes = [database.get_connection() for _ in range(3)]
    for conexao in conexoes:
        conexao.close()
    for conexao in [database.get_connection() for _ in range(3)]:
        conexao.close()
    assert len(abertas) == 3 and not any(c.closed for c in abertas)


def test_transacao_pendente_sofre_rollback_antes_de_voltar(abertas):
    conexao = database.get_connection()
    abertas[0].status = ext.TRANSACTION_STATUS_INERROR
    conexao.close()
    assert abertas[0].rollbacks == 1 and not abertas[0].closed
    database.get_connection()
    assert len(abertas) == 1


@pytest.mark.parametrize("quebrar", [
    lambda c: setattr(c, "closed", 2),
    lambda c: (setattr(c, "status", ext.TRANSACTION_STATUS_INERROR), setattr(c, "rollback_falha", True)),
])
def test_conexao_quebrada_e_descartada(abertas, quebrar):
    conexao = database.get_connection()
    quebrar(abertas[0])
    conexao.close()
    assert abertas[0].closed
    database.get_connection()
    assert len(abertas) == 2


def test_ociosa_morta_e_trocada(abertas, monkeypatch):
    database.get_connection().close()
    abertas[0].morta = True
    monkeypatch.setattr(database, "SEGUNDOS_OCIOSA_ANTES_DE_TESTAR", 0)
    database.get_connection()
    assert abertas[0].closed and len(abertas) == 2


def test_with_encerra_a_transacao_sem_devolver(abertas):
    conexao = database.get_connection()
    with conexao as mesma:
        assert mesma is conexao
    assert abertas[0].commits == 1 and conexao.closed == 0
    with pytest.raises(ValueError):
        with conexao:
            raise ValueError
    assert abertas[0].rollbacks == 1


def test_pool_cheio_abre_avulsa_que_fecha_de_verdade(abertas):
    ocupadas = [database.get_connection() for _ in range(3)]
    avulsa = database.get_connection()
    avulsa.close()
    assert len(ocupadas) == 3 and abertas[3].closed


def test_pool_desligado_por_env(abertas, monkeypatch):
    monkeypatch.setenv("DB_POOL_MAX", "0")
    database.get_connection().close()
    assert abertas[0].closed


HOJE = date(2026, 12, 3)


def test_filtros_padrao_60_dias_e_limite():
    assert montar_filtros_frequencias({}, hoje=HOJE) == {
        "aluno_id": None, "desde": date(2026, 10, 4), "ate": None, "limite": 5000,
    }

def test_filtro_por_aluno_traz_o_historico_com_teto():
    assert montar_filtros_frequencias({"aluno_id": "7", "limite": "99999"}, hoje=HOJE) == {
        "aluno_id": 7, "desde": None, "ate": None, "limite": 5000,
    }
    assert montar_filtros_frequencias({"aluno_id": "7", "desde": "2026-12-01"})["desde"] == date(2026, 12, 1)


def test_periodo_informado_substitui_a_janela_e_todas_remove_limites():
    assert montar_filtros_frequencias({"ate": "2026-01-31"}, hoje=HOJE)["desde"] is None
    assert montar_filtros_frequencias({"todas": "true"}) == {
        "aluno_id": None, "desde": None, "ate": None, "limite": None,
    }


def _sql_executado(monkeypatch, **filtros):
    conexao = MagicMock()
    monkeypatch.setattr(frequencias_model, "get_connection", lambda: conexao)
    frequencias_model.buscar_todas_frequencias(**filtros)
    conexao.close.assert_called_once()
    return conexao.cursor.return_value.__enter__.return_value.execute.call_args.args


def test_sql_sem_filtro_e_o_antigo_e_com_filtros_e_parametrizado(monkeypatch):
    assert _sql_executado(monkeypatch) == (
        "SELECT * FROM frequencias ORDER BY data_presenca DESC, id DESC", (),
    )
    sql, valores = _sql_executado(monkeypatch, aluno_id=7, desde=HOJE, ate=HOJE, limite=10)
    assert "aluno_id = %s AND data_presenca >= %s AND data_presenca <= %s" in sql
    assert sql.endswith("LIMIT %s") and valores == (7, HOJE, HOJE, 10)


@pytest.mark.parametrize("consulta", [
    "aluno_id=abc", "aluno_id=0", "aluno_id=" + "9" * 5000, "desde=2026-13-01",
    "desde=20261201", "ate=", "limite=-1", "desde=2026-12-02&ate=2026-12-01",
])
def test_parametro_invalido_de_frequencias_e_400(monkeypatch, consulta):
    monkeypatch.setattr(frequencias_controller, "todas_listar_frequencias_service",
                        lambda *a: pytest.fail("não deveria consultar"))
    with Flask(__name__).test_request_context(f"/frequencias?{consulta}"):
        _, status = frequencias_controller.listar_frequencias_controller()
    assert status == 400


@pytest.mark.parametrize("consulta,esperado", [
    ("", True), ("ativo=true", True), ("ativo=false", False),
    ("ativo=todos", None), ("todos=true", None),
])
def test_filtro_ativo_de_turmas_aluno(monkeypatch, consulta, esperado):
    recebido = []
    monkeypatch.setattr(turmas_aluno_controller.TurmasAlunoModel, "listar_turmas_aluno",
                        lambda ativo=None: recebido.append(ativo) or [])
    with Flask(__name__).test_request_context(f"/turmas-aluno?{consulta}"):
        _, status = turmas_aluno_controller.listar_turmas_aluno_controller.__wrapped__()
    assert status == 200 and recebido == [esperado]


def test_ativo_invalido_em_turmas_aluno_e_400():
    with Flask(__name__).test_request_context("/turmas-aluno?ativo=talvez"):
        _, status = turmas_aluno_controller.listar_turmas_aluno_controller.__wrapped__()
    assert status == 400
