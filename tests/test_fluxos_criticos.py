import unittest
from datetime import date, datetime
from unittest.mock import MagicMock, patch

from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token

from controllers import usuarios_controller
from models import turmas_aluno_model, usuario_model
from routes.turmas_aluno_routes import turmas_aluno_bp
from routes.usuarios_routes import usuarios_bp
from services.dashboard_service import DashboardService
from services import frequencias_service


class RotasUsuariosTest(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config["JWT_SECRET_KEY"] = "test-only-key-with-at-least-32-characters"
        JWTManager(self.app)
        self.app.register_blueprint(usuarios_bp)
        self.client = self.app.test_client()
        with self.app.app_context():
            self.token = create_access_token(identity="1")
        self.headers = {"Authorization": "Bearer " + self.token}

    def test_rotas_sensiveis_exigem_token(self):
        for method, url in (
            (self.client.post, "/usuarios"),
            (self.client.get, "/usuarios"),
            (self.client.get, "/usuarios/Teste"),
            (self.client.put, "/usuarios/1"),
            (self.client.delete, "/usuarios/1"),
        ):
            self.assertEqual(method(url).status_code, 401)

    @patch.object(usuarios_controller.UsuarioModel, "atualizar_usuario")
    def test_usuario_nao_altera_ou_exclui_outra_conta(self, atualizar):
        payload = {"nome": "Outro", "email": "outro@example.com", "senha": "segredo"}
        self.assertEqual(
            self.client.put("/usuarios/2", json=payload, headers=self.headers).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete("/usuarios/2", headers=self.headers).status_code,
            403,
        )
        atualizar.assert_not_called()

    @patch.object(usuarios_controller.UsuarioModel, "deletar_usuario", return_value=True)
    @patch.object(usuarios_controller.UsuarioModel, "atualizar_usuario", return_value=True)
    def test_usuario_pode_alterar_e_excluir_a_propria_conta(self, atualizar, deletar):
        payload = {"nome": "Teste", "email": "teste@example.com", "senha": "segredo"}
        self.assertEqual(
            self.client.put("/usuarios/1", json=payload, headers=self.headers).status_code,
            200,
        )
        self.assertEqual(
            self.client.delete("/usuarios/1", headers=self.headers).status_code,
            200,
        )
        atualizar.assert_called_once()
        deletar.assert_called_once_with(1)

    @patch.object(usuarios_controller.UsuarioModel, "atualizar_usuario", return_value=True)
    def test_usuario_pode_atualizar_perfil_sem_trocar_senha(self, atualizar):
        payload = {"nome": "Teste", "email": "teste@example.com"}
        resposta = self.client.put("/usuarios/1", json=payload, headers=self.headers)

        self.assertEqual(resposta.status_code, 200)
        atualizar.assert_called_once_with(1, "Teste", "teste@example.com", None)


class UsuarioModelTest(unittest.TestCase):
    def _conexao(self, retorno):
        cursor = MagicMock()
        cursor.fetchone.return_value = retorno
        contexto = MagicMock()
        contexto.__enter__.return_value = cursor
        conexao = MagicMock()
        conexao.cursor.return_value = contexto
        return conexao, cursor

    @patch("models.usuario_model.get_connection")
    def test_codigo_valido_retorna_usuario(self, conectar):
        conectar.return_value, cursor = self._conexao(
            {"id": 7, "nome": "Teste", "email": "teste@example.com", "recuperacao_id": 42}
        )
        resultado = usuario_model.UsuarioModel.validar_codigo_recuperacao(
            "teste@example.com", "123456"
        )
        self.assertEqual(resultado["id"], 7)
        self.assertEqual(resultado["recuperacao_id"], 42)
        self.assertIn("r.id AS recuperacao_id", cursor.execute.call_args.args[0])

    @patch("models.usuario_model.get_connection")
    def test_alterar_senha_invalida_codigo(self, conectar):
        conectar.return_value, cursor = self._conexao(None)
        self.assertFalse(usuario_model.UsuarioModel.alterar_senha(7, "hash", 42))
        cursor.execute.assert_called_once()
        self.assertIn("FROM recuperacao_senha", cursor.execute.call_args.args[0])
        conectar.return_value.rollback.assert_called_once()
        conectar.return_value.commit.assert_not_called()

    @patch("models.usuario_model.get_connection")
    def test_alterar_senha_consume_codigo_valido(self, conectar):
        conectar.return_value, cursor = self._conexao({"id": 42})
        cursor.rowcount = 1
        self.assertTrue(usuario_model.UsuarioModel.alterar_senha(7, "hash", 42))
        self.assertIn("UPDATE recuperacao_senha SET usado = true", cursor.execute.call_args.args[0])
        conectar.return_value.commit.assert_called_once()

    @patch("models.usuario_model.get_connection")
    def test_listagem_nao_seleciona_senha(self, conectar):
        conectar.return_value, cursor = self._conexao(None)
        cursor.fetchall.return_value = []
        usuario_model.UsuarioModel.buscar_todos_usuarios()
        self.assertNotIn("senha", cursor.execute.call_args.args[0].lower())

    @patch("models.usuario_model.get_connection")
    def test_atualizacao_sem_senha_preserva_hash_existente(self, conectar):
        conectar.return_value, cursor = self._conexao(None)
        cursor.rowcount = 1

        self.assertTrue(
            usuario_model.UsuarioModel.atualizar_usuario(
                7, "Teste", "teste@example.com"
            )
        )
        self.assertNotIn("senha =", cursor.execute.call_args.args[0].lower())
        self.assertEqual(
            cursor.execute.call_args.args[1],
            ("Teste", "teste@example.com", 7),
        )


class TurmaAlunoModelTest(unittest.TestCase):
    @patch("models.turmas_aluno_model.get_connection")
    def test_consulta_filtra_aluno_e_entrega_contrato_do_controller(self, conectar):
        cursor = MagicMock()
        cursor.fetchall.return_value = [{
            "id": 1,
            "turma_id": 2,
            "aluno_id": 3,
            "turma_nome": "Pilates",
            "horario_inicio": "09:00:00",
            "horario_fim": "10:00:00",
            "tipo_recorrencia": "semanal",
            "dias_semana": [2],
            "dia_mes": None,
            "data_inicio": date(2026, 9, 30),
            "data_fim": None,
            "ativo": True,
            "created_at": datetime(2026, 9, 30),
        }]
        contexto = MagicMock()
        contexto.__enter__.return_value = cursor
        conexao = MagicMock()
        conexao.cursor.return_value = contexto
        conectar.return_value = conexao

        resultado = turmas_aluno_model.TurmasAlunoModel.obter_turmas_por_aluno(3)
        self.assertEqual(resultado[0]["turma_nome"], "Pilates")
        self.assertIn("WHERE ta.aluno_id = %s", cursor.execute.call_args.args[0])
        self.assertEqual(cursor.execute.call_args.args[1], (3,))


class TurmaAlunoRotaTest(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config["JWT_SECRET_KEY"] = "test-only-key-with-at-least-32-characters"
        JWTManager(self.app)
        self.app.register_blueprint(turmas_aluno_bp)
        self.client = self.app.test_client()
        with self.app.app_context():
            token = create_access_token(identity="1")
        self.headers = {"Authorization": "Bearer " + token}

    @patch.object(turmas_aluno_model.TurmasAlunoModel, "obter_turmas_por_aluno")
    def test_endpoint_entrega_turmas_do_aluno(self, buscar):
        buscar.return_value = [{
            "id": 1,
            "turma_id": 2,
            "aluno_id": 3,
            "turma_nome": "Pilates",
            "horario_inicio": "09:00",
            "horario_fim": "10:00",
            "data_inicio": "2026-09-30",
            "dias_semana": [2],
            "tipo_recorrencia": "semanal",
        }]
        resposta = self.client.get("/alunos/3/turmas", headers=self.headers)
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.get_json()["dados"][0]["turma_nome"], "Pilates")
        buscar.assert_called_once_with(3)


class DashboardServiceTest(unittest.TestCase):
    @patch("services.dashboard_service.datetime")
    @patch.object(turmas_aluno_model.TurmasAlunoModel, "resolver_agenda_por_data")
    def test_aulas_do_dia_usam_data_exata(self, mock_agenda, data_hora):
        data_hora.now.return_value = datetime(2026, 9, 30, 12, 0)
        mock_agenda.return_value = []

        DashboardService.get_proximas_aulas()
        mock_agenda.assert_called_once_with(date(2026, 9, 30))

    @patch("services.dashboard_service.datetime")
    @patch("services.dashboard_service.get_connection")
    def test_semana_normaliza_segunda_e_restringe_periodo(self, conectar, data_hora):
        data_hora.now.return_value = datetime(2026, 9, 30, 12, 0)
        cursor = MagicMock()
        cursor.fetchall.return_value = [{"dia": 1, "total": 2}]
        contexto = MagicMock()
        contexto.__enter__.return_value = cursor
        conexao = MagicMock()
        conexao.cursor.return_value = contexto
        conectar.return_value = conexao

        resultado = DashboardService.get_semana_frequencias()
        self.assertIn("+ 6) % 7", cursor.execute.call_args.args[0])
        self.assertIn("data_presenca >= %s", cursor.execute.call_args.args[0])
        self.assertEqual(
            cursor.execute.call_args.args[1],
            (date(2026, 9, 28), date(2026, 10, 5)),
        )
        self.assertEqual(resultado[0]["day"], "Seg")
        self.assertEqual(resultado[0]["value"], 100.0)


class FrequenciaServiceTest(unittest.TestCase):
    @patch.object(frequencias_service, "inserir_frequencia")
    @patch.object(frequencias_service, "verificar_frequencia_existente", return_value=None)
    def test_criacao_retorna_contrato_completo(self, verificar, inserir):
        inserir.return_value = {
            "id": 8,
            "turma_id": 14,
            "aluno_id": 3,
            "presente": True,
            "data_presenca": date(2026, 10, 1),
        }

        resultado = frequencias_service.registrar_frequencias_service(
            14, 3, 1, "2026-10-01"
        )

        self.assertEqual(resultado["id"], 8)
        self.assertEqual(resultado["turma_id"], 14)
        self.assertEqual(resultado["aluno_id"], 3)
        self.assertTrue(resultado["presente"])
        self.assertEqual(resultado["data_presenca"], "2026-10-01")


if __name__ == "__main__":
    unittest.main()
