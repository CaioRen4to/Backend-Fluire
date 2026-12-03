"""Correções do financeiro: quitação integral, atrasados, recebido_em,
idempotência, alertas/renovação e 1ª parcela no meio do mês.

Dados fictícios; o banco é simulado.
"""
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from flask_jwt_extended import create_access_token
from psycopg2.errors import UniqueViolation

from app import app
from extensions.limiter_config import limiter
from models import financeiro_model, financeiro_planos_model
from models.consultor_model import _normalizar_mensalidade_consulta
from models.alunos_model import AlunosModel
from models.consultor_model import ConsultorModel
from models.financeiro_model import ContratoSobreposto, FinanceiroModel
from models.financeiro_planos_model import FinanceiroPlanosModel
from models.usuario_model import UsuarioModel
from services import consultor_service, financeiro_planos_service, financeiro_service
from services.consultor_errors import ConsultorError
from services.financeiro_service import FUSO_SP, FinanceiroService, ajustar_inicio_ciclo

ADMIN, PROFESSOR = 1, 2
USUARIOS = {
    ADMIN: {"id": ADMIN, "ativo": True, "perfil": "admin"},
    PROFESSOR: {"id": PROFESSOR, "ativo": True, "perfil": "professor"},
}
ALUNO, MENSALIDADE = 10, 100
URL_PAGAMENTO = f"/financeiro/alunos/{ALUNO}/pagamentos"


def _fixar_agora(monkeypatch, *partes):
    agora = datetime(*partes, tzinfo=FUSO_SP)
    for modulo in (financeiro_service, financeiro_planos_service):
        monkeypatch.setattr(modulo, "agora_sao_paulo", lambda: agora)
    return agora


@pytest.fixture(autouse=True)
def hoje(monkeypatch):
    return _fixar_agora(monkeypatch, 2026, 12, 1, 9, 0)


@pytest.fixture
def cliente(monkeypatch):
    app.config.update(TESTING=True)
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(UsuarioModel, "buscar_usuario_id", lambda i: USUARIOS.get(int(i)))
    return app.test_client()


def _headers(usuario_id=ADMIN, **extras):
    with app.app_context():
        token = create_access_token(identity=str(usuario_id))
    return {"Authorization": f"Bearer {token}", **extras}


# --------------------------------------------------------------- banco simulado
class BancoFalso:
    """Só o necessário para o fluxo de pagamento, com commit/rollback."""

    def __init__(self, vencimento=date(2026, 12, 3), valor="150.00", pago=None):
        self.mensalidades = {MENSALIDADE: {"id": MENSALIDADE, "valor": Decimal(valor), "vencimento": vencimento}}
        self.pagamentos, self.alocacoes, self.pendentes = [], [], []
        self.sqls, self.parametros_insert = [], None
        self.corrida = None
        if pago:
            self.pagamentos.append({"id": 1, "aluno_id": ALUNO, "situacao": "confirmado"})
            self.alocacoes.append((1, MENSALIDADE, Decimal(pago)))

    def conexao(self):
        conexao = MagicMock()
        conexao.cursor.return_value.__enter__.return_value = CursorFalso(self)
        conexao.commit.side_effect = self._commit
        conexao.rollback.side_effect = self.pendentes.clear
        return conexao

    def _commit(self):
        for tabela, linha in self.pendentes:
            getattr(self, tabela).append(linha)
        self.pendentes.clear()


class CursorFalso:
    def __init__(self, banco):
        self.banco, self.linhas = banco, []

    def execute(self, sql, params=None):
        banco = self.banco
        banco.sqls.append(sql)
        if "FROM public.alunos" in sql:
            self.linhas = [{"id": ALUNO}] if params[0] == ALUNO else []
        elif "idempotency_key = %s" in sql:
            self.linhas = [p for p in banco.pagamentos
                           if p["aluno_id"] == params[0] and p.get("idempotency_key") == params[1]]
        elif "FROM public.mensalidades" in sql:
            self.linhas = [banco.mensalidades[i] for i in params[0] if i in banco.mensalidades]
        elif "total_pago" in sql:
            totais = {}
            for _, mensalidade_id, valor in banco.alocacoes:
                totais[mensalidade_id] = totais.get(mensalidade_id, 0) + valor
            self.linhas = [{"mensalidade_id": k, "total_pago": v} for k, v in totais.items()]
        elif "INSERT INTO public.pagamentos" in sql:
            banco.parametros_insert = params
            if banco.corrida:  # outra requisição gravou a mesma chave primeiro
                concorrente, banco.corrida = banco.corrida, None
                banco.pagamentos.append(concorrente)
                banco.alocacoes.append((concorrente["id"], MENSALIDADE, concorrente["valor_informado"]))
                raise UniqueViolation()
            linha = {
                "id": len(banco.pagamentos) + 1, "aluno_id": params[0],
                "valor_informado": params[1], "meio": params[2], "situacao": "confirmado",
                "recebido_em": params[3] or datetime(2026, 12, 1, 9, 0, tzinfo=FUSO_SP),
            }
            if "idempotency_key" in sql:
                linha["idempotency_key"], linha["idempotency_hash"] = params[-2:]
            banco.pendentes.append(("pagamentos", linha))
            self.linhas = [linha]
        elif "INSERT INTO public.pagamento_mensalidades" in sql:
            banco.pendentes.append(("alocacoes", (params[0], params[1], params[3])))
        elif "FROM public.pagamento_mensalidades" in sql:
            self.linhas = [{"mensalidade_id": m, "valor_alocado": v}
                           for p, m, v in banco.alocacoes if p == params[0]]
        else:
            raise AssertionError(f"SQL inesperado: {sql}")

    def fetchone(self):
        return self.linhas[0] if self.linhas else None

    def fetchall(self):
        return self.linhas


def _usar(monkeypatch, banco):
    monkeypatch.setattr(financeiro_model, "get_connection", banco.conexao)
    return banco


def _corpo(valor="150.00", **extras):
    return {"meio": "pix", "valor_informado": valor,
            "mensalidades": [{"mensalidade_id": MENSALIDADE, "valor_alocado": valor}], **extras}


def _pagar(cliente, corpo, **headers):
    return cliente.post(URL_PAGAMENTO, json=corpo, headers=_headers(**headers))


# --------------------------------------------------------------- (a) quitação
@pytest.mark.parametrize("vencimento", [date(2026, 12, 3), date(2026, 12, 1), date(2026, 10, 5)],
                         ids=["antecipado", "no_dia", "atrasado"])
