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
    def test_soft_delete_atualiza_ativo_e_vinculos(self, mock_conn):
        conn, cursor = self._mock_db({"id": 9, "ativo": True})
        mock_conn.return_value = conn

        resultado = AlunosModel.deletar_aluno(9, usuario_logado_id=16)
        self.assertTrue(resultado)
        conn.commit.assert_called_once()

        chamadas_sql = [call.args[0] for call in cursor.execute.call_args_list]
        
        # 1. Deve verificar o aluno com FOR UPDATE
        self.assertTrue(any("SELECT id FROM alunos WHERE id = %s FOR UPDATE" in sql for sql in chamadas_sql))
        # 2. Deve cancelar mensalidades ativas sem pagamento
        self.assertTrue(any("UPDATE public.mensalidades" in sql and "situacao = 'cancelada'" in sql for sql in chamadas_sql))
        # 3. Deve encerrar/cancelar aluno_planos
        self.assertTrue(any("UPDATE public.aluno_planos" in sql for sql in chamadas_sql))
        # 4. Deve remover de turmas futuras em aula_alunos
        self.assertTrue(any("DELETE FROM public.aula_alunos" in sql for sql in chamadas_sql))
        # 5. Deve marcar ativo = false em alunos
        self.assertTrue(any("UPDATE public.alunos SET ativo = false" in sql for sql in chamadas_sql))


if __name__ == "__main__":
    unittest.main()
