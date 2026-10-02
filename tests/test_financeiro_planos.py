"""Verifica que mudanças financeiras preservam histórico e pagamentos."""

import sys
import types
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Permite executar estes testes isoladamente, fora do checkout completo.
# No repositório, importa a configuração real e substitui só a conexão usada.
try:
    import config.database  # noqa: F401
except ImportError:
    config = types.ModuleType("config")
    database = types.ModuleType("config.database")
    database.get_connection = lambda: None
    sys.modules.setdefault("config", config)
    sys.modules.setdefault("config.database", database)

from models.financeiro_model import ErroFinanceiro  # noqa: E402
from models import financeiro_planos_model as model  # noqa: E402
from services.financeiro_planos_service import FinanceiroPlanosService  # noqa: E402


class FakeCursor:
    def __init__(self, pagamento_vinculado=False):
        self.pagamento_vinculado = pagamento_vinculado
        self.sql = []
        self.rows = []
        self.next_id = 100

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, query, params=()):
        sql = " ".join(query.split()).lower()
        self.sql.append((sql, params))
        if sql.startswith("select id from public.alunos"):
            self.rows = [{"id": 3}]
        elif sql.startswith("select id, aluno_id, plano_id, inicio_em"):
            self.rows = [{"id": 9, "aluno_id": 3, "plano_id": 1,
                          "inicio_em": date(2026, 10, 1),
                          "fim_em": date(2026, 12, 31), "situacao": "ativo"}]
        elif sql.startswith("select id, duracao_meses, valor_ciclo"):
            self.rows = [{"id": 2, "duracao_meses": 2,
                          "valor_ciclo": Decimal("300.00")}]
        elif sql.startswith("select 1 from public.aluno_planos"):
            self.rows = []
        elif sql.startswith("select id from public.mensalidades"):
            self.rows = [{"id": 20}, {"id": 21}]
        elif sql.startswith("select 1 from public.pagamento_mensalidades"):
            self.rows = [{"id": 7}] if self.pagamento_vinculado else []
        elif "insert into public.aluno_planos" in sql:
            self.rows = [{"id": 10}]
        elif sql.startswith("update public.planos set ativo = false"):
            self.rows = [{"id": 2, "nome": "Pilates", "ativo": False}]
        elif "insert into public.mensalidades" in sql:
            self.next_id += 1
            self.rows = [{"id": self.next_id}]
        else:
            self.rows = []

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def fetchall(self):
        rows, self.rows = self.rows, []
        return rows


class FakeConnection:
    def __init__(self, pagamento_vinculado=False):
        self.cur = FakeCursor(pagamento_vinculado)
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def cursor(self):
        return self.cur

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


class TrocaPlanoTest(unittest.TestCase):
    def test_excluir_plano_desativa_catalogo_sem_apagar_vinculos(self):
        conn = FakeConnection()
        with patch.object(model, "get_connection", return_value=conn):
            result = model.FinanceiroPlanosModel.desativar_plano(2)
        self.assertFalse(result["ativo"])
        self.assertEqual(conn.commits, 1)
        self.assertEqual(len(conn.cur.sql), 1)
        self.assertIn("update public.planos set ativo = false", conn.cur.sql[0][0])

    def test_pagamento_vinculado_impede_a_troca_e_desfaz_a_transacao(self):
        conn = FakeConnection(pagamento_vinculado=True)
        with patch.object(model, "get_connection", return_value=conn):
            with self.assertRaises(ErroFinanceiro) as caught:
                model.FinanceiroPlanosModel.trocar_plano(
                    3, 9, 2, date(2026, 11, 1), 10
                )
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(conn.commits, 0)
        self.assertEqual(conn.rollbacks, 1)
        self.assertFalse(any("update public.mensalidades" in sql
                             for sql, _ in conn.cur.sql))
        self.assertTrue(conn.closed)

    def test_troca_cancela_apenas_competencias_futuras_sem_pagamento(self):
        conn = FakeConnection()
        with patch.object(model, "get_connection", return_value=conn):
            result = model.FinanceiroPlanosModel.trocar_plano(
                3, 9, 2, date(2026, 11, 1), 10
            )
        self.assertEqual(conn.commits, 1)
        self.assertEqual(conn.rollbacks, 0)
        self.assertEqual(result["mensalidades_canceladas"], [20, 21])
        self.assertEqual([m["competencia"] for m in result["mensalidades"]],
                         ["2026-11-01", "2026-12-01"])
        self.assertTrue(any(
            "update public.aluno_planos" in sql and params[0] == date(2026, 10, 31)
            for sql, params in conn.cur.sql
        ))
        self.assertTrue(conn.closed)

    def test_cancelamento_com_pagamento_tambem_e_bloqueado(self):
        conn = FakeConnection(pagamento_vinculado=True)
        with patch.object(model, "get_connection", return_value=conn):
            with self.assertRaises(ErroFinanceiro) as caught:
                model.FinanceiroPlanosModel.cancelar_vinculo(
                    3, 9, date(2026, 11, 1)
                )
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(conn.rollbacks, 1)
        self.assertEqual(conn.commits, 0)

    def test_cancelamento_preserva_meses_anteriores(self):
        conn = FakeConnection()
        with patch.object(model, "get_connection", return_value=conn):
            result = model.FinanceiroPlanosModel.cancelar_vinculo(
                3, 9, date(2026, 11, 1)
            )
        self.assertEqual(result["situacao"], "encerrado")
        self.assertEqual(result["mensalidades_canceladas"], [20, 21])
        self.assertEqual(conn.commits, 1)
        self.assertTrue(any(
            "update public.aluno_planos" in sql and params[0] == date(2026, 10, 31)
            for sql, params in conn.cur.sql
        ))
        self.assertFalse(any("delete from" in sql for sql, _ in conn.cur.sql))

    def test_data_de_inicio_exige_primeiro_dia_do_mes(self):
        with self.assertRaises(ErroFinanceiro):
            FinanceiroPlanosService._inicio_mes("2027-01-15", "inicio_em")


if __name__ == "__main__":
    unittest.main()