def test_quitacao_integral_em_qualquer_data(cliente, monkeypatch, vencimento):
    banco = _usar(monkeypatch, BancoFalso(vencimento=vencimento))

    resposta = _pagar(cliente, _corpo())

    assert resposta.status_code == 201, resposta.get_json()
    assert resposta.get_json()["valor_informado"] == "150.00"
    assert len(banco.pagamentos) == 1
    assert "Idempotent-Replayed" not in resposta.headers
    assert not any("idempotency" in sql for sql in banco.sqls)  # sem chave


@pytest.mark.parametrize("valor, status, codigo", [
    ("149.99", 422, "PAGAMENTO_PARCIAL_NAO_PERMITIDO"),
    ("150.01", 409, "VALOR_EXCEDE_SALDO"),
])
def test_valor_diferente_do_saldo_e_recusado(cliente, monkeypatch, valor, status, codigo):
    banco = _usar(monkeypatch, BancoFalso())

    resposta = _pagar(cliente, _corpo(valor))
    corpo = resposta.get_json()

    assert (resposta.status_code, corpo["codigo"], corpo["mensalidade_id"]) == (status, codigo, MENSALIDADE)
    assert corpo.get("saldo") == ("150.00" if status == 422 else None)
    assert not banco.pagamentos


def test_parcela_legada_parcial_quita_o_saldo_restante(cliente, monkeypatch):
    _usar(monkeypatch, BancoFalso(pago="50.00"))

    assert _pagar(cliente, _corpo("150.00")).status_code == 409
    assert _pagar(cliente, _corpo("40.00")).get_json()["saldo"] == "100.00"
    assert _pagar(cliente, _corpo("100.00")).status_code == 201


def test_parcela_quitada(cliente, monkeypatch):
    _usar(monkeypatch, BancoFalso(pago="150.00"))

    resposta = _pagar(cliente, _corpo())

    assert (resposta.status_code, resposta.get_json()["codigo"]) == (409, "MENSALIDADE_JA_QUITADA")


def test_professor_continua_sem_registrar_pagamento(cliente, monkeypatch):
    banco = _usar(monkeypatch, BancoFalso())
    resposta = cliente.post(URL_PAGAMENTO, json=_corpo(), headers=_headers(PROFESSOR))
    assert resposta.status_code == 403
    assert not banco.sqls


# --------------------------------------------------------------- (c) recebido_em
@pytest.mark.parametrize("enviado, gravado", [
    (None, None),
    ("2026-12-01", None),  # hoje, antes das 12h: NOW()
    ("2026-11-30", datetime(2026, 11, 30, 12, 0, tzinfo=FUSO_SP)),
    ("2026-09-02", datetime(2026, 9, 2, 12, 0, tzinfo=FUSO_SP)),  # 90 dias
    ("2026-11-30T18:20:00-03:00", datetime.fromisoformat("2026-11-30T18:20:00-03:00")),
    ("2026-12-01T12:04:00Z", datetime.fromisoformat("2026-12-01T12:04:00+00:00")),  # +4 min
])
def test_recebido_em_aceito(cliente, monkeypatch, enviado, gravado):
    banco = _usar(monkeypatch, BancoFalso())

    resposta = _pagar(cliente, _corpo(recebido_em=enviado))

    assert resposta.status_code == 201, resposta.get_json()
    assert banco.parametros_insert[3] == gravado
    assert "COALESCE(%s, NOW()), NOW()" in banco.sqls[-2]  # validado_em sempre NOW()


@pytest.mark.parametrize("enviado, status, codigo", [
    ("30/11/2026", 400, "RECEBIDO_EM_INVALIDO"),
    ("2026-02-30", 400, "RECEBIDO_EM_INVALIDO"),
    ("2026-11-30T18:20:00", 400, "RECEBIDO_EM_INVALIDO"),
    ("2026-11-30 18:20:00-03:00", 400, "RECEBIDO_EM_INVALIDO"),
    ("", 400, "RECEBIDO_EM_INVALIDO"),
    (20261130, 400, "RECEBIDO_EM_INVALIDO"),
    ("2026-12-02", 422, "RECEBIDO_EM_FUTURO"),
    ("2026-12-01T09:06:00-03:00", 422, "RECEBIDO_EM_FUTURO"),
    ("2026-09-01", 422, "RECEBIDO_EM_MUITO_ANTIGO"),
    ("2026-09-01T23:59:00-03:00", 422, "RECEBIDO_EM_MUITO_ANTIGO"),
    ("0001-01-01T00:00:00+14:00", 422, "RECEBIDO_EM_MUITO_ANTIGO"),
])
def test_recebido_em_recusado(cliente, monkeypatch, enviado, status, codigo):
    banco = _usar(monkeypatch, BancoFalso())

    resposta = _pagar(cliente, _corpo(recebido_em=enviado))

    assert (resposta.status_code, resposta.get_json().get("codigo")) == (status, codigo)
    assert not banco.pagamentos


# --------------------------------------------------------------- (d) idempotência
def _chave():
    return {"Idempotency-Key": str(uuid.uuid4())}


def test_replay_devolve_o_mesmo_recibo_sem_gravar(cliente, monkeypatch):
    banco = _usar(monkeypatch, BancoFalso())
    chave = _chave()

    primeiro = _pagar(cliente, _corpo(), **chave)
    repetido = _pagar(cliente, _corpo("150"), **{"Idempotency-Key": chave["Idempotency-Key"].upper()})

    assert (primeiro.status_code, repetido.status_code) == (201, 200)
    assert repetido.get_json() == primeiro.get_json()
    assert repetido.headers["Idempotent-Replayed"] == "true"
    assert len(banco.pagamentos) == len(banco.alocacoes) == 1


def test_replay_vale_mesmo_depois_do_prazo_de_90_dias(cliente, monkeypatch):
    _usar(monkeypatch, BancoFalso())
    chave = _chave()
    corpo = _corpo(recebido_em="2026-09-02")
    assert _pagar(cliente, corpo, **chave).status_code == 201

    _fixar_agora(monkeypatch, 2026, 12, 5, 9, 0)

    assert _pagar(cliente, corpo, **chave).status_code == 200


