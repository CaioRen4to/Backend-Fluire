import os
import unittest
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import patch

from flask import Flask
from routes.financeiro_routes import financeiros_bp
from services.financeiro_service import FinanceiroService


class CobrancasN8nTest(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True)
        self.app.register_blueprint(financeiros_bp)
        self.client = self.app.test_client()
        self.path = '/automacoes/mensalidades/cobrancas'
        self.secret = patch.dict(os.environ, {'N8N_API_KEY': 'chave-somente-teste'})
        self.secret.start()
        self.addCleanup(self.secret.stop)
        self.query = patch('services.financeiro_service.FinanceiroModel.listar_cobrancas_automacao', return_value=[])
        self.model = self.query.start()
        self.addCleanup(self.query.stop)
        self.headers = {'X-N8N-API-KEY': 'chave-somente-teste'}

    def test_sem_chave_ou_chave_errada_nao_consulta_banco(self):
        for headers in ({}, {'X-N8N-API-KEY': 'errada'}):
            with self.subTest(headers=headers):
                self.assertEqual(self.client.get(self.path, headers=headers).status_code, 401)
        self.model.assert_not_called()

    def test_servidor_sem_segredo_falha_fechado(self):
        with patch.dict(os.environ, {'N8N_API_KEY': ''}):
            self.assertEqual(self.client.get(self.path, headers=self.headers).status_code, 503)
        self.model.assert_not_called()

    def test_data_invalida_retorna_400(self):
        for value in ('01/10/2026', '2026-02-30', ''):
            with self.subTest(value=value):
                self.assertEqual(self.client.get(self.path, query_string={'data': value}, headers=self.headers).status_code, 400)
        self.model.assert_not_called()

    def test_data_consulta_define_d_menos_3_d0_d_mais_3(self):
        response = self.client.get(self.path, query_string={'data': '2026-10-01'}, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {'data_referencia': '2026-10-01', 'total': 0, 'cobrancas': []})
        self.model.assert_called_once_with(date(2026, 10, 4), date(2026, 10, 1), date(2026, 9, 28))

    def test_hoje_considera_fuso_sao_paulo(self):
        with patch('services.financeiro_service.datetime') as clock:
            clock.now.return_value = datetime(2026, 9, 30, 23, 30)
            result = FinanceiroService.listar_cobrancas_automacao_service()
            self.assertEqual(str(clock.now.call_args.args[0]), 'America/Sao_Paulo')
            self.assertEqual(result['data_referencia'], '2026-09-30')

    def test_pagamento_parcial_e_telefone_no_contrato(self):
        self.model.return_value = [{
            'mensalidade_id': 10, 'aluno_id': 1, 'aluno_nome': 'Aluno de teste',
            'telefone': '(11) 99999-0000', 'plano_id': 2, 'plano_nome': 'Plano teste',
            'competencia': date(2026, 10, 1), 'vencimento': date(2026, 10, 4),
            'valor': Decimal('200.00'), 'valor_pago': Decimal('50.00'),
            'saldo': Decimal('150.00'), 'tipo_aviso': 'pre_vencimento'
        }]
        response = self.client.get(self.path, query_string={'data': '2026-10-01'}, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(body['total'], 1)
        self.assertEqual(body['cobrancas'][0]['telefone'], '5511999990000')
        self.assertEqual(body['cobrancas'][0]['saldo'], '150.00')
        self.assertEqual(body['cobrancas'][0]['vencimento'], '2026-10-04')

    def test_erro_banco_nao_expoe_detalhes(self):
        self.model.side_effect = RuntimeError('detalhe-interno-de-teste')
        response = self.client.get(self.path, headers=self.headers)
        self.assertEqual(response.status_code, 500)
        self.assertNotIn('detalhe-interno-de-teste', response.get_data(as_text=True))


if __name__ == '__main__':
    unittest.main()
