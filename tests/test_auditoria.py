import unittest
from unittest.mock import MagicMock, patch
from models.auditoria_model import AuditoriaModel
from models.turmas_model import TurmasModel


class AuditoriaModelTest(unittest.TestCase):
    def test_registrar_no_cursor_sem_usuario(self):
        cursor = MagicMock()
        AuditoriaModel.registrar_no_cursor(
            cursor=cursor,
            entidade="aluno",
            acao="exclusao",
            entidade_id=10,
            titulo="Carlos Teste",
            subtitulo="carlos@fluire.com",
            usuario_id=None
        )
        cursor.execute.assert_called_once()
        sql, params = cursor.execute.call_args[0]
        self.assertIn("INSERT INTO public.auditoria", sql)
        self.assertEqual(params[0], "aluno")
        self.assertEqual(params[1], "exclusao")
        self.assertEqual(params[2], 10)
        self.assertEqual(params[3], "Carlos Teste")
        self.assertEqual(params[4], "carlos@fluire.com")
        self.assertIsNone(params[5])
        self.assertIsNone(params[6])

    def test_registrar_no_cursor_com_usuario(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = {"nome": "Admin Caio"}
        AuditoriaModel.registrar_no_cursor(
            cursor=cursor,
            entidade="turma",
            acao="exclusao",
            entidade_id=5,
            titulo="Pilates Avançado",
            subtitulo="09:00 - 10:00",
            usuario_id=1
        )
        self.assertEqual(cursor.execute.call_count, 2)
        self.assertIn("SELECT nome FROM public.usuarios", cursor.execute.call_args_list[0][0][0])
        sql, params = cursor.execute.call_args_list[1][0]
        self.assertIn("INSERT INTO public.auditoria", sql)
        self.assertEqual(params[6], "Admin Caio")

    @patch("models.turmas_model.get_connection")
    def test_deletar_turma_registra_auditoria(self, mock_conn):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [
            {
                "id": 5,
                "nome": "Pilates Solo",
                "horario_inicio": "10:00:00",
                "horario_fim": "11:00:00"
            },
            {"nome": "Admin"},
        ]
        cursor.rowcount = 1
        ctx = MagicMock()
        ctx.__enter__.return_value = cursor
        conn = MagicMock()
        conn.cursor.return_value = ctx
        mock_conn.return_value = conn

        linhas = TurmasModel.deletar_turma(5, usuario_logado_id=2)
        self.assertEqual(linhas, 1)

        chamadas_sql = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertTrue(any("SELECT id, nome, horario_inicio, horario_fim FROM public.turmas" in s for s in chamadas_sql))
        self.assertTrue(any("INSERT INTO public.auditoria" in s for s in chamadas_sql))
        self.assertTrue(any("DELETE FROM public.turmas WHERE id = %s" in s for s in chamadas_sql))
        conn.commit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