@pytest.mark.parametrize("outro", [
    _corpo(observacao="outra"), _corpo(recebido_em="2026-11-30"), _corpo("100.00"),
])
def test_chave_reusada_com_outro_conteudo(cliente, monkeypatch, outro):
    banco = _usar(monkeypatch, BancoFalso())
    chave = _chave()
    _pagar(cliente, _corpo(), **chave)

    resposta = _pagar(cliente, outro, **chave)

    assert (resposta.status_code, resposta.get_json()["codigo"]) == (409, "IDEMPOTENCY_KEY_REUSADA")
    assert len(banco.pagamentos) == 1


@pytest.mark.parametrize("chave", [
    "", "abc", str(uuid.uuid1()), uuid.uuid4().hex, "{%s}" % uuid.uuid4(),
])
def test_chave_invalida(cliente, monkeypatch, chave):
    banco = _usar(monkeypatch, BancoFalso())

    resposta = _pagar(cliente, _corpo(), **{"Idempotency-Key": chave})

    assert (resposta.status_code, resposta.get_json()["codigo"]) == (400, "IDEMPOTENCY_KEY_INVALIDA")
    assert not banco.sqls


@pytest.mark.parametrize("mesmo_conteudo, status", [(True, 200), (False, 409)])
def test_corrida_com_unique_violation(cliente, monkeypatch, mesmo_conteudo, status):
    banco = _usar(monkeypatch, BancoFalso())
    chave = str(uuid.uuid4())
    itens = [{"mensalidade_id": MENSALIDADE, "valor_alocado": Decimal("150.00")}]
    resumo = financeiro_service._hash_pagamento(
        ALUNO, "pix", Decimal("150.00"), itens, None if mesmo_conteudo else "x", None)
    banco.corrida = {
        "id": 77, "aluno_id": ALUNO, "meio": "pix", "situacao": "confirmado",
        "valor_informado": Decimal("150.00"), "recebido_em": datetime(2026, 12, 1, 9, 0, tzinfo=FUSO_SP),
        "idempotency_key": chave, "idempotency_hash": resumo,
    }

    resposta = _pagar(cliente, _corpo(), **{"Idempotency-Key": chave})

    assert resposta.status_code == status, resposta.get_json()
    assert [p["id"] for p in banco.pagamentos] == [77]
    if mesmo_conteudo:
        assert resposta.get_json()["id"] == 77
        assert resposta.headers["Idempotent-Replayed"] == "true"


def test_cors_aceita_e_expoe_os_cabecalhos(cliente, monkeypatch):
    origem = {"Origin": "http://localhost:5173"}
    preflight = cliente.options(URL_PAGAMENTO, headers={
        **origem, "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization,content-type,idempotency-key",
    })
    assert "idempotency-key" in preflight.headers["Access-Control-Allow-Headers"].lower()

    _usar(monkeypatch, BancoFalso())
    resposta = cliente.post(URL_PAGAMENTO, json=_corpo(), headers={**_headers(), **origem})
    assert "Idempotent-Replayed" in resposta.headers["Access-Control-Expose-Headers"]


# --------------------------------------------------------------- (b) atrasados
@pytest.mark.parametrize("query, esperado", [
    ("", False), ("&incluir_atrasados=false", False), ("&incluir_atrasados=true", True),
])
def test_listagem_repassa_incluir_atrasados(cliente, monkeypatch, query, esperado):
    itens = [{"id": 1, "atraso_anterior": True}, {"id": 2, "atraso_anterior": False}]
    listar = MagicMock(return_value=itens)
    monkeypatch.setattr(FinanceiroModel, "listar_mensalidades", listar)

    resposta = cliente.get(f"/financeiro/mensalidades?inicio=2026-12{query}", headers=_headers())

    assert resposta.get_json()["total"] == 2
    assert resposta.get_json()["mensalidades"] == itens
    assert listar.call_args.kwargs == {"incluir_atrasados": esperado}


def test_listagem_recusa_valor_invalido(cliente):
    resposta = cliente.get("/financeiro/mensalidades?incluir_atrasados=1", headers=_headers())
    assert resposta.status_code == 400


def test_sql_da_listagem_com_atrasados(monkeypatch):
    conexao = MagicMock()
    cursor = conexao.cursor.return_value.__enter__.return_value
    monkeypatch.setattr(financeiro_model, "get_connection", lambda: conexao)
    inicio, fim = date(2026, 12, 1), date(2027, 4, 1)

    FinanceiroModel.listar_mensalidades(inicio, fim, 5, "vencido", incluir_atrasados=True)

    sql, params = cursor.execute.call_args.args
    assert sql.count("%s") == len(params)
    assert params == (inicio, inicio, fim, True, inicio, 5, 5, "vencido", "vencido")
    assert "NOT atraso_anterior OR saldo > 0" in sql
    assert "ORDER BY vencimento" in sql


# --------------------------------------------------------------- (f) 1ª parcela
@pytest.mark.parametrize("agora, inicio, dia, esperado, ajustado", [
    ((2026, 12, 15), date(2026, 12, 1), 10, date(2027, 1, 1), True),   # dez -> jan
    ((2026, 12, 15), date(2026, 12, 1), 15, date(2026, 12, 1), False),  # vence hoje
    ((2026, 12, 15), date(2026, 12, 1), 20, date(2026, 12, 1), False),
    ((2026, 12, 15), date(2026, 11, 1), 10, date(2026, 11, 1), False),  # retroativo
    ((2026, 12, 15), date(2027, 1, 1), 10, date(2027, 1, 1), False),
    ((2026, 11, 20), date(2026, 11, 1), 3, date(2026, 12, 1), True),
])
def test_ajuste_do_inicio(monkeypatch, agora, inicio, dia, esperado, ajustado):
    _fixar_agora(monkeypatch, *agora, 9, 0)
    assert ajustar_inicio_ciclo(inicio, dia) == (esperado, ajustado)


def test_contratacao_informa_inicio_efetivo(cliente, monkeypatch):
    _fixar_agora(monkeypatch, 2026, 12, 15, 9, 0)
    contratar = MagicMock(return_value={"aluno_plano_id": 7, "inicio_em": "2027-01-01"})
    monkeypatch.setattr(FinanceiroModel, "contratar_aluno", contratar)

    resposta = cliente.post(f"/financeiro/alunos/{ALUNO}/plano", headers=_headers(),
                            json={"plano_id": 3, "inicio_em": "2026-12-01", "dia_vencimento": 10})

    assert resposta.status_code == 201
    assert contratar.call_args.args == (ALUNO, 3, date(2027, 1, 1), 10)
    assert resposta.get_json()["inicio_ajustado"] is True
    assert resposta.get_json()["inicio_em"] == "2027-01-01"


