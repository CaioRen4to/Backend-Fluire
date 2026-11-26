import unittest
from unittest.mock import patch

from flask_jwt_extended import create_access_token

from app import app


ROTAS_PROTEGIDAS = [
    ("/alunos/nome/Ana", "routes.alunos_routes.buscar_aluno_por_nome_controller"),
    ("/frequencias", "routes.frequencias_routes.listar_frequencias_controller"),
    ("/frequencias/turmas/1", "routes.frequencias_routes.buscar_frequencias_turma_controller"),
    ("/dashboard", "routes.dashboard_routes.get_dashboard_controller"),
]


class LeituraProtegidaJWTTest(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True)
        self.client = app.test_client()
        with app.app_context():
            self.token = create_access_token(identity="1")
        # Sprint 2: toda rota com JWT confere no banco se a conta está ativa (aqui simulado).
        self._conta = patch(
            "extensions.perfis.UsuarioModel.buscar_usuario_id",
            return_value={"id": 1, "ativo": True, "perfil": "admin"},
        )
        self._conta.start()

    def tearDown(self):
        self._conta.stop()

    def test_rotas_de_leitura_exigem_token(self):
        for url, _ in ROTAS_PROTEGIDAS:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 401)

    def test_rotas_de_leitura_aceitam_token_valido(self):
        for url, alvo in ROTAS_PROTEGIDAS:
            with self.subTest(url=url):
                with patch(alvo, return_value=({"ok": True}, 200)):
                    response = self.client.get(
                        url, headers={"Authorization": f"Bearer {self.token}"}
                    )
                self.assertEqual(response.status_code, 200)


if __name__ == "__main__":
    unittest.main()
