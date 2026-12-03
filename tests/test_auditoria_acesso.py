"""GET /auditoria: só admin e dev; `limite` sempre entre 1 e 200. Dados fictícios."""
from unittest.mock import MagicMock

import pytest
from flask_jwt_extended import create_access_token

from app import app
from extensions.limiter_config import limiter
from models.auditoria_model import AuditoriaModel
from models.usuario_model import UsuarioModel

PERFIS = {1: "admin", 2: "professor", 3: "dev", 4: None, 5: "outro"}


@pytest.fixture
def listar(monkeypatch):
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(UsuarioModel, "buscar_usuario_id",
                        lambda uid: {"id": int(uid), "ativo": True, "perfil": PERFIS[int(uid)]})
    consulta = MagicMock(return_value=[])
    monkeypatch.setattr(AuditoriaModel, "listar", consulta)
    return consulta


def _get(usuario_id=None, consulta=""):
    headers = {}
    if usuario_id:
        with app.app_context():
            headers["Authorization"] = f"Bearer {create_access_token(identity=str(usuario_id))}"
    return app.test_client().get(f"/auditoria{consulta}", headers=headers)


@pytest.mark.parametrize("usuario_id", [1, 3])
def test_admin_e_dev_acessam(listar, usuario_id):
    assert _get(usuario_id).status_code == 200
    listar.assert_called_once_with(limite=50)


@pytest.mark.parametrize("usuario_id", [2, 4, 5])
def test_professor_ou_perfil_desconhecido_recebe_403_sem_consultar(listar, usuario_id):
    assert _get(usuario_id).status_code == 403
    listar.assert_not_called()


def test_sem_token_recebe_401(listar):
    assert _get().status_code == 401
    listar.assert_not_called()


@pytest.mark.parametrize("valor,esperado", [
    ("", 50), ("abc", 50), ("1.5", 50), ("9" * 5000, 50),
    ("0", 1), ("-10", 1), ("1", 1), ("120", 120), ("200", 200),
    ("201", 200), ("999999999999999999999", 200),
])
def test_limite_fica_entre_1_e_200(listar, valor, esperado):
    assert _get(1, f"?limite={valor}").status_code == 200
    listar.assert_called_once_with(limite=esperado)