def test_troca_tambem_ajusta_o_inicio(cliente, monkeypatch):
    _fixar_agora(monkeypatch, 2026, 12, 15, 9, 0)
    trocar = MagicMock(return_value={"aluno_plano_id": 8})
    monkeypatch.setattr(FinanceiroPlanosModel, "trocar_plano", trocar)

    resposta = cliente.put(f"/financeiro/alunos/{ALUNO}/planos/7", headers=_headers(),
                           json={"plano_id": 3, "inicio_em": "2026-12-01", "dia_vencimento": 10})

    assert resposta.status_code == 200
    assert trocar.call_args.args == (ALUNO, 7, 3, date(2027, 1, 1), 10)
    assert trocar.call_args.kwargs == {"inicio_ajustado": True}
    assert resposta.get_json() == {"aluno_plano_id": 8, "inicio_em": "2027-01-01", "inicio_ajustado": True}


# --------------------------------------------------------------- (e) alertas
def test_alertas(cliente, monkeypatch):
    def linha(vinculo, fim):
        return {"aluno_plano_id": vinculo, "aluno_id": 1, "aluno_nome": "Aluna Ficticia", "plano_id": 3,
                "plano_nome": "Plano", "plano_ativo": True, "fim_em": fim,
                "valor_ciclo": Decimal("300.00"), "dia_vencimento": 10}

    listar = MagicMock(return_value=[linha(1, date(2026, 11, 30)), linha(2, date(2026, 12, 31))])
    monkeypatch.setattr(FinanceiroPlanosModel, "listar_alertas", listar)

    resposta = cliente.get("/financeiro/planos/alertas", headers=_headers())
    corpo = resposta.get_json()

    assert resposta.status_code == 200
    assert (corpo["dias"], corpo["total"]) == (30, 2)
    assert [(a["alerta"], a["dias_restantes"], a["fim_em"]) for a in corpo["alertas"]] == [
        ("encerrado", -1, "2026-11-30"), ("vencendo", 30, "2026-12-31")]
    assert set(corpo["alertas"][0]) == {
        "aluno_plano_id", "aluno_id", "aluno_nome", "plano_id", "plano_nome", "plano_ativo",
        "fim_em", "dias_restantes", "alerta", "valor_ciclo", "dia_vencimento"}
    assert listar.call_args.args == (date(2026, 12, 1), date(2026, 12, 31), date(2026, 10, 2))


@pytest.mark.parametrize("dias", ["0", "91", "-1", "abc", "", "²"])
def test_alertas_dias_invalido(cliente, dias):
    resposta = cliente.get("/financeiro/planos/alertas", query_string={"dias": dias}, headers=_headers())
    assert resposta.status_code == 400


@pytest.mark.parametrize("metodo, url", [
    ("get", "/financeiro/planos/alertas"), ("post", "/financeiro/alunos/10/planos/7/renovar"),
])
def test_rotas_novas_sao_restritas_a_gestao(cliente, metodo, url):
    assert getattr(cliente, metodo)(url, headers=_headers(PROFESSOR)).status_code == 403
    assert getattr(cliente, metodo)(url).status_code == 401


# --------------------------------------------------------------- (e) renovação
URL_RENOVAR = f"/financeiro/alunos/{ALUNO}/planos/7/renovar"


def _renovacao(monkeypatch, *, vinculo=None, sucessor=None, plano={"ativo": True}, contratar=None):
    base = {"id": 7, "plano_id": 3, "fim_em": date(2026, 12, 31), "dia_vencimento": 10, "situacao": "ativo"}
    linhas = [{"id": ALUNO}, None if vinculo == "ausente" else {**base, **(vinculo or {})}, sucessor, plano]
    conexao = MagicMock()
    conexao.cursor.return_value.__enter__.return_value.fetchone.side_effect = linhas
    monkeypatch.setattr(financeiro_planos_model, "get_connection", lambda: conexao)
    contratar = contratar or MagicMock(side_effect=lambda cursor, aluno, p, inicio, dia: {
        "aluno_plano_id": 8, "plano_id": p, "inicio_em": inicio.isoformat()})
    monkeypatch.setattr(FinanceiroModel, "contratar_aluno_no_cursor", contratar)
    return conexao, contratar


@pytest.mark.parametrize("agora, fim, dia, inicio, ajustado", [
    ((2026, 12, 1), date(2026, 12, 31), 10, date(2027, 1, 1), False),
    ((2026, 12, 1), date(2026, 10, 31), 10, date(2026, 12, 1), False),  # encerrado há meses
    ((2026, 12, 15), date(2026, 10, 31), 10, date(2027, 1, 1), True),   # regra (f), dez -> jan
    ((2026, 12, 15), date(2026, 11, 30), 20, date(2026, 12, 1), False),
])
def test_renovacao_sem_corpo(cliente, monkeypatch, agora, fim, dia, inicio, ajustado):
    _fixar_agora(monkeypatch, *agora, 9, 0)
    conexao, contratar = _renovacao(monkeypatch, vinculo={"fim_em": fim, "dia_vencimento": dia})

    resposta = cliente.post(URL_RENOVAR, headers=_headers())

    assert resposta.status_code == 201, resposta.get_json()
    assert contratar.call_args.args[1:] == (ALUNO, 3, inicio, dia)
    assert resposta.get_json()["renovado_de"] == 7
    assert resposta.get_json()["inicio_ajustado"] is ajustado
    conexao.commit.assert_called_once()


def test_renovacao_com_novo_plano_e_dia(cliente, monkeypatch):
    _, contratar = _renovacao(monkeypatch)

    resposta = cliente.post(URL_RENOVAR, json={"plano_id": 4, "dia_vencimento": 5}, headers=_headers())

    assert resposta.status_code == 201
    assert contratar.call_args.args[1:] == (ALUNO, 4, date(2027, 1, 1), 5)


@pytest.mark.parametrize("cenario, status, codigo", [
    ({"vinculo": "ausente"}, 404, None),
    ({"vinculo": {"situacao": "cancelado"}}, 422, "VINCULO_CANCELADO"),
    ({"plano": {"ativo": False}}, 422, "PLANO_INATIVO"),
    ({"plano": None}, 404, None),
    ({"sucessor": {"?column?": 1}}, 409, "JA_RENOVADO"),
    ({"contratar": MagicMock(side_effect=ContratoSobreposto("sobreposto"))}, 409, "JA_RENOVADO"),
])
def test_renovacao_recusada(cliente, monkeypatch, cenario, status, codigo):
    conexao, _ = _renovacao(monkeypatch, **cenario)

    resposta = cliente.post(URL_RENOVAR, headers=_headers())

    assert (resposta.status_code, resposta.get_json().get("codigo")) == (status, codigo)
    conexao.commit.assert_not_called()
    conexao.rollback.assert_called()


