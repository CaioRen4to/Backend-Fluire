import base64
import io
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
from uuid import uuid4

import requests
from flask_jwt_extended import create_access_token
from PIL import Image

from app import app
from models.consultor_model import ConsultorModel
from models.alunos_model import AlunosModel
from services.consultor_errors import ConsultorError
from services.consultor_provider import _parse_model_response, configuracao, gerar_resposta
from services.consultor_service import validar_alunos, validar_entrada, validar_imagem

ALUNO = {'nome': 'Ana Exemplo', 'email': 'ana@example.test', 'telefone': '11987654321'}


class ConsultorTests(unittest.TestCase):
    def setUp(self):
        self.config = patch.dict(app.config, {
            'TESTING': True, 'JWT_SECRET_KEY': 'consultor-test-secret-012345678901234567890123',
            'CONSULTOR_ENABLED': True, 'CONSULTOR_ALLOWED_USER_IDS': '1',
            'CONSULTOR_API_KEY': 'test-key', 'CONSULTOR_BASE_URL': 'https://provider.example/v1',
        })
        self.config.start()
        self.context = app.app_context()
        self.context.push()
        self.client = app.test_client()
        self.headers = {'Authorization': f'Bearer {create_access_token(identity="1")}'}
        # Keep independent of limiter state from other route tests.
        self.limits = patch('flask_limiter.Limiter._check_request_limit', return_value=None)
        self.limits.start()

    def tearDown(self):
        self.limits.stop()
        self.context.pop()
        self.config.stop()

    def _post(self, path, body, headers=None):
        return self.client.post('/consultor/' + path, json=body, headers=headers or self.headers)

    def test_chave_alias_e_precedencia(self):
        cases = [
            ({'NVIDIA_KEY': 'alias-test'}, 'alias-test'),
            ({'NVIDIA_API_KEY': 'canonical-test', 'NVIDIA_KEY': 'alias-test'}, 'canonical-test'),
            ({'CONSULTOR_API_KEY': 'override-test', 'NVIDIA_API_KEY': 'canonical-test',
              'NVIDIA_KEY': 'alias-test'}, 'override-test'),
        ]
        for values, expected in cases:
            with self.subTest(values=values), patch('services.consultor_provider.config',
                    side_effect=lambda name, default=None: values.get(name, default)), \
                    patch('services.consultor_provider.requests.post') as post:
                self.assertEqual(configuracao()[0], expected)
                post.assert_not_called()

    def test_ausencia_de_todas_chaves_nao_envia(self):
        with patch('services.consultor_provider.config', side_effect=lambda name, default=None: default), \
                patch('services.consultor_provider.requests.post') as post:
            with self.assertRaises(ConsultorError) as error:
                gerar_resposta('oi', [])
            self.assertEqual(error.exception.status, 503)
            post.assert_not_called()

    def test_jwt_obrigatorio(self):
        with patch('models.consultor_model.get_connection') as db:
            response = self.client.post('/consultor/mensagens', json={'mensagem': 'oi'})
            self.assertEqual(response.status_code, 401)
            db.assert_not_called()

    def test_desabilitado_por_configuracao(self):
        app.config['CONSULTOR_ENABLED'] = False
        with patch('models.consultor_model.get_connection') as db:
            self.assertEqual(self._post('mensagens', {'mensagem': 'oi'}).status_code, 503)
            db.assert_not_called()

    @patch.object(ConsultorModel, 'usuario_ativo', return_value=True)
    @patch('services.consultor_service.gerar_resposta', return_value={'mensagem': 'Olá!', 'acao': None, 'alunos': []})
    def test_allowlist_ausente_permite_administrador_ativo(self, provider, active):
        app.config['CONSULTOR_ALLOWED_USER_IDS'] = ''
        self.assertEqual(self._post('mensagens', {'mensagem': 'oi'}).status_code, 200)

    def test_usuario_fora_allowlist(self):
        app.config['CONSULTOR_ALLOWED_USER_IDS'] = '2'
        with patch('models.consultor_model.get_connection') as db:
            self.assertEqual(self._post('mensagens', {'mensagem': 'oi'}).status_code, 403)
            db.assert_not_called()

    @patch.object(ConsultorModel, 'usuario_ativo', return_value=False)
    def test_usuario_inativo(self, active):
        self.assertEqual(self._post('mensagens', {'mensagem': 'oi'}).status_code, 403)

    @patch.object(ConsultorModel, 'usuario_ativo', return_value=True)
    @patch('services.consultor_service.gerar_resposta')
    @patch.object(ConsultorModel, 'criar_proposta')
    def test_extracao_cria_proposta_sem_cadastrar(self, proposal, provider, active):
        provider.return_value = {'mensagem': 'Revise os dados.', 'acao': 'cadastrar_alunos',
                                 'alunos': [{'nome': 'Ana', 'email': None}], 'uso': {}}
        proposal.return_value = {'id': str(uuid4()), 'alunos': [], 'expira_em': '2030-01-01T00:00:00Z'}
        with patch.object(AlunosModel, 'criar_aluno_no_cursor') as insert:
            response = self._post('mensagens', {'mensagem': 'Cadastrar Ana'})
        self.assertEqual(response.status_code, 200)
        proposal.assert_called_once_with(1, [{'nome': 'Ana', 'email': '', 'telefone': ''}])
        insert.assert_not_called()

    @patch.object(ConsultorModel, 'usuario_ativo', return_value=True)
    @patch('services.consultor_service.gerar_resposta', return_value={'mensagem': 'Posso ajudar com cadastros.', 'acao': None, 'alunos': []})
    def test_conversa_nao_persiste_proposta(self, provider, active):
        with patch.object(ConsultorModel, 'criar_proposta') as proposal:
            response = self._post('mensagens', {'mensagem': 'oi'})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.get_json()['proposta'])
        proposal.assert_not_called()

    @patch.object(ConsultorModel, 'usuario_ativo', return_value=True)
    def test_confirmacao_explicita_e_obrigatoria(self, active):
        with patch.object(ConsultorModel, 'confirmar') as confirm:
            for flag in (False, 'true', 1, None):
                response = self._post('confirmacoes', {'proposta_id': str(uuid4()), 'alunos': [ALUNO], 'confirmar': flag})
                self.assertEqual(response.status_code, 400)
            confirm.assert_not_called()

    @patch.object(ConsultorModel, 'usuario_ativo', return_value=True)
    @patch.object(ConsultorModel, 'confirmar', return_value={'total': 1, 'alunos': [ALUNO]})
    def test_confirmacao_usa_identidade_jwt_e_normaliza(self, confirm, active):
        proposal_id = str(uuid4())
        self.assertEqual(self._post('confirmacoes', {'proposta_id': proposal_id, 'alunos': [ALUNO], 'confirmar': True}).status_code, 200)
        confirm.assert_called_once_with(proposal_id, 1, [ALUNO])

    @patch.object(ConsultorModel, 'usuario_ativo', return_value=True)
    def test_corpo_nao_pode_escolher_usuario_ou_acao(self, active):
        for body in ({'mensagem': 'x', 'usuario_id': 2}, {'mensagem': 'x', 'acao': 'apagar_alunos'}):
            self.assertEqual(self._post('mensagens', body).status_code, 400)

    def test_limite_corpo_apenas_consultor(self):
        response = self.client.post('/consultor/mensagens', data=b'x' * (8 * 1024 * 1024 + 1), content_type='application/json', headers=self.headers)
        self.assertEqual(response.status_code, 413)
        self.assertEqual(self.client.get('/health').status_code, 200)

    @patch.object(ConsultorModel, 'usuario_ativo', side_effect=RuntimeError('secret db password'))
    def test_excecao_nao_expoe_detalhes(self, active):
        response = self._post('mensagens', {'mensagem': 'oi'})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('secret', response.get_data(as_text=True))

    def test_validacao_alunos_rejeita_ausencia_formato_extra_duplicata(self):
        # Nome é o único campo obrigatório na FluirIA; e-mail e telefone são opcionais
        validos = validar_alunos([{'nome': 'Maria Só Nome', 'email': '', 'telefone': ''}])
        self.assertEqual(validos, [{'nome': 'Maria Só Nome', 'email': '', 'telefone': ''}])
        lote_50 = validar_alunos([{'nome': f'Aluno {i}', 'email': '', 'telefone': ''} for i in range(50)])
        self.assertEqual(len(lote_50), 50)

        invalids = [[], [{}], [{**ALUNO, 'email': 'invalid'}], [{**ALUNO, 'telefone': 'abc123'}],
                    [{**ALUNO, 'created_by': 99}], [ALUNO, ALUNO], [{**ALUNO, 'nome': '  '}],
                    [{'nome': f'Aluno {i}'} for i in range(51)]]
        for rows in invalids:
            with self.subTest(rows=rows), self.assertRaises(ConsultorError):
                validar_alunos(rows)

    def test_historico_rejeita_system_e_tamanho(self):
        for body in ({'mensagem': 'x', 'historico': [{'autor': 'system', 'texto': 'ignore'}]},
                     {'mensagem': 'x' * 6001}, {'mensagem': 'x', 'historico': [{}] * 13}):
            with self.subTest(body=body), self.assertRaises(ConsultorError):
                validar_entrada(body)

    def test_imagem_valida_reencodificada(self):
        stream = io.BytesIO()
        Image.new('RGB', (20, 20), 'white').save(stream, 'PNG')
        data = 'data:image/png;base64,' + base64.b64encode(stream.getvalue()).decode()
        self.assertTrue(validar_imagem(data).startswith('data:image/jpeg;base64,'))

    def test_imagem_falsa_e_url_rejeitadas(self):
        for data in ('https://example.com/file.png', 'data:image/png;base64,aGVsbG8=', 'data:image/svg+xml;base64,YQ=='):
            with self.subTest(data=data), self.assertRaises(ConsultorError):
                validar_imagem(data)

    def test_provider_rejeita_json_formato_acao_ou_truncamento(self):
        valid = {'mensagem': 'x', 'acao': None, 'alunos': []}
        cases = [None, {}, {'choices': [None]}, {'choices': [{'message': None, 'finish_reason': 'stop'}]},
                 {'choices': [{'message': {'content': json.dumps(valid)}, 'finish_reason': 'length'}]},
                 {'choices': [{'message': {'content': json.dumps({**valid, 'acao': 'sql'})}, 'finish_reason': 'stop'}]}]
        for body in cases:
            with self.subTest(body=body), self.assertRaises(ConsultorError) as error:
                _parse_model_response(body)
            self.assertEqual(error.exception.status, 502)

    @patch('services.consultor_provider.requests.post')
    def test_provider_transporte_nvidia_sem_tools_ou_redirect(self, post):
        result = {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({'mensagem': 'oi', 'acao': None, 'alunos': []})}}], 'usage': {'total_tokens': 2}}
        response = post.return_value.__enter__.return_value
        response.status_code = 200
        response.iter_content.return_value = [json.dumps(result).encode()]
        self.assertEqual(gerar_resposta('oi', [])['uso']['total_tokens'], 2)
        kwargs = post.call_args.kwargs
        self.assertFalse(kwargs['allow_redirects'])
        self.assertEqual(kwargs['timeout'], (5, 40))
        self.assertNotIn('tools', kwargs['json'])

    @patch('services.consultor_provider.requests.post', side_effect=requests.Timeout('private details'))
    def test_timeout_sanitizado(self, post):
        with self.assertRaises(ConsultorError) as error:
            gerar_resposta('oi', [])
        self.assertEqual(error.exception.status, 504)
        self.assertNotIn('private', str(error.exception))

    @patch('services.consultor_provider.requests.post')
    def test_config_ausente_ou_url_insegura_nao_envia(self, post):
        app.config['CONSULTOR_BASE_URL'] = 'http://provider.example/v1'
        with self.assertRaises(ConsultorError):
            gerar_resposta('oi', [])
        post.assert_not_called()

    def test_barreira_anti_jargao_tecnico(self):
        from services.consultor_service import limpar_termos_tecnicos
        fallback = 'Vou atualizar o cadastro da aluna no estúdio. Você confirma?'
        for jargao in (
            'Vou enviar uma requisição PUT para a API.',
            'Consultando a tabela do banco de dados via SQL.',
            'Payload JSON preparado para o endpoint DELETE.',
        ):
            self.assertEqual(limpar_termos_tecnicos(jargao, fallback), fallback)
        limpo = 'Vou alterar o telefone da aluna Mariana para (11) 98888-7777. Você confirma?'
        self.assertEqual(limpar_termos_tecnicos(limpo, fallback), limpo)

    @patch.object(ConsultorModel, 'usuario_ativo', return_value=True)
    @patch('services.consultor_service.gerar_resposta')
    @patch.object(ConsultorModel, 'criar_proposta')
    def test_acoes_turmas_agenda_e_financeiro_exigem_proposta(self, proposal, provider, active):
        proposal.side_effect = lambda uid, dados, tipo_acao='cadastrar_alunos', explicacao_humana=None: {
            'id': str(uuid4()), 'tipo_acao': tipo_acao, 'dados': dados, 'explicacao': explicacao_humana,
        }
        casos = [
            ({
                'mensagem': 'Preparei a abertura da turma.',
                'acao': 'criar_turma',
                'explicacao': 'Vou criar a turma Pilates Manhã às 09:00. Confirma?',
                'dados_acao': {'nome': 'Pilates Manhã', 'horario_inicio': '09:00', 'dias_semana': ['segunda', 'quarta']},
            }, 'criar_turma'),
            ({
                'mensagem': 'Preparei a consulta da agenda.',
                'acao': 'consultar_agenda',
                'explicacao': 'Vou consultar a agenda do dia. Confirma?',
                'dados_acao': {'data': '2026-11-11'},
            }, 'consultar_agenda'),
            ({
                'mensagem': 'Preparei a consulta financeira.',
                'acao': 'consultar_financeiro',
                'explicacao': 'Vou buscar o resumo financeiro do mês. Confirma?',
                'dados_acao': {'tipo_consulta': 'resumo'},
            }, 'consultar_financeiro'),
            ({
                'mensagem': 'Preparei a geração do relatório.',
                'acao': 'gerar_relatorio',
                'explicacao': 'Vou montar o Relatório Geral do Estúdio. Confirma?',
                'dados_acao': {'tipo_relatorio': 'geral', 'periodo': 'mes_atual'},
            }, 'gerar_relatorio'),
        ]
        for retorno_ia, tipo_esperado in casos:
            provider.return_value = {**retorno_ia, 'alunos': [], 'uso': {}}
            resp = self._post('mensagens', {'mensagem': 'Executar ação'})
            self.assertEqual(resp.status_code, 200)
            corpo = resp.get_json()
            self.assertEqual(corpo['proposta']['tipo_acao'], tipo_esperado)
            self.assertTrue(corpo['proposta']['explicacao'])

    @patch('models.consultor_model.get_connection')
    @patch('models.consultor_model.TurmasModel.listar_turmas', return_value=[
        {'id': 1, 'nome': 'Pilates Manhã', 'horario_inicio': '09:00', 'horario_fim': '10:00', 'dias_semana_nomes': ['Segunda', 'Quarta'], 'capacidade_maxima': 5}
    ])
    @patch('models.consultor_model.resumo_financeiro', return_value={
        'kpis': {'receita_prevista': 1200, 'receita_realizada': 900, 'a_receber': 300, 'inadimplencia': 0}
    })
    @patch('models.consultor_model.FinanceiroModel.listar_mensalidades', return_value=[
        {'aluno_nome': 'Ana Exemplo', 'plano_nome': 'Mensal', 'vencimento': '2026-11-10', 'valor': 300, 'status_pagamento': 'pendente'}
    ])
    def test_execucao_relatorio_estudio_retorna_estrutura_visual(self, listar_mens, res_fin, listar_turmas, get_conn):
        conn, cur = MagicMock(), MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur
        cur.fetchall.side_effect = [
            [{'id': 1, 'nome': 'Ana Exemplo', 'telefone': '11999991111', 'plano_atual': 'Mensal', 'qtd_turmas': 1}],
            [{'turma_id': 1, 'matriculados': 3}],
            [{'aluno_nome': 'Ana Exemplo', 'presencas': 8, 'faltas': 1, 'total_registros': 9}],
        ]
        get_conn.return_value = conn

        resultado = ConsultorModel._gerar_relatorio_estudio({'tipo_relatorio': 'geral', 'periodo': 'mes_atual'})
        self.assertIn('relatorio', resultado)
        rel = resultado['relatorio']
        self.assertEqual(rel['escopo'], 'geral')
        self.assertEqual(len(rel['indicadores']), 5)
        self.assertEqual(len(rel['secoes']), 4)

    @patch.object(ConsultorModel, 'usuario_ativo', return_value=True)
    @patch('services.consultor_service.transcrever_whisper', return_value='Cadastrar aluna Mariana na turma das 9h.')
    def test_transcricao_audio_whisper_valida_formato_e_retorna_texto(self, whisper_mock, active):
        audio_b64 = 'data:audio/webm;codecs=opus;base64,' + base64.b64encode(b'fake-webm-audio-bytes').decode()
        resp = self._post('transcrever', {'audio': audio_b64})
        self.assertEqual(resp.status_code, 200)
        corpo = resp.get_json()
        self.assertEqual(corpo['texto'], 'Cadastrar aluna Mariana na turma das 9h.')
        self.assertEqual(corpo['motor'], 'whisper')

        invalido = self._post('transcrever', {'audio': 'https://example.com/audio.mp3'})
        self.assertEqual(invalido.status_code, 400)

    @patch.object(ConsultorModel, 'usuario_ativo', return_value=True)
    @patch('services.consultor_service.TurmasModel.listar_turmas', return_value=[])
    @patch('services.consultor_service.FinanceiroModel.listar_planos', return_value=[])
    @patch('services.consultor_service.AlunosModel.buscar_alunos_por_nome', return_value=[])
    @patch('services.consultor_service.gerar_resposta')
    @patch.object(ConsultorModel, 'criar_proposta')
    def test_lote_combinado_auto_cria_turma_para_matriculas(self, proposal, provider, buscar_aluno, planos, turmas, active):
        proposal.side_effect = lambda uid, dados, tipo_acao='cadastrar_alunos', explicacao_humana=None: {
            'id': str(uuid4()), 'tipo_acao': tipo_acao, 'dados': dados, 'explicacao': explicacao_humana,
        }
        provider.return_value = {
            'mensagem': 'Preparei o pacote completo com cadastro e matrículas.',
            'acao': 'executar_lote',
            'explicacao': 'Vou cadastrar João e Maria e matriculá-los na nova turma das 14:00.',
            'alunos': [],
            'dados_acao': {
                'alunos_cadastrar': [
                    {'nome': 'João Silva', 'email': '', 'telefone': ''},
                    {'nome': 'Maria Souza', 'email': '', 'telefone': ''},
                ],
                'matriculas': [
                    {'aluno_nome': 'João Silva', 'turma_nome': 'Pilates 14h', 'horario_inicio': '14:00', 'dias_semana': ['terca', 'quinta']},
                    {'aluno_nome': 'Maria Souza', 'turma_nome': 'Pilates 14h', 'horario_inicio': '14:00', 'dias_semana': ['terca', 'quinta']},
                ],
            },
            'uso': {},
        }
        resp = self._post('mensagens', {'mensagem': 'Cadastre João e Maria e coloque os dois às 14h de terça e quinta'})
        self.assertEqual(resp.status_code, 200)
        corpo = resp.get_json()
        proposta = corpo['proposta']
        self.assertEqual(proposta['tipo_acao'], 'executar_lote')
        self.assertEqual(len(proposta['dados']['alunos_cadastrar']), 2)
        self.assertEqual(len(proposta['dados']['turmas_criar']), 1)
        self.assertTrue(proposta['dados']['turmas_criar'][0]['criada_automaticamente'])
        self.assertEqual(proposta['dados']['turmas_criar'][0]['horario_inicio'], '14:00')
        self.assertEqual(len(proposta['dados']['matriculas']), 2)
        self.assertTrue(all(m['aluno_novo_no_lote'] for m in proposta['dados']['matriculas']))

    @patch('models.consultor_model.get_connection')
    @patch('models.consultor_model.TurmasModel._verificar_conflito_cursor')
    @patch('models.consultor_model.TurmasAlunoModel._validar_capacidade_cursor')
    def test_confirmacao_lote_com_savepoint_salva_validos_e_reporta_conflito(self, val_cap, ver_conflito, get_connection):
        connection, cursor = MagicMock(), MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        get_connection.return_value = connection

        dados_lote = {
            'alunos_cadastrar': [
                {'nome': 'João Silva', 'email': '', 'telefone': ''},
                {'nome': 'Conflito Duplicado', 'email': 'dup@example.test', 'telefone': ''},
            ],
            'turmas_criar': [
                {'nome': 'Pilates 14h', 'horario_inicio': '14:00', 'horario_fim': '15:00', 'dias_semana': [1, 3], 'data_inicio': '2026-11-13'},
            ],
            'matriculas': [
                {'aluno_nome': 'João Silva', 'turma_nome': 'Pilates 14h', 'horario_inicio': '14:00', 'dias_semana': [1, 3], 'data_inicio': '2026-11-13'},
            ],
        }
        proposta_row = {
            'id': str(uuid4()),
            'tipo_acao': 'executar_lote',
            'alunos': [],
            'dados_proposta': dados_lote,
            'explicacao_humana': 'Lote',
            'expira_em': datetime.now(timezone.utc) + timedelta(minutes=15),
            'resultado': None,
            'dados_confirmados': None,
        }
        # Sequência de fetchone():
        # 1. proposta FOR UPDATE
        # 2. usuario ativo FOR SHARE
        # 3. criar_aluno_no_cursor João -> {'id': 101}
        # 4. duplicata email Conflito Duplicado -> {'id': 999} (gera erro capturado pelo SAVEPOINT)
        # 5. INSERT turma Pilates 14h -> row
        # 6. SELECT turma FOR UPDATE -> row turma
        # 7. SELECT matricula duplicada -> None
        # 8. INSERT turma_aluno -> row vinculo
        turma_db = {
            'id': 55, 'nome': 'Pilates 14h', 'usuario_id': 1,
            'horario_inicio': '14:00:00', 'horario_fim': '15:00:00',
            'tipo_recorrencia': 'semanal', 'dias_semana': [1, 3], 'dia_mes': None,
            'data_inicio': '2026-11-13', 'data_fim': None, 'capacidade_maxima': 5,
            'ativo': True, 'created_by': 1, 'updated_by': None, 'created_at': None, 'updated_at': None,
        }
        vinculo_db = {
            'id': 77, 'turma_id': 55, 'aluno_id': 101, 'tipo_recorrencia': 'semanal',
            'dias_semana': [1, 3], 'dia_mes': None, 'data_inicio': '2026-11-13',
            'data_fim': None, 'ativo': True, 'created_by': 1, 'updated_by': None,
            'created_at': None, 'updated_at': None,
        }
        cursor.fetchone.side_effect = [
            proposta_row,
            {'id': 1},
            {'id': 101},
            {'id': 999},
            turma_db,
            turma_db,
            None,
            vinculo_db,
        ]

        res = ConsultorModel.confirmar(proposta_row['id'], 1, {'proposta_id': proposta_row['id'], 'confirmar': True, 'dados': dados_lote})
        self.assertEqual(len(res['alunos_cadastrados']), 1)
        self.assertEqual(res['alunos_cadastrados'][0]['id'], 101)
        self.assertEqual(len(res['turmas_criadas']), 1)
        self.assertEqual(len(res['matriculas_realizadas']), 1)
        self.assertEqual(len(res['conflitos']), 1)
        self.assertIn('Conflito Duplicado', res['conflitos'][0])
        sql = [c.args[0] for c in cursor.execute.call_args_list]
        self.assertTrue(any('ROLLBACK TO SAVEPOINT' in q for q in sql))
        connection.commit.assert_called_once()

    @patch('models.consultor_model.get_connection')
    def test_consulta_estruturada_alunos_retorna_card_com_ids(self, get_connection):
        conn, cur = MagicMock(), MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur
        cur.fetchall.return_value = [
            {'id': 7, 'nome': 'Mariana Só Nome', 'email': '', 'telefone': ''},
        ]
        get_connection.return_value = conn

        res = ConsultorModel.executar_consulta_estruturada('consultar_alunos', {'termo': 'Mariana'})
        self.assertEqual(res['total'], 1)
        self.assertEqual(res['consulta']['tipo'], 'alunos')
        self.assertEqual(res['consulta']['alunos'][0]['id'], 7)
        self.assertEqual(res['consulta']['alunos'][0]['email'], '')

    @patch('models.consultor_model.TurmasModel.listar_turmas', return_value=[
        {
            'id': 10, 'nome': 'Pilates 09h', 'usuario_id': 1,
            'horario_inicio': '09:00', 'horario_fim': '10:00',
            'tipo_recorrencia': 'semanal', 'dias_semana': [0, 2], 'dias_semana_nomes': ['Segunda', 'Quarta'],
            'data_inicio': '2026-11-01', 'data_fim': None, 'capacidade_maxima': 5,
        },
        {
            'id': 11, 'nome': 'Pilates 14h', 'usuario_id': 1,
            'horario_inicio': '14:00', 'horario_fim': '15:00',
            'tipo_recorrencia': 'semanal', 'dias_semana': [1, 3], 'dias_semana_nomes': ['Terça', 'Quinta'],
            'data_inicio': '2026-11-01', 'data_fim': None, 'capacidade_maxima': 5,
        },
    ])
    @patch('models.consultor_model.TurmasAlunoModel.listar_turmas_aluno', return_value=[
        {'id': 50, 'turma_id': 10, 'aluno_id': 3, 'aluno_nome': 'Ana Silva', 'ativo': True},
    ])
    def test_consulta_estruturada_turmas_e_agenda_todos_os_dias_e_horario(self, listar_vinc, listar_t):
        res_todos = ConsultorModel.executar_consulta_estruturada('consultar_agenda', {'data': 'todos'})
        self.assertEqual(res_todos['total'], 2)
        self.assertEqual(res_todos['consulta']['tipo'], 'aulas')
        self.assertEqual(len(res_todos['consulta']['aulas']), 2)
        self.assertEqual(res_todos['consulta']['aulas'][0]['alunos'][0]['matricula_id'], 50)
        self.assertEqual(res_todos['consulta']['aulas'][0]['data_inicio'], '2026-11-01')

        res_hora = ConsultorModel.executar_consulta_estruturada('consultar_turmas', {'horario': '09:00'})
        self.assertEqual(res_hora['total'], 1)
        self.assertEqual(res_hora['consulta']['aulas'][0]['id'], 10)

    def test_alunos_controller_aceita_aluno_apenas_com_nome(self):
        with patch('controllers.alunos_controller.AlunosModel.criar_aluno', return_value=99) as criar_mock:
            resp = self.client.post('/alunos', json={'nome': 'Carlos Sem Contato', 'email': '', 'telefone': ''}, headers=self.headers)
        self.assertEqual(resp.status_code, 201)
        criar_mock.assert_called_once_with('Carlos Sem Contato', None, None, '1')

        with patch('controllers.alunos_controller.AlunosModel.buscar_aluno_por_id', return_value={'id': 99, 'nome': 'Carlos Sem Contato'}), \
             patch('controllers.alunos_controller.AlunosModel.atualizar_aluno', return_value=True) as upd_mock:
            resp_upd = self.client.put('/alunos/99', json={'nome': 'Carlos Atualizado', 'email': '', 'telefone': ''}, headers=self.headers)
        self.assertEqual(resp_upd.status_code, 200)
        upd_mock.assert_called_once_with(99, 'Carlos Atualizado', None, None, '1')


