import unittest
from pathlib import Path
from datetime import date
from unittest.mock import MagicMock, patch
from uuid import uuid4

from flask import Flask
from models.cobranca_envio_model import CobrancaEnvioModel
from routes.financeiro_routes import financeiros_bp


class CobrancaDiariaTest(unittest.TestCase):
    def setUp(self):
        self.conn = MagicMock()
        self.cur = self.conn.cursor.return_value.__enter__.return_value
        self.db = patch('models.cobranca_envio_model.get_connection', return_value=self.conn)
        self.db.start()
        self.addCleanup(self.db.stop)

    def test_reserva_concorrente_conflito_na_mesma_data(self):
        hoje = date.today()  # data passada ao model substituída pelo relógio de São Paulo
        with patch.object(CobrancaEnvioModel, '_elegivel', return_value=True):
            self.cur.fetchone.side_effect = [{'id': uuid4()}, None]
            with patch('models.cobranca_envio_model.datetime') as clock:
                clock.now.return_value.date.return_value = hoje
                self.assertIsNotNone(CobrancaEnvioModel.reservar(42, hoje.isoformat(), 'exec'))
                self.assertIsNone(CobrancaEnvioModel.reservar(42, hoje.isoformat(), 'outro'))
        sql = self.cur.execute.call_args_list[0].args[0]
        self.assertIn('ON CONFLICT (mensalidade_id, data_referencia)', sql)

    def test_saldo_pago_ou_cancelado_impede_revalidacao(self):
        reserva = uuid4()
        hoje = date(2026, 10, 23)
        self.cur.fetchone.return_value = {'mensalidade_id': 42, 'data_referencia': hoje, 'status': 'reservado'}
        with patch('models.cobranca_envio_model.datetime') as clock, patch.object(CobrancaEnvioModel, '_elegivel', return_value=False):
            clock.now.return_value.date.return_value = hoje
            self.assertFalse(CobrancaEnvioModel.revalidar(reserva, 'exec'))
        self.assertTrue(any('inelegivel' in call.args[0] for call in self.cur.execute.call_args_list))
        self.conn.commit.assert_called_once()

    def test_revalidacao_consumida_uma_vez(self):
        reserva = uuid4()
        hoje = date(2026, 10, 23)
        self.cur.fetchone.side_effect = [
            {'mensalidade_id': 42, 'data_referencia': hoje, 'status': 'reservado'},
            {'id': reserva},
            {'mensalidade_id': 42, 'data_referencia': hoje, 'status': 'autorizado'},
        ]
        with patch('models.cobranca_envio_model.datetime') as clock, patch.object(CobrancaEnvioModel, '_elegivel', return_value=True) as elegivel:
            clock.now.return_value.date.return_value = hoje
            self.assertTrue(CobrancaEnvioModel.revalidar(reserva, 'exec'))
            self.assertFalse(CobrancaEnvioModel.revalidar(reserva, 'exec'))
        elegivel.assert_called_once()
        self.assertEqual(sum('SET status = \'autorizado\'' in c.args[0] for c in self.cur.execute.call_args_list), 1)
        self.assertEqual(self.conn.commit.call_count, 1)

    def test_aceite_exige_autorizacao_e_idempotencia_mesma_mensagem(self):
        self.cur.fetchone.return_value = None
        self.assertFalse(CobrancaEnvioModel.registrar_aceite(uuid4(), 'exec', 'msg'))
        query = self.cur.execute.call_args.args[0]
        self.assertIn("status = 'autorizado'", query)
        self.assertNotIn("status = 'reservado'", query)
        self.assertIn("status = 'aceito_pela_api' AND evolution_message_id = %s", query)
        self.cur.fetchone.return_value = {'id': uuid4()}
        self.assertTrue(CobrancaEnvioModel.registrar_aceite(uuid4(), 'exec', 'msg'))

    def test_falha_pode_encerrar_autorizacao_consumida(self):
        self.cur.fetchone.return_value = {'id': uuid4()}
        self.assertTrue(CobrancaEnvioModel.registrar_falha(uuid4(), 'exec', 'timeout'))
        self.assertIn("status IN ('reservado', 'autorizado')", self.cur.execute.call_args.args[0])

    def test_migration_exige_esquema_base_e_preserva_unicidade_na_transacao(self):
        sql = (Path(__file__).resolve().parents[1] / 'migrations/20261023_cobranca_diaria.sql').read_text(encoding='utf-8')
        self.assertIn('BEGIN;', sql)
        self.assertIn("pg_get_constraintdef(oid) = 'UNIQUE (mensalidade_id)'", sql)
        self.assertIn("RAISE EXCEPTION", sql)
        self.assertLess(sql.index('ADD CONSTRAINT cobranca_envios_mensalidade_data_key'),
                        sql.index('DROP CONSTRAINT cobranca_envios_mensalidade_id_key'))
        self.assertIn("'autorizado'", sql)
        self.assertIn('COMMIT;', sql)

    def test_falha_transacional_nao_autoriza(self):
        self.cur.execute.side_effect = RuntimeError('db offline')
        with self.assertRaises(RuntimeError):
            CobrancaEnvioModel.revalidar(uuid4(), 'exec')
        self.conn.rollback.assert_called_once()
        self.conn.close.assert_called_once()

    def test_rechecagem_endpoint_falha_fechada(self):
        app = Flask(__name__)
        app.register_blueprint(financeiros_bp)
        with patch.dict('os.environ', {'N8N_API_KEY': 'teste'}):
            client = app.test_client()
            path = f'/automacoes/mensalidades/cobrancas/envios/{uuid4()}/revalidacao'
            self.assertEqual(client.post(path, json={'execution_id': 'exec'}).status_code, 401)
            with patch.object(CobrancaEnvioModel, 'revalidar', return_value=False):
                res = client.post(path, json={'execution_id': 'exec'}, headers={'X-N8N-API-KEY': 'teste'})
                self.assertEqual(res.json, {'autorizado': False})
            with patch.object(CobrancaEnvioModel, 'revalidar', side_effect=RuntimeError('secret')):
                res = client.post(path, json={'execution_id': 'exec'}, headers={'X-N8N-API-KEY': 'teste'})
                self.assertEqual(res.status_code, 503)
                self.assertNotIn('secret', res.get_data(as_text=True))


if __name__ == '__main__':
    unittest.main()