@pytest.mark.parametrize("corpo", ["texto", "[1]", '{"plano_id": 0}', '{"dia_vencimento": 29}', "{quebrado"])
def test_renovacao_corpo_invalido(cliente, corpo):
    resposta = cliente.post(URL_RENOVAR, data=corpo, content_type="application/json", headers=_headers())
    assert resposta.status_code == 400


# --------------------------------------------------------------- (f) POST /alunos com plano
@pytest.mark.parametrize("agora, dia, inicio, ajustado", [
    ((2026, 12, 15), 10, date(2027, 1, 1), True),
    ((2026, 12, 15), 15, date(2026, 12, 1), False),
    ((2026, 12, 15), 20, date(2026, 12, 1), False),
])
def test_cadastro_de_aluno_com_plano_aplica_regra_f(cliente, monkeypatch, agora, dia, inicio, ajustado):
    _fixar_agora(monkeypatch, *agora, 9, 0)
    criar = MagicMock(return_value=(50, {"aluno_plano_id": 7, "inicio_em": inicio.isoformat()}))
    monkeypatch.setattr(AlunosModel, "criar_aluno_com_plano", criar)

    resposta = cliente.post("/alunos", headers=_headers(), json={
        "nome": "Aluna Ficticia",
        "plano": {"plano_id": 3, "inicio_em": "2026-12-01", "dia_vencimento": dia},
    })

    assert resposta.status_code == 201, resposta.get_json()
    assert criar.call_args.args[-3:] == (3, inicio, dia)
    assert resposta.get_json()["plano"]["inicio_em"] == inicio.isoformat()
    assert resposta.get_json()["plano"]["inicio_ajustado"] is ajustado


# --------------------------------------------------------------- FluirIA
ALUNA_IA = {"id": ALUNO, "nome": "Aluna Ficticia"}
# parcela legada: 150,00 com 50,00 já pagos
PARCELA_IA = {"id": MENSALIDADE, "status_pagamento": "vencido", "saldo": Decimal("100.00"),
              "valor": Decimal("150.00"), "vencimento": date(2026, 11, 3), "plano_nome": "Plano"}


@pytest.fixture
def ia(monkeypatch):
    """Consultor com IA, banco e gravação de proposta simulados."""
    criar = MagicMock(side_effect=lambda usuario, dados, **k: {"dados": dados, **k})
    monkeypatch.setattr(consultor_service.ConsultorModel, "criar_proposta", criar)
    monkeypatch.setattr(consultor_service.AlunosModel, "buscar_alunos_por_nome", lambda nome: [ALUNA_IA])
    monkeypatch.setattr(consultor_service.AlunosModel, "buscar_todos_alunos", lambda: [ALUNA_IA])
    monkeypatch.setattr(consultor_service.TurmasModel, "listar_turmas", lambda **k: [])
    monkeypatch.setattr(FinanceiroModel, "listar_planos", lambda: [])
    monkeypatch.setattr(FinanceiroModel, "listar_mensalidades", lambda *a, **k: [PARCELA_IA])
    return criar


def _perguntar(monkeypatch, acao, dados_acao):
    monkeypatch.setattr(consultor_service, "autorizar", lambda u: ADMIN)
    monkeypatch.setattr(consultor_service, "validar_entrada", lambda d: ("baixa", None, []))
    monkeypatch.setattr(consultor_service, "_bloqueio_por_perfil", lambda *a: None)
    monkeypatch.setattr(consultor_service, "_perfil_do_usuario", lambda u: "admin")
    monkeypatch.setattr(consultor_service, "gerar_resposta", lambda *a, **k: {
        "acao": acao, "dados_acao": dados_acao, "alunos": [], "aluno_alvo": None,
        "mensagem": "texto da IA", "explicacao": "Vou registrar R$ 40,00", "uso": {}})
    return consultor_service.preparar_mensagem({"mensagem": "baixa"}, ADMIN)


@pytest.mark.parametrize("valor", [None, "", "100", "100,00", "R$ 100,00", 100.0])
def test_ia_propoe_o_saldo_integral_da_parcela_legada(ia, monkeypatch, valor):
    resposta = _perguntar(monkeypatch, "registrar_pagamento", {"aluno_nome": "Aluna", "valor": valor})

    assert resposta["proposta"]["dados"]["valor"] == "100.00"
    assert "R$ 100,00" in resposta["proposta"]["explicacao_humana"]
    assert "40,00" not in resposta["proposta"]["explicacao_humana"]


@pytest.mark.parametrize("valor", ["40", "99,99", "metade"])
def test_ia_nao_propoe_pagamento_parcial(ia, monkeypatch, valor):
    resposta = _perguntar(monkeypatch, "registrar_pagamento", {"aluno_nome": "Aluna", "valor": valor})

    assert resposta["proposta"] is None
    assert "R$ 100,00" in resposta["mensagem"]
    ia.assert_not_called()


def test_ia_valor_maior_propoe_so_o_saldo_e_avisa(ia, monkeypatch):
    resposta = _perguntar(monkeypatch, "registrar_pagamento", {"aluno_nome": "Aluna", "valor": "1.500"})

    assert resposta["proposta"]["dados"]["valor"] == "100.00"
    assert "maior que o saldo" in resposta["proposta"]["explicacao_humana"]


def test_ia_lote_so_com_parcial_nao_gera_proposta(ia, monkeypatch):
    resposta = _perguntar(monkeypatch, "executar_lote", {
        "pagamentos_registrar": [{"aluno_nome": "Aluna", "valor": "40"}]})

    assert resposta["proposta"] is None
    assert "parcial não é permitido" in resposta["mensagem"]
    ia.assert_not_called()


