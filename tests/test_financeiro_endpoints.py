import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token

from routes.financeiro_routes import financeiros_bp
from models.financeiro_model import ErroFinanceiro
from services.financeiro_service import FinanceiroService


class FinanceiroEndpointsTest(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config["JWT_SECRET_KEY"] = "super-secret-key-for-test-purposes-only"
        JWTManager(self.app)
        self.app.register_blueprint(financeiros_bp)
        self.client = self.app.test_client()
        with self.app.app_context():
            self.token = create_access_token(identity="1")
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def test_rotas_novas_exigem_token(self):
        self.assertEqual(self.client.put("/financeiro/lancamentos/1", json={}).status_code, 401)
        self.assertEqual(self.client.delete("/financeiro/lancamentos/1").status_code, 401)
        self.assertEqual(self.client.delete("/financeiro/mensalidades/1").status_code, 401)

    @patch.object(FinanceiroService, "atualizar_lancamento_service")
    def test_atualizar_lancamento_sucesso(self, mock_atualizar):
        mock_atualizar.return_value = {
            "id": 1,
            "tipo": "saida",
            "descricao": "Aluguel Ajustado",
            "valor": "1200.00",
            "data_prevista": "2026-10-15"
        }
        payload = {
            "tipo": "saida",
            "descricao": "Aluguel Ajustado",
            "valor": "1200.00",
            "data_prevista": "2026-10-15"
        }
        res = self.client.put("/financeiro/lancamentos/1", json=payload, headers=self.headers)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["descricao"], "Aluguel Ajustado")
        mock_atualizar.assert_called_once_with(1, payload, 1)

    @patch.object(FinanceiroService, "excluir_lancamento_service")
    def test_excluir_lancamento_sucesso(self, mock_excluir):
        mock_excluir.return_value = {"mensagem": "Lançamento excluído com sucesso", "id": 1}
        res = self.client.delete("/financeiro/lancamentos/1", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["id"], 1)
        mock_excluir.assert_called_once_with(1, 1)

    @patch.object(FinanceiroService, "excluir_mensalidade_service")
    def test_excluir_mensalidade_sucesso(self, mock_excluir):
        mock_excluir.return_value = {"mensagem": "Mensalidade cancelada com sucesso", "id": 5}
        res = self.client.delete("/financeiro/mensalidades/5", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["id"], 5)
        mock_excluir.assert_called_once_with(5, 1)

    @patch.object(FinanceiroService, "excluir_mensalidade_service")
    def test_excluir_mensalidade_com_pagamento_retorna_409(self, mock_excluir):
        mock_excluir.side_effect = ErroFinanceiro(
            "Esta mensalidade possui pagamentos vinculados e não pode ser excluída",
            409
        )
        res = self.client.delete("/financeiro/mensalidades/5", headers=self.headers)
        self.assertEqual(res.status_code, 409)
        self.assertIn("pagamentos vinculados", res.get_json()["erro"])


if __name__ == "__main__":
    unittest.main()
