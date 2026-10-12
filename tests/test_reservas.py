import os
import unittest
from unittest.mock import patch
from uuid import uuid4
from flask import Flask
from routes.financeiro_routes import financeiros_bp

class ReservaTest(unittest.TestCase):
    def setUp(self):
        app=Flask(__name__); app.config['TESTING']=True
        app.register_blueprint(financeiros_bp); self.client=app.test_client()
        p=patch.dict(os.environ, {'N8N_API_KEY':'teste'}); p.start(); self.addCleanup(p.stop)
        self.headers={'X-N8N-API-KEY':'teste'}
        self.path='/automacoes/mensalidades/cobrancas/reservas'
        self.body={'execution_id':'123','mensalidade_id':42}
        self.result={'data_referencia':'2026-10-01','cobrancas':[{'mensalidade_id':42,'saldo':'150.00','telefone':'5587981481208'}]}

    def test_auth(self):
        with patch('controllers.cobranca_envio_controller.FinanceiroService.listar_cobrancas_automacao_service') as query:
            self.assertEqual(self.client.post(self.path,json=self.body).status_code,401)
            query.assert_not_called()

    def test_invalid_input(self):
        for body in ({}, {'execution_id':'123','mensalidade_id':True}, {'execution_id':'','mensalidade_id':42}, []):
            self.assertEqual(self.client.post(self.path,json=body,headers=self.headers).status_code,400)

    def test_no_longer_eligible(self):
        with patch('controllers.cobranca_envio_controller.FinanceiroService.listar_cobrancas_automacao_service', return_value={'data_referencia':'2026-10-01','cobrancas':[]}), patch('controllers.cobranca_envio_controller.CobrancaEnvioModel.reservar') as claim:
            r=self.client.post(self.path,json=self.body,headers=self.headers)
            self.assertFalse(r.json['reservado']); claim.assert_not_called()

    def test_atomic_winner_and_duplicate(self):
        with patch('controllers.cobranca_envio_controller.FinanceiroService.listar_cobrancas_automacao_service',return_value=self.result), patch('controllers.cobranca_envio_controller.CobrancaEnvioModel.reservar',side_effect=[str(uuid4()),None]):
            r=self.client.post(self.path,json=self.body,headers=self.headers)
            self.assertTrue(r.json['reservado']); self.assertEqual(r.json['cobranca'],self.result['cobrancas'][0])
            self.assertFalse(self.client.post(self.path,json=self.body,headers=self.headers).json['reservado'])

    def test_db_failure_closed(self):
        with patch('controllers.cobranca_envio_controller.FinanceiroService.listar_cobrancas_automacao_service',return_value=self.result), patch('controllers.cobranca_envio_controller.CobrancaEnvioModel.reservar',side_effect=RuntimeError('secret')):
            r=self.client.post(self.path,json=self.body,headers=self.headers)
            self.assertEqual(r.status_code,503); self.assertNotIn('secret',r.get_data(as_text=True))

    def test_accept_owner_and_id_validation(self):
        path='/automacoes/mensalidades/cobrancas/envios/'+str(uuid4())+'/aceite'
        for success, status in ((False,409),(True,200)):
            with patch('controllers.cobranca_envio_controller.CobrancaEnvioModel.registrar_aceite',return_value=success) as update:
                self.assertEqual(self.client.patch(path,json={'execution_id':'123','message_id':'MSG'},headers=self.headers).status_code,status)
                self.assertEqual(update.call_args.args[1:],('123','MSG'))
        self.assertEqual(self.client.patch(path,json={'execution_id':'123','message_id':''},headers=self.headers).status_code,400)
