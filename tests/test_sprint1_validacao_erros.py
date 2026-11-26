import logging
from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token

from controllers import alunos_controller as alunos
from controllers import auditoria_controller as auditoria
from controllers import dashboard_controler as dashboard
from controllers import frequencias_controller as frequencias
from controllers import usuarios_controller as usuarios
from models import turmas_aluno_model
from utils.validacao import ErroValidacao, validar_email, validar_nome, validar_telefone

SEGREDO = 'relation "tabela_interna" violates constraint xyz'


class ErroBanco(Exception):
    pass


def _falhar(*args, **kwargs):
    raise ErroBanco(SEGREDO)


@pytest.mark.parametrize("valor", [None, "", "   ", "() -"])
def test_telefone_sem_digitos_vira_none(valor):
    assert validar_telefone(valor) is None


@pytest.mark.parametrize("valor", ["83999999999", "(83) 99999-9999", " 83 9 9999.9999 "])
def test_telefone_com_11_digitos(valor):
    assert validar_telefone(valor) == "83999999999"


@pytest.mark.parametrize("valor", [
    "8", "83999999", "8399999999", "(83) 9999-9999", "839999999999",
    "5583999999999", "+55 (83) 99999-9999", "83899999999", "abc", "83999999999a", 83999999999,
])
def test_telefone_invalido(valor):
    with pytest.raises(ErroValidacao) as erro:
        validar_telefone(valor)
    assert erro.value.campo == "telefone"


def test_email_e_nome():
    assert validar_email(None) is None
    assert validar_email("  ") is None
    assert validar_email(" a.b+c@exemplo.com.br ") == "a.b+c@exemplo.com.br"
    assert validar_nome("  Ana ") == "Ana"
    for invalido in ["a", "a@b", "a@@b.com", "a b@c.com", "@c.com", "a@c..com", ".a@c.com", 5]:
        with pytest.raises(ErroValidacao) as erro:
            validar_email(invalido)
        assert erro.value.campo == "email"
    for invalido in [None, "", "  ", 5]:
        with pytest.raises(ErroValidacao) as erro:
            validar_nome(invalido)
        assert erro.value.campo == "nome"


@pytest.fixture
def app():
    aplicacao = Flask(__name__)
    aplicacao.config["JWT_SECRET_KEY"] = "chave-somente-de-teste-com-32-bytes-ou-mais"
    JWTManager(aplicacao)
    return aplicacao


def _chamar(app, funcao, *args, corpo=None):
    with app.app_context():
        token = create_access_token(identity="1")
    with app.test_request_context(
        method="POST", json=corpo if corpo is not None else {},
        headers={"Authorization": f"Bearer {token}"},
    ):
        from flask_jwt_extended import verify_jwt_in_request
        verify_jwt_in_request()
        resposta, status = funcao(*args)
        return resposta.get_json(), status


@pytest.mark.parametrize("rota, args", [
    (alunos.criar_aluno_controller, ()),
    (alunos.atualizar_aluno_controller, (1,)),
])
def test_aluno_grava_dados_normalizados(app, monkeypatch, rota, args):
    modelo = MagicMock()
    modelo.criar_aluno.return_value = 7
    monkeypatch.setattr(alunos, "AlunosModel", modelo)

    _, status = _chamar(app, rota, *args, corpo={"nome": " Ana ", "telefone": "(83) 99999-9999", "email": ""})

    assert status in (200, 201)
    gravacao = modelo.criar_aluno if not args else modelo.atualizar_aluno
    esperado = ("Ana", "83999999999", None, "1")
    assert gravacao.call_args.args == args + esperado


@pytest.mark.parametrize("rota, args", [
    (alunos.criar_aluno_controller, ()),
    (alunos.atualizar_aluno_controller, (1,)),
])
@pytest.mark.parametrize("campo, dados", [
    ("nome", {"nome": " "}),
    ("telefone", {"nome": "Ana", "telefone": "8399999999"}),
    ("email", {"nome": "Ana", "email": "errado"}),
])
def test_aluno_invalido_retorna_400_com_campo(app, monkeypatch, rota, args, campo, dados):
    modelo = MagicMock()
    monkeypatch.setattr(alunos, "AlunosModel", modelo)

    corpo, status = _chamar(app, rota, *args, corpo=dados)

    assert (status, corpo["campo"]) == (400, campo)
    assert not modelo.method_calls


@pytest.mark.parametrize("rota, args", [
    (usuarios.criar_usuario_controller, ()),
    (usuarios.atualizar_usuario_controller, (1,)),
])
def test_usuario_com_email_invalido(app, monkeypatch, rota, args):
    modelo = MagicMock()
    monkeypatch.setattr(usuarios, "UsuarioModel", modelo)

    corpo, status = _chamar(app, rota, *args, corpo={"nome": "Ana", "email": "errado", "senha": "senha-ficticia"})

    assert (status, corpo["campo"]) == (400, "email")
    assert not modelo.method_calls


def test_usuario_email_duplicado_continua_409(app, monkeypatch):
    modelo = MagicMock()
    modelo.atualizar_usuario.side_effect = ErroBanco("duplicate key usuarios_email")
    monkeypatch.setattr(usuarios, "UsuarioModel", modelo)

    corpo, status = _chamar(app, usuarios.atualizar_usuario_controller, 1,
                            corpo={"nome": "Ana", "email": "a@exemplo.com"})

    assert (status, corpo) == (409, {"erro": "Email já cadastrado"})


ALUNO = {"nome": "Ana"}
USUARIO = {"nome": "Ana", "email": "a@exemplo.com", "senha": "senha-ficticia"}
FREQUENCIA = {"turma_id": 1, "aluno_id": 1, "presente": True}