def test_ia_lote_exclui_o_parcial_e_quita_o_integral(ia, monkeypatch):
    resposta = _perguntar(monkeypatch, "executar_lote", {"pagamentos_registrar": [
        {"aluno_nome": "Aluna", "valor": "40"}, {"aluno_nome": "Aluna", "valor": ""}]})

    assert [p["valor"] for p in resposta["proposta"]["dados"]["pagamentos_registrar"]] == ["100.00"]
    assert "parcial não é permitido" in resposta["proposta"]["explicacao_humana"]
    assert "40,00" not in resposta["proposta"]["explicacao_humana"]
    assert "parcial não é permitido" in resposta["mensagem"]


@pytest.mark.parametrize("valor, ok", [("40.00", False), ("100.00", True)])
def test_ia_confirmacao_so_aceita_o_saldo_integral(monkeypatch, valor, ok):
    banco = _usar(monkeypatch, BancoFalso(pago="50.00"))
    dados = {"aluno_id": ALUNO, "mensalidade_id": MENSALIDADE, "valor": valor, "meio": "pix"}

    if ok:
        assert ConsultorModel._executar_acao_externa("registrar_pagamento", dados, ADMIN)["pagamento"]
        assert len(banco.pagamentos) == 2
    else:
        with pytest.raises(ConsultorError) as erro:
            ConsultorModel._executar_acao_externa("registrar_pagamento", dados, ADMIN)
        assert "parcial não é permitido" in str(erro.value)
        assert len(banco.pagamentos) == 1


# --------------------------------------------------------------- ressalvas da revisão
@pytest.mark.parametrize("valor", [0, "0", "-50", "0,00"])
@pytest.mark.parametrize("lote", [False, True], ids=["unitario", "lote"])
def test_ia_valor_zero_ou_negativo_nao_gera_proposta(ia, monkeypatch, valor, lote):
    item = {"aluno_nome": "Aluna", "valor": valor}
    resposta = _perguntar(monkeypatch, "executar_lote" if lote else "registrar_pagamento",
                          {"pagamentos_registrar": [item]} if lote else item)

    assert resposta["proposta"] is None
    assert "R$ 100,00" in resposta["mensagem"]
    ia.assert_not_called()


def test_ia_lote_com_pagamentos_usa_texto_fixo_com_a_soma(ia, monkeypatch):
    resposta = _perguntar(monkeypatch, "executar_lote", {"pagamentos_registrar": [
        {"aluno_nome": "Aluna"}, {"aluno_nome": "Aluna", "valor": "100"}]})

    texto = resposta["proposta"]["explicacao_humana"]
    assert "2 pagamento(s)" in texto and "R$ 200,00" in texto
    assert "40,00" not in texto  # texto livre da IA


def test_ia_lote_aluno_nao_localizado_le_valor_no_formato_brasileiro(ia, monkeypatch):
    monkeypatch.setattr(consultor_service.AlunosModel, "buscar_alunos_por_nome", lambda nome: [])
    monkeypatch.setattr(consultor_service.AlunosModel, "buscar_todos_alunos", lambda: [])

    resposta = _perguntar(monkeypatch, "executar_lote", {
        "pagamentos_registrar": [{"aluno_nome": "Desconhecida", "valor": "R$ 1.500,00"}]})

    proposta = resposta["proposta"]
    assert proposta["dados"]["pagamentos_registrar"][0]["valor"] == "1500.00"
    assert "R$ 0,00" in proposta["explicacao_humana"]
    assert "sem mensalidade localizada" in proposta["explicacao_humana"]


@pytest.mark.parametrize("fim_em, codigo", [
    (date(2026, 12, 31), "USAR_RENOVACAO"),  # último mês do vínculo
    (date(2026, 10, 31), None),  # já encerrado antes do pedido: mensagem de vigência
])
def test_troca_no_ultimo_mes_orienta_renovacao(cliente, monkeypatch, fim_em, codigo):
    _fixar_agora(monkeypatch, 2026, 12, 15, 9, 0)
    conexao = MagicMock()
    conexao.cursor.return_value.__enter__.return_value.fetchone.side_effect = [
        {"id": ALUNO},
        {"id": 7, "aluno_id": ALUNO, "plano_id": 3, "inicio_em": date(2026, 1, 1),
         "fim_em": fim_em, "situacao": "ativo"},
    ]
    monkeypatch.setattr(financeiro_planos_model, "get_connection", lambda: conexao)

    resposta = cliente.put(f"/financeiro/alunos/{ALUNO}/planos/7", headers=_headers(),
                           json={"plano_id": 4, "inicio_em": "2026-12-01", "dia_vencimento": 10})

    assert (resposta.status_code, resposta.get_json().get("codigo")) == (409, codigo)
    assert ("renovação" in resposta.get_json()["erro"]) is bool(codigo)
    conexao.commit.assert_not_called()


@pytest.mark.parametrize("dias", ["9" * 5000, "00030"])
def test_alertas_dias_gigante_retorna_400(cliente, dias):
    resposta = cliente.get("/financeiro/planos/alertas", query_string={"dias": dias}, headers=_headers())
    assert resposta.status_code == 400


# --------------------------------------------------------------- alinhamento com o frontend (FluirIA)
@pytest.mark.parametrize("pago, saldo, exibido", [
    (Decimal("50.00"), Decimal("100.00"), "R$ 100,00"),  # legada paga em parte
    (Decimal("0"), Decimal("150.00"), "R$ 150,00"),
    (Decimal("150.00"), Decimal("0.00"), "R$ 150,00"),  # quitada mostra o valor
    (None, None, "R$ 150,00"),
])
def test_mensalidade_normalizada_mostra_o_saldo_restante(pago, saldo, exibido):
    linha = {**PARCELA_IA, "valor_pago": pago, "saldo": saldo}

    normalizada = _normalizar_mensalidade_consulta(linha)

    assert normalizada["valor_pago"] == float(pago or 0)
    assert normalizada["valor_formatado"] == exibido
    assert normalizada["valor"] == 150.0


@pytest.mark.parametrize("ajustado", [True, False])
def test_ia_vincular_plano_informa_inicio_ajustado(monkeypatch, ajustado):
    inicio = "2027-01-01" if ajustado else "2026-12-01"
    monkeypatch.setattr(FinanceiroService, "contratar_aluno", lambda aluno, dados: {
        "aluno_plano_id": 7, "inicio_em": inicio, "inicio_ajustado": ajustado})

    resultado = ConsultorModel._executar_acao_externa(
        "vincular_plano",
        {"aluno_id": ALUNO, "plano_id": 3, "dia_vencimento": 10, "inicio_em": "2026-12-01"}, ADMIN)

    assert ("01/01/2027" in resultado["mensagem"]) is ajustado
    assert ("1ª parcela" in resultado["mensagem"]) is ajustado


