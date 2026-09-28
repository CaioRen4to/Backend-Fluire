import unittest
from unittest.mock import patch

from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token
from routes.aulas_routes import aulas_bp
from models.aulas_model import AulasModel


class DataAulaTest(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config['JWT_SECRET_KEY'] = 'test-only-key-with-at-least-32-characters'
        JWTManager(self.app)
        self.app.register_blueprint(aulas_bp)
        self.client = self.app.test_client()
        with self.app.app_context():
            self.headers = {'Authorization': 'Bearer ' + create_access_token(identity='1')}
        self.payload = dict(nome='Teste', usuario_id=1, horario_inicio='09:00',
                            horario_fim='10:00', frequencia='Semanal',
                            data_aula='2026-09-17', dia_semana='segunda-feira')

    @patch.object(AulasModel, 'criar_aula', return_value=11)
    def test_criar_preserva_data_e_deriva_quinta(self, criar):
        result = self.client.post('/aulas', json=self.payload, headers=self.headers)
        self.assertEqual(result.status_code, 201)
        self.assertEqual(criar.call_args.args[5:7], ('2026-09-17', 'quinta-feira'))

    @patch.object(AulasModel, 'buscar_aula_por_id', return_value={'id': 11})
    @patch.object(AulasModel, 'atualizar_aula')
    def test_editar_preserva_data(self, atualizar, buscar):
        payload = {**self.payload, 'data_aula': '2026-09-20'}
        result = self.client.put('/aulas/11', json=payload, headers=self.headers)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(atualizar.call_args.args[6:8], ('2026-09-20', 'domingo'))

    @patch.object(AulasModel, 'criar_aula')
    @patch.object(AulasModel, 'atualizar_aula')
    def test_rejeita_data_ausente_ou_invalida_sem_gravar(self, atualizar, criar):
        for valor in (None, '', '2026-02-30', '20260917', '2026-09-17T00:00:00'):
            for method, url in ((self.client.post, '/aulas'), (self.client.put, '/aulas/11')):
                response = method(url, json={**self.payload, 'data_aula': valor}, headers=self.headers)
                self.assertEqual(response.status_code, 400)
        criar.assert_not_called()
        atualizar.assert_not_called()

    @patch.object(AulasModel, 'criar_aula', return_value=11)
    def test_aceita_alias_data(self, criar):
        payload = dict(self.payload)
        payload['data'] = payload.pop('data_aula')
        self.assertEqual(self.client.post('/aulas', json=payload, headers=self.headers).status_code, 201)
        self.assertEqual(criar.call_args.args[5], '2026-09-17')


if __name__ == '__main__':
    unittest.main()
