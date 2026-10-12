import unittest
from datetime import date
from unittest.mock import MagicMock, patch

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

    def _conexao(self, *, uma_aula=None, aulas=None):
        cursor = MagicMock()
        cursor.fetchone.return_value = uma_aula
        cursor.fetchall.return_value = aulas or []
        contexto = MagicMock()
        contexto.__enter__.return_value = cursor
        conexao = MagicMock()
        conexao.cursor.return_value = contexto
        return conexao, cursor

    @patch('models.aulas_model.get_connection')
    def test_listagem_entrega_data_aula_para_agenda(self, conectar):
        registro = {
            'id': 14,
            'nome': 'Teste',
            'usuario_id': 9,
            'horario_inicio': '08:00:00',
            'horario_fim': '09:00:00',
            'frequencia': 'Semanal',
            'data_aula': date(2026, 10, 1),
            'dia_semana': 'quinta-feira',
            'created_by': 16,
            'updated_by': None,
            'created_at': None,
            'updated_at': None,
        }
        conectar.return_value, cursor = self._conexao(aulas=[registro])

        resultado = AulasModel.buscar_todas_aulas()

        self.assertEqual(resultado[0]['data_aula'], '2026-10-01')
        self.assertIn('data_aula', cursor.execute.call_args.args[0])

    @patch('models.aulas_model.get_connection')
    def test_detalhe_entrega_data_aula_para_edicao(self, conectar):
        registro = {
            'id': 14,
            'nome': 'Teste',
            'usuario_id': 9,
            'horario_inicio': '08:00:00',
            'horario_fim': '09:00:00',
            'frequencia': 'Semanal',
            'data_aula': date(2026, 10, 1),
            'dia_semana': 'quinta-feira',
            'created_by': 16,
            'updated_by': None,
            'created_at': None,
            'updated_at': None,
        }
        conectar.return_value, cursor = self._conexao(uma_aula=registro)

        resultado = AulasModel.buscar_aula_por_id(14)

        self.assertEqual(resultado['data_aula'], '2026-10-01')
        self.assertIn('data_aula', cursor.execute.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