def _espiar_listagem(monkeypatch):
    listar = MagicMock(return_value=[PARCELA_IA])
    monkeypatch.setattr(FinanceiroModel, "listar_mensalidades", listar)
    return listar


@pytest.mark.parametrize("acao", ["registrar_pagamento", "executar_lote"])
def test_ia_baixa_inclui_atrasados_antigos(ia, monkeypatch, acao):
    listar = _espiar_listagem(monkeypatch)
    item = {"aluno_nome": "Aluna"}

    _perguntar(monkeypatch, acao, {"pagamentos_registrar": [item]} if acao == "executar_lote" else item)

    assert listar.call_args.kwargs == {"incluir_atrasados": True}


def test_ia_consulta_inclui_atrasados_antigos(monkeypatch):
    listar = _espiar_listagem(monkeypatch)

    ConsultorModel.executar_consulta_estruturada("consultar_financeiro", {"aluno_id": ALUNO, "tipo": "mensalidades"})

    assert listar.call_args.kwargs == {"incluir_atrasados": True}


# --------------------------------------------------------------- pagamento adiantado
URL_ABERTAS = f"/financeiro/alunos/{ALUNO}/mensalidades/abertas"


def _aberta(mid, competencia, status="pendente"):
    return {"id": mid, "aluno_id": ALUNO, "competencia": competencia,
            "vencimento": competencia.replace(day=3), "valor": Decimal("150.00"),
            "saldo": Decimal("150.00"), "valor_pago": Decimal("0"), "status_pagamento": status}


def test_abertas_traz_atrasada_atual_e_futura_distante(cliente, monkeypatch):
    linhas = [_aberta(1, date(2026, 3, 1), "vencido"), _aberta(2, date(2026, 12, 1)),
              _aberta(3, date(2027, 9, 1))]
    monkeypatch.setattr(FinanceiroModel, "listar_abertas", lambda aluno: (linhas, None))

    corpo = cliente.get(URL_ABERTAS, headers=_headers()).get_json()

    assert (corpo["aluno_id"], corpo["total"], corpo["ultimo_vinculo"]) == (ALUNO, 3, None)
    assert [(m["id"], m["futura"], m["atraso_anterior"]) for m in corpo["mensalidades"]] == [
        (1, False, True), (2, False, False), (3, True, False)]
    assert corpo["mensalidades"][2]["competencia"] == "2027-09-01"


def test_abertas_vazia_com_ultimo_vinculo(cliente, monkeypatch):
    vinculo = {"aluno_plano_id": 7, "plano_id": 3, "plano_nome": "Plano", "plano_ativo": True,
               "duracao_meses": 3, "valor_ciclo": Decimal("300.00"),
               "fim_em": date(2026, 11, 30), "dia_vencimento": 10}
    monkeypatch.setattr(FinanceiroModel, "listar_abertas", lambda aluno: ([], vinculo))

    corpo = cliente.get(URL_ABERTAS, headers=_headers()).get_json()

    assert (corpo["total"], corpo["mensalidades"]) == (0, [])
    assert corpo["ultimo_vinculo"] == {**vinculo, "valor_ciclo": "300.00", "fim_em": "2026-11-30"}


def test_abertas_aluno_inexistente_e_perfis(cliente, monkeypatch):
    monkeypatch.setattr(FinanceiroModel, "listar_abertas", lambda aluno: None)

    assert cliente.get(URL_ABERTAS, headers=_headers()).status_code == 404
    assert cliente.get(URL_ABERTAS, headers=_headers(PROFESSOR)).status_code == 403
    assert cliente.get(URL_ABERTAS).status_code == 401


def test_abertas_sql_sem_janela_de_meses(monkeypatch):
    conexao = MagicMock()
    cursor = conexao.cursor.return_value.__enter__.return_value
    monkeypatch.setattr(financeiro_model, "get_connection", lambda: conexao)

    FinanceiroModel.listar_abertas(ALUNO)

    sql = cursor.execute.call_args_list[1].args[0]
    assert "competencia >=" not in sql and "competencia <" not in sql
    assert "valor > valor_pago" in sql and "ORDER BY vencimento, id" in sql


class BancoRenovacao(BancoFalso):
    """Vínculo 7 terminado, três parcelas novas a cada contratação, com commit/rollback."""

    def __init__(self, abertas=False, falhar_no_pagamento=False):
        super().__init__()
        self.mensalidades, self.vinculos = {}, []
        self.abertas, self.falhar = abertas, falhar_no_pagamento

    def conexao(self):
        conexao = MagicMock()
        conexao.cursor.return_value.__enter__.return_value = CursorRenovacao(self)
        conexao.commit.side_effect = self._commit
        conexao.rollback.side_effect = self._rollback
        return conexao

    def _rollback(self):
        self.pendentes.clear()
        gravados = {linha["id"] for linha in self.vinculos}
        self.mensalidades = {k: v for k, v in self.mensalidades.items() if v["vinculo"] in gravados}


class CursorRenovacao(CursorFalso):
    def execute(self, sql, params=None):
        banco = self.banco
        if "antigo.fim_em AS fim_anterior" in sql:
            novo = banco.vinculos[0]
            self.linhas = [{**novo, "fim_anterior": date(2026, 11, 30),
                            "validado_em": datetime(2026, 12, 1, 9, 0, tzinfo=FUSO_SP)}]
        elif "SELECT id, competencia, vencimento, valor" in sql:
            self.linhas = [m for m in banco.mensalidades.values() if m["vinculo"] == params[0]]
        elif "SELECT id, plano_id, fim_em, dia_vencimento, situacao" in sql:
            self.linhas = [{"id": 7, "plano_id": 3, "fim_em": date(2026, 11, 30),
                            "dia_vencimento": 10, "situacao": "ativo"}]
        elif "AND inicio_em > %s" in sql:
            self.linhas = [{"?column?": 1}] if banco.vinculos else []
        elif "AND m.valor > COALESCE" in sql:
            self.linhas = [{"?column?": 1}] if banco.abertas else []
        elif "SELECT ativo FROM public.planos" in sql:
            self.linhas = [{"ativo": True}]
        elif "INSERT INTO public.pagamento_mensalidades" in sql and banco.falhar:
            raise RuntimeError("falha simulada ao gravar a alocação")
        else:
            super().execute(sql, params)


