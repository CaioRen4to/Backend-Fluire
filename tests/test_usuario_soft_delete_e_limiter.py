import unittest
from unittest.mock import MagicMock, patch
from models.usuario_model import UsuarioModel
from extensions.limiter_config import limiter
from app import app


class UsuarioSoftDeleteTest(unittest.TestCase):

    def setUp(self):
        limiter.reset()

    def tearDown(self):
        limiter.reset()

    def _mock_db(self, row=None, rowcount=1):
        cursor = MagicMock()
        cursor.fetchone.return_value = row
        cursor.rowcount = rowcount
        ctx = MagicMock()
        ctx.__enter__.return_value = cursor
        conn = MagicMock()
        conn.cursor.return_value = ctx
        return conn, cursor

    @patch("models.usuario_model.get_connection")
    def test_deletar_usuario_executa_update_ativo_false(self, mock_conn):
        conn, cursor = self._mock_db(rowcount=1)
        mock_conn.return_value = conn

        resultado = UsuarioModel.deletar_usuario(42)
        self.assertTrue(resultado)
        conn.commit.assert_called_once()

        sql_executado = cursor.execute.call_args[0][0]
        params = cursor.execute.call_args[0][1]
        self.assertIn("UPDATE usuarios SET ativo = false WHERE id = %s", sql_executado)
        self.assertEqual(params, (42,))

    @patch("models.usuario_model.get_connection")
    def test_login_usuario_inativo_retorna_flag_inativo(self, mock_conn):
        conn, cursor = self._mock_db(row={"id": 10, "nome": "Prof", "email": "prof@fluire.com", "senha": "hash", "ativo": False})
        mock_conn.return_value = conn

        resultado = UsuarioModel.login_usuario("prof@fluire.com", "senha123")
        self.assertEqual(resultado, {"inativo": True})

    def test_controller_login_recusa_usuario_desativado(self):
        client = app.test_client()
        with patch("controllers.usuarios_controller.UsuarioModel.login_usuario", return_value={"inativo": True}):
            res = client.post("/login", json={"email": "prof@fluire.com", "senha": "123"})
            self.assertEqual(res.status_code, 403)
            dados = res.get_json()
            self.assertIn("desativado", dados["erro"].lower())

    def test_rate_limit_login_bloqueia_apos_exceder(self):
        client = app.test_client()
        with patch("controllers.usuarios_controller.UsuarioModel.login_usuario", return_value=None):
            # Limite: 5 por minuto
            for _ in range(5):
                res = client.post("/login", json={"email": "teste@fluire.com", "senha": "123"})
                self.assertEqual(res.status_code, 401)
            # A 6ª chamada deve ser barrada pelo Rate Limiter
            bloqueado = client.post("/login", json={"email": "teste@fluire.com", "senha": "123"})
            self.assertEqual(bloqueado.status_code, 429)
            self.assertIn("muitas requisições", bloqueado.get_json()["erro"].lower())


if __name__ == "__main__":
    unittest.main()
