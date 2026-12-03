"""Sprint 3 (27/11) - POST /alunos com bloco opcional `plano` na mesma transação.

Dados fictícios; o banco é simulado.
"""
import unittest
from datetime import date, datetime
from unittest.mock import MagicMock, patch

from flask_jwt_extended import create_access_token

from app import app
from extensions.limiter_config import limiter
from models.alunos_model import AlunosModel
from models.financeiro_model import FinanceiroModel, RecursoNaoEncontrado
from models.usuario_model import UsuarioModel

ADMIN, PROFESSOR = 1, 2
USUARIOS = {
    ADMIN: {"id": ADMIN, "ativo": True, "perfil": "admin"},
    PROFESSOR: {"id": PROFESSOR, "ativo": True, "perfil": "professor"},
}
ALUNO = {"nome": "Aluna Ficticia", "telefone": "83999999999", "email": "aluna@exemplo.com"}
PLANO = {"plano_id": 3, "inicio_em": "2026-12-01", "dia_vencimento": 10}
CONTRATO = {"aluno_plano_id": 7, "aluno_id": 50, "plano_id": 3, "mensalidades": []}


class TransacaoAlunoComPlanoTest(unittest.TestCase):
    """Aluno, vínculo e mensalidades na mesma conexão: tudo ou nada."""

    def _conexao_falsa(self):
        conexao = MagicMock()
        cursor = MagicMock()
        conexao.cursor.return_value.__enter__.return_value = cursor
        return conexao, cursor

    def test_sucesso_grava_aluno_e_plano_no_mesmo_cursor_e_confirma_uma_vez(self):
        conexao, cursor = self._conexao_falsa()
        with patch("models.alunos_model.get_connection", return_value=conexao), \
                patch.object(AlunosModel, "criar_aluno_no_cursor", return_value=50) as criar, \
                patch.object(FinanceiroModel, "contratar_aluno_no_cursor", return_value=CONTRATO) as contratar:
            aluno_id, contrato = AlunosModel.criar_aluno_com_plano(
                "Aluna Ficticia", "83999999999", "aluna@exemplo.com", "1", 3, date(2026, 12, 1), 10
            )

        self.assertEqual((aluno_id, contrato), (50, CONTRATO))
        criar.assert_called_once_with(cursor, "Aluna Ficticia", "83999999999", "aluna@exemplo.com", "1")
        contratar.assert_called_once_with(cursor, 50, 3, date(2026, 12, 1), 10)
        conexao.commit.assert_called_once()
        conexao.rollback.assert_not_called()
        conexao.close.assert_called_once()

    def test_falha_no_plano_desfaz_o_aluno(self):
        conexao, _ = self._conexao_falsa()
        with patch("models.alunos_model.get_connection", return_value=conexao), \
                patch.object(AlunosModel, "criar_aluno_no_cursor", return_value=50), \
                patch.object(FinanceiroModel, "contratar_aluno_no_cursor",
                             side_effect=RecursoNaoEncontrado("Plano ativo não encontrado")):
            with self.assertRaises(RecursoNaoEncontrado):
                AlunosModel.criar_aluno_com_plano("Aluna Ficticia", None, None, "1", 3, date(2026, 12, 1), 10)

        conexao.commit.assert_not_called()
        conexao.rollback.assert_called_once()
        conexao.close.assert_called_once()


class RotaAlunoComPlanoTest(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True)
        self.client = app.test_client()
        limiter.enabled = False
        self._busca = patch.object(UsuarioModel, "buscar_usuario_id", side_effect=lambda i: USUARIOS.get(int(i)))
        self._busca.start()
        self._hoje = patch("services.financeiro_service.agora_sao_paulo", return_value=datetime(2026, 12, 1, 9, 0))
        self._hoje.start()

    def tearDown(self):
        self._busca.stop()
        self._hoje.stop()
        limiter.enabled = True

    def _headers(self, usuario_id):
        with app.app_context():
            return {"Authorization": f"Bearer {create_access_token(identity=str(usuario_id))}"}

    def test_admin_cria_aluno_com_plano_em_uma_requisicao(self):
        with patch.object(AlunosModel, "criar_aluno_com_plano", return_value=(50, CONTRATO)) as criar:
            resposta = self.client.post("/alunos", json={**ALUNO, "plano": PLANO}, headers=self._headers(ADMIN))

        self.assertEqual(resposta.status_code, 201)
        self.assertEqual(resposta.get_json()["id"], 50)
        self.assertEqual(
            resposta.get_json()["plano"], {**CONTRATO, "inicio_em": "2026-12-01", "inicio_ajustado": False})
        criar.assert_called_once_with(
            "Aluna Ficticia", "83999999999", "aluna@exemplo.com", str(ADMIN), 3, date(2026, 12, 1), 10
        )

    def test_professor_nao_vincula_plano(self):
        with patch.object(AlunosModel, "criar_aluno_com_plano") as criar, \
                patch.object(AlunosModel, "criar_aluno") as criar_sem_plano:
            resposta = self.client.post("/alunos", json={**ALUNO, "plano": PLANO}, headers=self._headers(PROFESSOR))

        self.assertEqual(resposta.status_code, 403)
        criar.assert_not_called()
        criar_sem_plano.assert_not_called()

    def test_professor_continua_cadastrando_aluno_sem_plano(self):
        for corpo in (ALUNO, {**ALUNO, "plano": None}):
            with self.subTest(corpo=corpo), patch.object(AlunosModel, "criar_aluno", return_value=51) as criar:
                resposta = self.client.post("/alunos", json=corpo, headers=self._headers(PROFESSOR))
                self.assertEqual(resposta.status_code, 201)
                criar.assert_called_once()

    def test_plano_invalido_responde_400_sem_gravar_nada(self):
        invalidos = [
            "texto",
            {**PLANO, "plano_id": 0},
            {**PLANO, "dia_vencimento": 31},
            {**PLANO, "inicio_em": "2026-12-15"},
            {**PLANO, "inicio_em": "amanha"},
        ]
        for plano in invalidos:
            with self.subTest(plano=plano), patch.object(AlunosModel, "criar_aluno_com_plano") as criar:
                resposta = self.client.post("/alunos", json={**ALUNO, "plano": plano}, headers=self._headers(ADMIN))
                self.assertEqual(resposta.status_code, 400)
                self.assertEqual(resposta.get_json().get("campo"), "plano")
                criar.assert_not_called()

    def test_plano_inexistente_responde_404_e_aluno_nao_fica_criado(self):
        with patch.object(AlunosModel, "criar_aluno_com_plano",
                          side_effect=RecursoNaoEncontrado("Plano ativo não encontrado")):
            resposta = self.client.post("/alunos", json={**ALUNO, "plano": PLANO}, headers=self._headers(ADMIN))

        self.assertEqual(resposta.status_code, 404)
        self.assertEqual(resposta.get_json()["erro"], "Plano ativo não encontrado")

    def test_aluno_invalido_nao_chega_a_validar_plano(self):
        with patch.object(AlunosModel, "criar_aluno_com_plano") as criar:
            resposta = self.client.post(
                "/alunos", json={**ALUNO, "telefone": "8399", "plano": PLANO}, headers=self._headers(ADMIN))

        self.assertEqual(resposta.status_code, 400)
        criar.assert_not_called()


if __name__ == "__main__":
    unittest.main()