def _contratar_falso(banco):
    def contratar(cursor, aluno_id, plano_id, inicio_em, dia):
        parcelas = []
        for n in range(3):
            competencia = financeiro_model.primeiro_dia_outro_mes(inicio_em, n)
            banco.mensalidades[200 + n] = {
                "id": 200 + n, "vinculo": 8, "competencia": competencia,
                "vencimento": competencia.replace(day=dia), "valor": Decimal("100.00")}
            parcelas.append({"id": 200 + n, "competencia": competencia.isoformat(),
                             "vencimento": competencia.replace(day=dia).isoformat(), "valor": "100"})
        fim = financeiro_model.primeiro_dia_outro_mes(inicio_em, 3) - timedelta(days=1)
        banco.pendentes.append(("vinculos", {
            "id": 8, "plano_id": plano_id, "inicio_em": inicio_em, "fim_em": fim,
            "valor_ciclo": Decimal("300.00")}))
        return {"aluno_plano_id": 8, "aluno_id": aluno_id, "plano_id": plano_id,
                "inicio_em": inicio_em.isoformat(), "fim_em": fim.isoformat(),
                "valor_ciclo": "300.00", "mensalidades": parcelas}
    return contratar


def _preparar_renovacao(monkeypatch, **opcoes):
    banco = BancoRenovacao(**opcoes)
    monkeypatch.setattr(financeiro_planos_model, "get_connection", banco.conexao)
    monkeypatch.setattr(FinanceiroModel, "contratar_aluno_no_cursor", _contratar_falso(banco))
    return banco


def _renovar(cliente, pagamento, **headers):
    return cliente.post(URL_RENOVAR, json={"pagamento": pagamento}, headers=_headers(**headers))


@pytest.mark.parametrize("quitar, valor, ids", [
    (None, "100.00", [200]), ("primeira", "100.00", [200]), ("todas", "300.00", [200, 201, 202]),
])
def test_renovar_pagando(cliente, monkeypatch, quitar, valor, ids):
    banco = _preparar_renovacao(monkeypatch)
    pagamento = {"meio": "pix", "recebido_em": "2026-11-30"}
    if quitar:
        pagamento["quitar"] = quitar

    resposta = _renovar(cliente, pagamento)
    corpo = resposta.get_json()

    assert resposta.status_code == 201, corpo
    assert corpo["pagamento"]["valor_informado"] == valor
    assert [m["mensalidade_id"] for m in corpo["pagamento"]["mensalidades"]] == ids
    assert corpo["contrato"] == {k: v for k, v in corpo.items() if k not in ("contrato", "pagamento")}
    assert (corpo["aluno_plano_id"], corpo["renovado_de"]) == (8, 7)
    assert (len(banco.vinculos), len(banco.pagamentos), len(banco.alocacoes)) == (1, 1, len(ids))
    assert banco.parametros_insert[3] == datetime(2026, 11, 30, 12, 0, tzinfo=FUSO_SP)


def test_renovar_pagando_e_atomico(cliente, monkeypatch):
    banco = _preparar_renovacao(monkeypatch, falhar_no_pagamento=True)

    resposta = _renovar(cliente, {"meio": "pix"})

    assert resposta.status_code == 500
    assert not (banco.vinculos or banco.pagamentos or banco.alocacoes or banco.mensalidades)


@pytest.mark.parametrize("pagamento, status, codigo", [
    ({"meio": "cheque"}, 400, None),
    ({}, 400, None),
    ("pix", 400, None),
    ({"meio": "pix", "quitar": "metade"}, 400, "QUITAR_INVALIDO"),
    ({"meio": "pix", "observacao": 5}, 400, None),
    ({"meio": "pix", "recebido_em": "ontem"}, 400, "RECEBIDO_EM_INVALIDO"),
    ({"meio": "pix", "recebido_em": "2026-12-02"}, 422, "RECEBIDO_EM_FUTURO"),
    ({"meio": "pix", "recebido_em": "2026-08-01"}, 422, "RECEBIDO_EM_MUITO_ANTIGO"),
])
def test_renovar_pagamento_invalido_nao_grava(cliente, monkeypatch, pagamento, status, codigo):
    banco = _preparar_renovacao(monkeypatch)

    resposta = _renovar(cliente, pagamento)

    assert (resposta.status_code, resposta.get_json().get("codigo")) == (status, codigo)
    assert not (banco.vinculos or banco.pagamentos or banco.mensalidades)


def test_renovar_pagando_recusa_com_parcelas_abertas(cliente, monkeypatch):
    banco = _preparar_renovacao(monkeypatch, abertas=True)

    resposta = _renovar(cliente, {"meio": "pix"})

    assert (resposta.status_code, resposta.get_json()["codigo"]) == (409, "HA_PARCELAS_ABERTAS")
    assert not (banco.vinculos or banco.pagamentos)
    # sem o bloco de pagamento a renovação segue como antes
    sem = cliente.post(URL_RENOVAR, headers=_headers())
    assert sem.status_code == 201
    assert "pagamento" not in sem.get_json() and "contrato" not in sem.get_json()


def test_renovar_replay_e_chave_reusada(cliente, monkeypatch):
    banco = _preparar_renovacao(monkeypatch)
    chave = _chave()
    pagamento = {"meio": "pix", "quitar": "todas"}
    primeiro = _renovar(cliente, pagamento, **chave)
    banco.abertas = True  # o reenvio vem antes das conferências

    repetido = _renovar(cliente, pagamento, **chave)

    assert (primeiro.status_code, repetido.status_code) == (201, 200)
    assert repetido.headers["Idempotent-Replayed"] == "true"
    assert repetido.get_json() == primeiro.get_json()
    assert (len(banco.vinculos), len(banco.pagamentos)) == (1, 1)

    outro = _renovar(cliente, {"meio": "dinheiro", "quitar": "todas"}, **chave)
    assert (outro.status_code, outro.get_json()["codigo"]) == (409, "IDEMPOTENCY_KEY_REUSADA")


def test_renovar_chave_invalida_so_importa_com_pagamento(cliente, monkeypatch):
    _preparar_renovacao(monkeypatch)

    com = _renovar(cliente, {"meio": "pix"}, **{"Idempotency-Key": "abc"})
    sem = cliente.post(URL_RENOVAR, headers=_headers(**{"Idempotency-Key": "abc"}))

    assert (com.status_code, com.get_json()["codigo"]) == (400, "IDEMPOTENCY_KEY_INVALIDA")
    assert sem.status_code == 201