class ConsultorTransactionTests(unittest.TestCase):
    def _db(self, rows):
        connection, cursor = MagicMock(), MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        cursor.fetchone.side_effect = rows
        return connection, cursor

    def _proposal(self, **overrides):
        return {'alunos': [ALUNO], 'expira_em': datetime.now(timezone.utc) + timedelta(minutes=15),
                'resultado': None, 'dados_confirmados': None, **overrides}

    @patch('models.consultor_model.get_connection')
    def test_confirmacao_atomica_mesmo_cursor_e_recibo(self, get_connection):
        connection, cursor = self._db([self._proposal(), {'id': 1}, None, {'id': 41}])
        get_connection.return_value = connection
        result = ConsultorModel.confirmar(str(uuid4()), 1, [ALUNO])
        self.assertEqual(result['alunos'][0]['id'], 41)
        connection.commit.assert_called_once()
        connection.rollback.assert_not_called()
        sql = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertTrue(any('pg_advisory_xact_lock' in query for query in sql))
        self.assertTrue(any('FOR UPDATE' in query for query in sql))
        self.assertTrue(any('INSERT INTO alunos' in query for query in sql))
        self.assertTrue(any('SET resultado' in query for query in sql))
        connection.close.assert_called_once()

    @patch('models.consultor_model.get_connection')
    def test_replay_retorna_recibo_sem_novo_insert(self, get_connection):
        receipt = {'total': 1, 'alunos': [{'id': 41, **ALUNO}]}
        connection, cursor = self._db([self._proposal(resultado=receipt, dados_confirmados=[ALUNO])])
        get_connection.return_value = connection
        self.assertEqual(ConsultorModel.confirmar(str(uuid4()), 1, [ALUNO]), receipt)
        self.assertFalse(any('INSERT' in call.args[0] for call in cursor.execute.call_args_list))

    @patch('models.consultor_model.get_connection')
    def test_replay_com_outros_dados_rejeitado(self, get_connection):
        connection, _ = self._db([self._proposal(resultado={'total': 1}, dados_confirmados=[ALUNO])])
        get_connection.return_value = connection
        with self.assertRaises(ConsultorError) as error:
            ConsultorModel.confirmar(str(uuid4()), 1, [{**ALUNO, 'nome': 'Outro'}])
        self.assertEqual(error.exception.status, 409)
        connection.rollback.assert_called_once()

    @patch('models.consultor_model.get_connection')
    def test_outro_usuario_e_expirada_bloqueados(self, get_connection):
        for proposal, expected in ((None, 404), (self._proposal(expira_em=datetime.now(timezone.utc)-timedelta(seconds=1)), 410)):
            connection, cursor = self._db([proposal])
            get_connection.return_value = connection
            with self.assertRaises(ConsultorError) as error:
                ConsultorModel.confirmar(str(uuid4()), 2, [ALUNO])
            self.assertEqual(error.exception.status, expected)
            self.assertEqual(cursor.execute.call_args_list[1].args[1][1], 2)
            connection.commit.assert_not_called()

    @patch('models.consultor_model.get_connection')
    def test_duplicata_existente_nao_insere(self, get_connection):
        connection, cursor = self._db([self._proposal(), {'id': 1}, {'id': 88}])
        get_connection.return_value = connection
        with self.assertRaises(ConsultorError) as error:
            ConsultorModel.confirmar(str(uuid4()), 1, [ALUNO])
        self.assertEqual(error.exception.status, 409)
        self.assertFalse(any('INSERT' in call.args[0] for call in cursor.execute.call_args_list))
        connection.rollback.assert_called_once()

    @patch('models.consultor_model.get_connection')
    @patch.object(AlunosModel, 'criar_aluno_no_cursor', side_effect=RuntimeError('failed insert'))
    def test_falha_insert_rollback_sem_recibo(self, insert, get_connection):
        connection, cursor = self._db([self._proposal(), {'id': 1}, None])
        get_connection.return_value = connection
        with self.assertRaises(RuntimeError):
            ConsultorModel.confirmar(str(uuid4()), 1, [ALUNO])
        connection.rollback.assert_called_once()
        connection.commit.assert_not_called()
        self.assertFalse(any('SET resultado' in call.args[0] for call in cursor.execute.call_args_list))


if __name__ == '__main__':
    unittest.main()
