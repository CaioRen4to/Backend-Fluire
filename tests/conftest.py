import psycopg2
import pytest


@pytest.fixture(autouse=True)
def _bloquear_banco_real(monkeypatch):
    """O .env local aponta para um banco de verdade: nenhum teste pode abrir conexão.

    Teste que precisar do banco deve simular o model (UsuarioModel, AlunosModel...)
    ou a função que faz a consulta.
    """
    def _recusar(*args, **kwargs):
        raise RuntimeError("Teste tentou conectar ao banco real; simule a consulta.")

    monkeypatch.setattr(psycopg2, "connect", _recusar)
