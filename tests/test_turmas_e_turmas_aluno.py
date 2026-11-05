import unittest
from datetime import date, time
from unittest.mock import MagicMock, patch
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token

from routes.turmas_routes import turmas_bp
from routes.turmas_aluno_routes import turmas_aluno_bp
from models.turmas_model import (
    TurmasModel,
    ConflitoHorarioTurmaError,
    calcular_horario_fim_padrao,
    normalizar_horario,
    normalizar_dias_semana,
    turma_ocorre_na_data,
)
from models.turmas_aluno_model import (
    TurmasAlunoModel,
    CapacidadeTurmaExcedidaError,
    MatriculaDuplicadaTurmaError,
    aluno_programado_na_data,
)


class TurmasETurmasAlunoTest(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config["TESTING"] = True
        self.app.config["JWT_SECRET_KEY"] = "test-only-key-with-at-least-32-characters"
        JWTManager(self.app)
        self.app.register_blueprint(turmas_bp)
        self.app.register_blueprint(turmas_aluno_bp)
        self.client = self.app.test_client()
        with self.app.app_context():
            self.headers = {"Authorization": "Bearer " + create_access_token(identity="1")}

    def _mock_db(self, fetchone_side_effect=None, fetchall_side_effect=None, rowcount=1):
        cursor = MagicMock()
        if isinstance(fetchone_side_effect, list):
            cursor.fetchone.side_effect = fetchone_side_effect
        else:
            cursor.fetchone.return_value = fetchone_side_effect

        if isinstance(fetchall_side_effect, list):
            cursor.fetchall.side_effect = fetchall_side_effect
        else:
            cursor.fetchall.return_value = fetchall_side_effect or []

        cursor.rowcount = rowcount
        ctx = MagicMock()
        ctx.__enter__.return_value = cursor
        conn = MagicMock()
        conn.cursor.return_value = ctx
        return conn, cursor

    # 1. Testes de Utilitários e Regras de Negócio (ADR-002)
    def test_horario_fim_padrao_adiciona_uma_hora(self):
        inicio = normalizar_horario("08:00")
        fim = calcular_horario_fim_padrao(inicio, None)
        self.assertEqual(fim, time(9, 0))

    def test_horario_fim_explicito_respeitado_e_valida_ordem(self):
        inicio = normalizar_horario("08:00")
        fim = calcular_horario_fim_padrao(inicio, "09:30")
        self.assertEqual(fim, time(9, 30))
        with self.assertRaises(ValueError):
            calcular_horario_fim_padrao(inicio, "07:30")

    def test_normalizar_dias_semana_aceita_nomes_e_inteiros(self):
        dias = normalizar_dias_semana(["segunda-feira", "quinta", 5])
        self.assertEqual(dias, [0, 3, 5])

    def test_recorrencia_turma_e_aluno_por_data(self):
        turma = {
            "tipo_recorrencia": "semanal",
            "dias_semana": [0, 3],  # Segunda (0) e Quinta (3)
            "data_inicio": date(2026, 10, 1),
            "data_fim": None,
            "ativo": True,
        }
        # 2026-10-26 é segunda-feira (0), 2026-10-27 é terça-feira (1), 2026-10-29 é quinta-feira (3)
        self.assertTrue(turma_ocorre_na_data(turma, date(2026, 10, 26)))
        self.assertFalse(turma_ocorre_na_data(turma, date(2026, 10, 27)))
        self.assertTrue(turma_ocorre_na_data(turma, date(2026, 10, 29)))

        vinculo_seg_qui = {
            "tipo_recorrencia": "semanal",
            "dias_semana": [0, 3],
            "data_inicio": date(2026, 10, 1),
            "ativo": True,
        }
        self.assertTrue(aluno_programado_na_data(vinculo_seg_qui, date(2026, 10, 26)))
        self.assertFalse(aluno_programado_na_data(vinculo_seg_qui, date(2026, 10, 28)))

    # 2. Testes de Endpoints de Turmas (Controller + Rotas + JWT)
    def test_rotas_turmas_exigem_jwt(self):
        self.assertEqual(self.client.get("/turmas").status_code, 401)
        self.assertEqual(self.client.post("/turmas", json={}).status_code, 401)
        self.assertEqual(self.client.get("/turmas/agenda").status_code, 401)

    @patch.object(TurmasModel, "criar_turma")
    def test_post_turma_calcula_horario_fim_automatico_e_dias_semana(self, mock_criar):
        mock_criar.return_value = {
            "id": 1,
            "nome": "Pilates Manhã",
            "usuario_id": 2,
            "horario_inicio": "07:00",
            "horario_fim": "08:00",
            "tipo_recorrencia": "semanal",
            "dias_semana": [0, 2, 4],
            "capacidade_maxima": 5,
            "ativo": True,
        }
        payload = {
            "nome": "Pilates Manhã",
            "usuario_id": 2,
            "horario_inicio": "07:00",
            "tipo_recorrencia": "semanal",
            "dias_semana": ["segunda", "quarta", "sexta"],
            "data_inicio": "2026-10-23",
        }
        resp = self.client.post("/turmas", json=payload, headers=self.headers)
        self.assertEqual(resp.status_code, 201)
        kwargs = mock_criar.call_args.kwargs
        self.assertEqual(kwargs["horario_inicio"], "07:00")
        self.assertEqual(kwargs["horario_fim"], "08:00")
        self.assertEqual(kwargs["dias_semana"], [0, 2, 4])
        self.assertEqual(kwargs["capacidade_maxima"], 5)

    @patch.object(TurmasModel, "criar_turma")
    def test_post_turma_conflito_horario_retorna_409(self, mock_criar):
        mock_criar.side_effect = ConflitoHorarioTurmaError(
            "Conflito de horário com a turma 'Pilates 07h' (07:00 - 08:00)"
        )
        payload = {
            "nome": "Funcional",
            "usuario_id": 2,
            "horario_inicio": "07:30",
            "data_inicio": "2026-10-23",
        }
        resp = self.client.post("/turmas", json=payload, headers=self.headers)
        self.assertEqual(resp.status_code, 409)
        self.assertIn("Conflito de horário", resp.get_json()["erro"])

    # 3. Testes de Conflito e Persistência no TurmasModel
    @patch("models.turmas_model.get_connection")
    def test_model_criar_turma_detecta_sobreposicao_no_mesmo_dia_semana(self, mock_conn):
        turma_existente = {
            "id": 10,
            "nome": "Pilates Base",
            "usuario_id": 1,
            "horario_inicio": time(8, 0),
            "horario_fim": time(9, 0),
            "tipo_recorrencia": "semanal",
            "dias_semana": [0, 2],
            "dia_mes": None,
            "data_inicio": date(2026, 10, 1),
            "data_fim": None,
            "ativo": True,
        }
        conn, cursor = self._mock_db(fetchall_side_effect=[[turma_existente]])
        mock_conn.return_value = conn

        with self.assertRaises(ConflitoHorarioTurmaError):
            TurmasModel.criar_turma(
                nome="Nova Turma Conflitante",
                usuario_id=1,
                horario_inicio="08:30",
                horario_fim="09:30",
                tipo_recorrencia="semanal",
                dias_semana=[0, 4],  # conflita na segunda-feira (0)
                data_inicio=date(2026, 10, 15),
            )
        conn.rollback.assert_called_once()

    @patch("models.turmas_model.get_connection")
    def test_model_deletar_turma_registra_auditoria(self, mock_conn):
        conn, cursor = self._mock_db(
            fetchone_side_effect=[
                {"id": 5, "nome": "Turma Noite", "horario_inicio": time(19, 0), "horario_fim": time(20, 0)},
                {"nome": "Admin"},
            ],
            rowcount=1,
        )
        mock_conn.return_value = conn

        removidas = TurmasModel.deletar_turma(5, usuario_logado_id=1)
        self.assertEqual(removidas, 1)
        conn.commit.assert_called_once()
        sqls = [c.args[0] for c in cursor.execute.call_args_list]
        self.assertTrue(any("INSERT INTO public.auditoria" in s for s in sqls))
        self.assertTrue(any("DELETE FROM public.turmas WHERE id = %s" in s for s in sqls))

    # 4. Testes de TurmasAluno (Matrícula, Capacidade Máxima, Reposição/Avulsa e Agenda)
    @patch("models.turmas_aluno_model.get_connection")
    def test_associar_aluno_bloqueia_quando_capacidade_maxima_atingida(self, mock_conn):
        turma_row = {
            "id": 1,
            "nome": "Turma Lotada",
            "horario_inicio": time(8, 0),
            "horario_fim": time(9, 0),
            "tipo_recorrencia": "semanal",
            "dias_semana": [0, 3],
            "dia_mes": None,
            "data_inicio": date(2026, 10, 1),
            "data_fim": None,
            "capacidade_maxima": 2,
            "ativo": True,
        }
        existentes = [
            {"id": 1, "aluno_id": 10, "tipo_recorrencia": "semanal", "dias_semana": [0, 3], "data_inicio": date(2026, 10, 1), "data_fim": None, "ativo": True},
            {"id": 2, "aluno_id": 11, "tipo_recorrencia": "semanal", "dias_semana": [0, 3], "data_inicio": date(2026, 10, 1), "data_fim": None, "ativo": True},
        ]
        conn, cursor = self._mock_db(
            fetchone_side_effect=[turma_row, {"id": 12}],
            fetchall_side_effect=[existentes],
        )
        mock_conn.return_value = conn

        with self.assertRaises(CapacidadeTurmaExcedidaError):
            TurmasAlunoModel.associar_aluno_a_turma(
                turma_id=1,
                aluno_id=12,
                tipo_recorrencia="semanal",
                dias_semana=[0],  # Tenta entrar na segunda-feira já com 2/2 alunos
                data_inicio=date(2026, 10, 26),
            )
        conn.rollback.assert_called_once()

    @patch("models.turmas_aluno_model.get_connection")
    def test_resolver_agenda_por_data_combina_fixos_e_reposicao_calculando_vagas(self, mock_conn):
        data_alvo = date(2026, 10, 26)  # Segunda-feira (weekday=0)
        turmas_db = [
            {
                "id": 1,
                "nome": "Pilates 08h",
                "usuario_id": 2,
                "horario_inicio": time(8, 0),
                "horario_fim": time(9, 0),
                "tipo_recorrencia": "semanal",
                "dias_semana": [0, 3],
                "dia_mes": None,
                "data_inicio": date(2026, 10, 1),
                "data_fim": None,
                "capacidade_maxima": 5,
                "ativo": True,
            }
        ]
        vinculos_db = [
            {
                "id": 100,
                "turma_id": 1,
                "aluno_id": 10,
                "tipo_recorrencia": "semanal",
                "dias_semana": [0, 3],
                "dia_mes": None,
                "data_inicio": date(2026, 10, 1),
                "data_fim": None,
                "ativo": True,
                "aluno_nome": "Maria Fixa Seg/Qui",
                "email": "maria@fluire.com",
                "telefone": "87999990000",
            },
            {
                "id": 101,
                "turma_id": 1,
                "aluno_id": 11,
                "tipo_recorrencia": "semanal",
                "dias_semana": [3],  # Só faz quinta-feira, não deve contar na segunda
                "dia_mes": None,
                "data_inicio": date(2026, 10, 1),
                "data_fim": None,
                "ativo": True,
                "aluno_nome": "João Só Quinta",
                "email": "joao@fluire.com",
                "telefone": "87999991111",
            },
            {
                "id": 102,
                "turma_id": 1,
                "aluno_id": 12,
                "tipo_recorrencia": "reposicao",
                "dias_semana": None,
                "dia_mes": None,
                "data_inicio": date(2026, 10, 26),  # Reposição exatamente nesta segunda
                "data_fim": date(2026, 10, 26),
                "ativo": True,
                "aluno_nome": "Ana Reposição",
                "email": "ana@fluire.com",
                "telefone": "87999992222",
            },
        ]
        conn, _ = self._mock_db(fetchall_side_effect=[turmas_db, vinculos_db])
        mock_conn.return_value = conn

        resp = self.client.get("/turmas/agenda?data=2026-10-26", headers=self.headers)
        self.assertEqual(resp.status_code, 200)
        dados = resp.get_json()
        self.assertEqual(dados["total_turmas"], 1)
        turma_agenda = dados["turmas"][0]
        self.assertEqual(turma_agenda["vagas_ocupadas"], 2)
        self.assertEqual(turma_agenda["vagas_disponiveis"], 3)
        self.assertFalse(turma_agenda["lotada"])
        nomes = [a["aluno_nome"] for a in turma_agenda["alunos"]]
        self.assertEqual(nomes, ["Maria Fixa Seg/Qui", "Ana Reposição"])

    # 5. Testes de Frequências por Turma (sem depender de aulas) e Dashboard
    @patch("models.frequencias_model.get_connection")
    def test_registrar_frequencia_direto_por_turma_id_sem_aula_id(self, mock_conn):
        from routes.frequencias_routes import frequencias_bp
        self.app.register_blueprint(frequencias_bp)

        conn, cursor = self._mock_db(
            fetchone_side_effect=[
                None,
                {
                    "id": 55,
                    "turma_id": 1,
                    "aluno_id": 10,
                    "presente": True,
                    "data_presenca": date(2026, 10, 26),
                },
            ]
        )
        mock_conn.return_value = conn

        resp = self.client.post(
            "/frequencias",
            json={"turma_id": 1, "aluno_id": 10, "presente": 1, "data_presenca": "2026-10-26"},
            headers=self.headers,
        )
        self.assertEqual(resp.status_code, 201)
        body = resp.get_json()
        self.assertEqual(body["turma_id"], 1)
        self.assertNotIn("aula_id", body)
        self.assertTrue(body["presente"])

    @patch.object(TurmasAlunoModel, "resolver_agenda_por_data")
    def test_dashboard_proximas_aulas_usa_agenda_de_turmas(self, mock_agenda):
        from services.dashboard_service import DashboardService
        mock_agenda.return_value = [
            {
                "id": 7,
                "nome": "Pilates 08h",
                "usuario_id": 2,
                "horario_inicio": "08:00",
                "horario_fim": "09:00",
                "data": "2026-10-26",
                "vagas_ocupadas": 4,
                "vagas_disponiveis": 1,
                "capacidade_maxima": 5,
                "lotada": False,
            }
        ]
        proximas = DashboardService.get_proximas_aulas()
        self.assertEqual(len(proximas), 1)
        self.assertEqual(proximas[0]["turma_id"], 7)
        self.assertEqual(proximas[0]["students"], "4/5 alunos")
        self.assertEqual(proximas[0]["status"], "ativa")

    @patch("models.turmas_aluno_model.get_connection")
    def test_validar_capacidade_semanal_considera_reposicoes_e_marcadores_reagendados(self, mock_conn):
        turma_row = {
            "id": 1,
            "nome": "Pilates 09h",
            "horario_inicio": time(9, 0),
            "horario_fim": time(10, 0),
            "tipo_recorrencia": "semanal",
            "dias_semana": [0],
            "dia_mes": None,
            "data_inicio": date(2026, 10, 1),
            "data_fim": None,
            "capacidade_maxima": 5,
            "ativo": True,
        }
        existentes_com_reposicao = [
            {"id": 1, "turma_id": 1, "aluno_id": 10, "tipo_recorrencia": "semanal", "dias_semana": [0], "data_inicio": date(2026, 10, 1), "data_fim": None, "ativo": True},
            {"id": 2, "turma_id": 1, "aluno_id": 11, "tipo_recorrencia": "semanal", "dias_semana": [0], "data_inicio": date(2026, 10, 1), "data_fim": None, "ativo": True},
            {"id": 3, "turma_id": 1, "aluno_id": 12, "tipo_recorrencia": "semanal", "dias_semana": [0], "data_inicio": date(2026, 10, 1), "data_fim": None, "ativo": True},
            {"id": 4, "turma_id": 1, "aluno_id": 13, "tipo_recorrencia": "semanal", "dias_semana": [0], "data_inicio": date(2026, 10, 1), "data_fim": None, "ativo": True},
            {"id": 5, "turma_id": 1, "aluno_id": 20, "tipo_recorrencia": "reposicao", "dias_semana": None, "data_inicio": date(2026, 11, 2), "data_fim": date(2026, 11, 2), "ativo": True},
        ]
        conn1, _ = self._mock_db(
            fetchone_side_effect=[turma_row, {"id": 30}],
            fetchall_side_effect=[existentes_com_reposicao],
        )
        mock_conn.return_value = conn1

        with self.assertRaises(CapacidadeTurmaExcedidaError):
            TurmasAlunoModel.associar_aluno_a_turma(
                turma_id=1,
                aluno_id=30,
                tipo_recorrencia="semanal",
                dias_semana=[0],
                data_inicio=date(2026, 11, 2),
            )

        existentes_com_vaga_liberada = [
            {"id": 1, "turma_id": 1, "aluno_id": 10, "tipo_recorrencia": "semanal", "dias_semana": [0], "data_inicio": date(2026, 10, 1), "data_fim": None, "ativo": True},
            {"id": 2, "turma_id": 1, "aluno_id": 11, "tipo_recorrencia": "semanal", "dias_semana": [0], "data_inicio": date(2026, 10, 1), "data_fim": None, "ativo": True},
            {"id": 3, "turma_id": 1, "aluno_id": 12, "tipo_recorrencia": "semanal", "dias_semana": [0], "data_inicio": date(2026, 10, 1), "data_fim": None, "ativo": True},
            {"id": 4, "turma_id": 1, "aluno_id": 13, "tipo_recorrencia": "semanal", "dias_semana": [0], "data_inicio": date(2026, 10, 1), "data_fim": None, "ativo": True},
            {"id": 5, "turma_id": 1, "aluno_id": 14, "tipo_recorrencia": "semanal", "dias_semana": [0], "data_inicio": date(2026, 10, 1), "data_fim": None, "ativo": True},
            {"id": 6, "turma_id": 1, "aluno_id": 10, "tipo_recorrencia": "reposicao", "dias_semana": None, "data_inicio": date(2026, 11, 2), "data_fim": date(2026, 11, 2), "ativo": False},
        ]
        criado_row = {
            "id": 99,
            "turma_id": 1,
            "aluno_id": 30,
            "tipo_recorrencia": "semanal",
            "dias_semana": [0],
            "dia_mes": None,
            "data_inicio": date(2026, 11, 2),
            "data_fim": date(2026, 11, 2),
            "ativo": True,
            "created_by": 1,
            "updated_by": None,
            "created_at": "2026-11-01T10:00:00",
            "updated_at": "2026-11-01T10:00:00",
        }
        conn2, _ = self._mock_db(
            fetchone_side_effect=[turma_row, {"id": 30}, criado_row],
            fetchall_side_effect=[existentes_com_vaga_liberada],
        )
        mock_conn.return_value = conn2

        res = TurmasAlunoModel.associar_aluno_a_turma(
            turma_id=1,
            aluno_id=30,
            tipo_recorrencia="semanal",
            dias_semana=[0],
            data_inicio=date(2026, 11, 2),
            data_fim=date(2026, 11, 2),
        )
        self.assertEqual(res["id"], 99)
        conn2.commit.assert_called_once()

    @patch("models.turmas_aluno_model.get_connection")
    def test_atualizar_vinculo_turma_aluno_bloqueia_turma_for_update_em_ordem_consistente(self, mock_conn):
        ref_row = {"id": 42, "turma_id": 1, "aluno_id": 10}
        turma_row = {"id": 1, "nome": "Pilates 09h", "capacidade_maxima": 5, "dias_semana": [0, 3], "dia_mes": None}
        atualizado_row = {
            "id": 42,
            "turma_id": 1,
            "aluno_id": 10,
            "tipo_recorrencia": "semanal",
            "dias_semana": [0, 3],
            "dia_mes": None,
            "data_inicio": date(2026, 11, 2),
            "data_fim": None,
            "ativo": True,
            "created_by": 1,
            "updated_by": 1,
            "created_at": "2026-10-01T10:00:00",
            "updated_at": "2026-11-01T10:00:00",
        }
        conn, cursor = self._mock_db(
            fetchone_side_effect=[ref_row, turma_row, ref_row, atualizado_row],
            fetchall_side_effect=[[]],
        )
        mock_conn.return_value = conn

        res = TurmasAlunoModel.atualizar_vinculo_turma_aluno(
            vinculo_id=42,
            tipo_recorrencia="semanal",
            dias_semana=[0, 3],
            dia_mes=None,
            data_inicio=date(2026, 11, 2),
            data_fim=None,
            ativo=True,
            usuario_logado_id=1,
        )
        self.assertEqual(res["id"], 42)
        conn.commit.assert_called_once()

        sqls = [" ".join(c.args[0].strip().split()) for c in cursor.execute.call_args_list]
        idx_lock_turma = next(
            i for i, s in enumerate(sqls) if "FROM public.turmas" in s and "FOR UPDATE" in s
        )
        idx_lock_vinculo = next(
            i for i, s in enumerate(sqls) if "FROM public.turmas_aluno WHERE id = %s FOR UPDATE" in s
        )
        self.assertLess(idx_lock_turma, idx_lock_vinculo)


if __name__ == "__main__":
    unittest.main()