CASOS_500 = [
    (alunos, alunos.criar_aluno_controller, (), ALUNO, ["AlunosModel.criar_aluno"]),
    (alunos, alunos.atualizar_aluno_controller, (1,), ALUNO, ["AlunosModel.atualizar_aluno"]),
    (alunos, alunos.deletar_aluno_controller, (1,), {}, ["AlunosModel.deletar_aluno"]),
    (auditoria, auditoria.buscar_auditoria_controller, (), {}, ["AuditoriaModel.listar"]),
    (dashboard, dashboard.get_dashboard_controller, (), {}, ["DashboardService.get_dashboard"]),
    (frequencias, frequencias.listar_frequencias_controller, (), {}, ["todas_listar_frequencias_service"]),
    (frequencias, frequencias.buscar_frequencias_turma_controller, (1,), {}, ["buscar_frequencias_turma_service"]),
    (frequencias, frequencias.registrar_frequencias_controller, (), FREQUENCIA, ["registrar_frequencias_service"]),
    (frequencias, frequencias.atualizar_frequencias_controller, (1,), FREQUENCIA, ["atualizar_frequencias_service"]),
    (frequencias, frequencias.deletar_frequencias_controller, (1,), {}, ["deletar_frequencias_service"]),
    (usuarios, usuarios.criar_usuario_controller, (), USUARIO, ["UsuarioModel.criar_usuario"]),
    (usuarios, usuarios.buscar_usuario_nome_controller, ("Ana",), {}, ["UsuarioModel.buscar_usuario_nome"]),
    (usuarios, usuarios.atualizar_usuario_controller, (1,), USUARIO, ["UsuarioModel.atualizar_usuario"]),
    (usuarios, usuarios.deletar_usuario_controller, (1,), {}, ["UsuarioModel.deletar_usuario"]),
    (usuarios, usuarios.login_usuario_controller, (), USUARIO, ["UsuarioModel.login_usuario"]),
]


@pytest.mark.parametrize("modulo, rota, args, dados, alvos", CASOS_500,
                         ids=[caso[1].__name__ for caso in CASOS_500])
def test_500_sem_detalhe_interno_e_com_log(app, monkeypatch, caplog, modulo, rota, args, dados, alvos):
    for classe in ("AlunosModel", "UsuarioModel"):
        if hasattr(modulo, classe):
            falso = MagicMock()
            falso.buscar_usuario_email.return_value = None
            monkeypatch.setattr(modulo, classe, falso)
    if hasattr(modulo, "perfil_usuario_logado"):
        # Sprint 2: rotas que checam perfil precisam de um perfil válido para chegar à falha simulada.
        monkeypatch.setattr(modulo, "perfil_usuario_logado", lambda: "admin")
    for alvo in alvos:
        monkeypatch.setattr(f"{modulo.__name__}.{alvo}", _falhar)

    corpo, status = _chamar(app, rota, *args, corpo=dados)

    assert status == 500
    assert corpo["erro"].startswith("Não foi possível")
    assert SEGREDO not in str(corpo)
    assert any(r.exc_info and r.exc_info[0] is ErroBanco for r in caplog.records)


def test_regra_de_negocio_de_frequencia_permanece(app, monkeypatch):
    def duplicada(*args, **kwargs):
        raise Exception("Frequência já registrada para este aluno nesta turma e data.")

    monkeypatch.setattr(frequencias, "registrar_frequencias_service", duplicada)
    corpo, status = _chamar(app, frequencias.registrar_frequencias_controller, corpo=FREQUENCIA)

    assert status == 400
    assert corpo["erro"].startswith("Frequência já registrada")


def test_data_invalida_gera_warning(monkeypatch, caplog):
    modelo = turmas_aluno_model
    agora = datetime(2026, 12, 7, 10, 0, tzinfo=modelo.normalizar_datetime_sao_paulo("2026-12-07T10:00").tzinfo)
    amanha = (agora + timedelta(days=1)).date()
    registro = {
        "turma_aluno_id": 42, "aluno_id": 1, "turma_id": 2, "tipo_recorrencia": "pontual",
        "turma_tipo_recorrencia": "pontual", "data_inicio": amanha, "turma_data_inicio": amanha,
        "data_fim": None, "turma_data_fim": None, "horario_inicio": "10:00", "horario_fim": "11:00",
        "vinculo_created_at": "data-quebrada", "aluno_nome": "Ana", "turma_nome": "Pilates",
        "telefone": "83999999999",
    }
    conexao = MagicMock()
    cursor = conexao.cursor.return_value.__enter__.return_value
    cursor.fetchall.side_effect = [[registro]] + [[]] * 10
    conexao.__enter__.return_value = conexao
    monkeypatch.setattr(modelo, "get_connection", lambda: conexao)
    monkeypatch.setattr(modelo, "turma_ocorre_na_data", lambda *a: True)
    monkeypatch.setattr(modelo, "aluno_programado_na_data", lambda *a: True)
    monkeypatch.setenv("REAGENDAMENTO_SECRET_KEY", "chave-somente-de-teste")

    with caplog.at_level(logging.WARNING, logger=modelo.__name__):
        modelo.TurmasAlunoModel.listar_elegiveis_reagendamento_n8n(agora_sp=agora, retomar_vespera=True)

    avisos = [r.getMessage() for r in caplog.records if r.name == modelo.__name__]
    assert any("vinculo_created_at" in a and "42" in a for a in avisos)
    assert not any("data-quebrada" in a for a in avisos)
