import unittest
from datetime import date
from unittest.mock import MagicMock, patch
from models.alunos_model import AlunosModel


class AlunoSoftDeleteTest(unittest.TestCase):
    def _mock_db(self, aluno_row):
        cursor = MagicMock()
        cursor.fetchone.return_value = aluno_row
        cursor.rowcount = 1
        ctx = MagicMock()
        ctx.__enter__.return_value = cursor
        conn = MagicMock()
        conn.cursor.return_value = ctx
        return conn, cursor

    @patch("models.alunos_model.get_connection")
    def test_deletar_aluno_inexistente_retorna_false(self, mock_conn):
        conn, cursor = self._mock_db(None)
        mock_conn.return_value = conn

        resultado = AlunosModel.deletar_aluno(999, usuario_logado_id=1)
        self.assertFalse(resultado)
        conn.commit.assert_not_called()

    @patch("models.alunos_model.get_connection")
    def test_delete_completo_remove_aluno_e_vinculos(self, mock_conn):
        conn, cursor = self._mock_db({"id": 9, "nome": "Aluno Teste", "email": "teste@fluire.com", "ativo": True})
        mock_conn.return_value = conn

        resultado = AlunosModel.deletar_aluno(9, usuario_logado_id=16)
        self.assertTrue(resultado)
        conn.commit.assert_called_once()

        chamadas_sql = [call.args[0] for call in cursor.execute.call_args_list]

        # 1. Deve verificar o aluno com FOR UPDATE
        self.assertTrue(any("WHERE id = %s FOR UPDATE" in sql for sql in chamadas_sql))
        # 2. Deve registrar evento na auditoria
        self.assertTrue(any("INSERT INTO public.auditoria" in sql for sql in chamadas_sql))
        # 3. Deve remover envios de cobrança
        self.assertTrue(any("DELETE FROM automacoes.cobranca_envios" in sql for sql in chamadas_sql))
        # 4. Deve remover pagamentos e mensalidades
        self.assertTrue(any("DELETE FROM public.pagamentos" in sql for sql in chamadas_sql))
        # 5. Deve remover planos e mensalidades
        self.assertTrue(any("DELETE FROM public.mensalidades" in sql for sql in chamadas_sql))
        self.assertTrue(any("DELETE FROM public.aluno_planos" in sql for sql in chamadas_sql))
        # 6. Deve remover turmas_aluno e frequencias
        self.assertTrue(any("DELETE FROM public.turmas_aluno" in sql for sql in chamadas_sql))
        self.assertTrue(any("DELETE FROM public.frequencias" in sql for sql in chamadas_sql))
        # 7. Deve remover definitivamente de alunos
        self.assertTrue(any("DELETE FROM public.alunos WHERE id = %s" in sql for sql in chamadas_sql))


if __name__ == "__main__":
    unittest.main()
