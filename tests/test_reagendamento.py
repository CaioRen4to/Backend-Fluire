import copy
import os
import unittest
from datetime import date, datetime, time, timedelta
from unittest.mock import MagicMock, patch
from flask import Flask, jsonify

from config.settings import Config
from extensions.limiter_config import init_limiter, limiter
from routes.reagendamento_routes import reagendamento_bp
from services.token_reagendamento_service import (
    TokenReagendamentoService,
    obter_fuso_sao_paulo,
)
from models.turmas_aluno_model import (
    TurmasAlunoModel,
    CapacidadeTurmaExcedidaError,
    ReagendamentoJaRealizadoError,
    PrazoReagendamentoExpiradoError,
)


class _CursorStatefulFake:
    def __init__(self, banco):
        self.banco = banco
        self._resultado_one = None
        self._resultado_all = []
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        return False

    def execute(self, sql, params=None):
        sql_norm = " ".join(sql.strip().split())
        params = list(params) if params else []
        self._resultado_one = None
        self._resultado_all = []
        self.rowcount = 0

        if "ARRAY( SELECT ex.data_inicio FROM public.turmas_aluno ex" in sql_norm:
            vinculo_id = int(params[0])
            ta = next((v for v in self.banco.work_turmas_aluno if v["id"] == vinculo_id), None)
            if not ta:
                self._resultado_one = None
                return
            t = self.banco.work_turmas.get(int(ta["turma_id"]))
            al = self.banco.work_alunos.get(int(ta["aluno_id"]))
            if not t or not al:
                self._resultado_one = None
                return
            datas_reag = [
                ex["data_inicio"]
                for ex in self.banco.work_turmas_aluno
                if int(ex["turma_id"]) == int(ta["turma_id"])
                and int(ex["aluno_id"]) == int(ta["aluno_id"])
                and not ex.get("ativo", True)
                and (ex.get("tipo_recorrencia") or "").lower() == "reposicao"
                and ex.get("data_inicio") == ex.get("data_fim")
            ]
            self._resultado_one = {
                **copy.deepcopy(ta),
                "turma_nome": t["nome"],
                "usuario_id": t["usuario_id"],
                "horario_inicio": t["horario_inicio"],
                "horario_fim": t["horario_fim"],
                "turma_tipo_recorrencia": t["tipo_recorrencia"],
                "turma_dias_semana": copy.deepcopy(t.get("dias_semana")),
                "turma_dia_mes": t.get("dia_mes"),
                "turma_data_inicio": t.get("data_inicio"),
                "turma_data_fim": t.get("data_fim"),
                "capacidade_maxima": t.get("capacidade_maxima", 5),
                "turma_ativa": t.get("ativo", True),
                "turma_updated_at": t.get("updated_at"),
                "aluno_nome": al["nome"],
                "email": al.get("email"),
                "telefone": al.get("telefone"),
                "aluno_ativo": al.get("ativo", True),
                "professor_nome": t.get("professor_nome", "Camila"),
                "datas_reagendadas": datas_reag,
            }
            self.rowcount = 1
            return

        if sql_norm.startswith("SELECT id, turma_id, aluno_id, tipo_recorrencia") and "FROM public.turmas_aluno WHERE id = %s FOR UPDATE" in sql_norm:
            vinculo_id = int(params[0])
            ta = next((v for v in self.banco.work_turmas_aluno if v["id"] == vinculo_id), None)
            self._resultado_one = copy.deepcopy(ta) if ta else None
            self.rowcount = 1 if ta else 0
            return

        if "FROM public.alunos WHERE id = %s" in sql_norm:
            aluno_id = int(params[0])
            al = self.banco.work_alunos.get(aluno_id)
            self._resultado_one = copy.deepcopy(al) if al else None
            self.rowcount = 1 if al else 0
            return

        if "FROM public.turmas t LEFT JOIN public.usuarios u ON t.usuario_id = u.id WHERE t.id = %s FOR UPDATE OF t" in sql_norm:
            tid = int(params[0])
            t = self.banco.work_turmas.get(tid)
            if t:
                row = copy.deepcopy(t)
                row.setdefault("turma_updated_at", t.get("updated_at"))
                row.setdefault("professor_nome", t.get("professor_nome", "Camila"))
                self._resultado_one = row
                self.rowcount = 1
            return

        if "FROM public.turmas_aluno WHERE aluno_id = %s AND turma_id = ANY(%s) AND id != %s FOR UPDATE" in sql_norm:
            aluno_id = int(params[0])
            turma_ids = {int(x) for x in params[1]}
            ignorar_id = int(params[2])
            self._resultado_all = [
                copy.deepcopy(v)
                for v in self.banco.work_turmas_aluno
                if int(v["aluno_id"]) == aluno_id
                and int(v["turma_id"]) in turma_ids
                and int(v["id"]) != ignorar_id
            ]
            self.rowcount = len(self._resultado_all)
            return

        if "FROM public.turmas_aluno WHERE turma_id = %s AND ( ativo = TRUE OR (ativo = FALSE AND tipo_recorrencia = 'reposicao' AND data_inicio = data_fim) )" in sql_norm:
            turma_id = int(params[0])
            ignorar_id = int(params[1]) if len(params) > 1 else None
            rows = []
            for v in self.banco.work_turmas_aluno:
                if int(v["turma_id"]) != turma_id:
                    continue
                if ignorar_id is not None and int(v["id"]) == ignorar_id:
                    continue
                ativo = bool(v.get("ativo", True))
                eh_excecao = (
                    not ativo
                    and (v.get("tipo_recorrencia") or "").lower() == "reposicao"
                    and v.get("data_inicio") == v.get("data_fim")
                )
                if ativo or eh_excecao:
                    rows.append(copy.deepcopy(v))
            self._resultado_all = rows
            self.rowcount = len(rows)
            return

        if sql_norm.startswith("INSERT INTO public.turmas_aluno"):
            turma_id, aluno_id, data_ini, data_fim = (
                int(params[0]),
                int(params[1]),
                params[2],
                params[3],
            )
            ativo = "FALSE" not in sql_norm.split("VALUES")[1]
            novo_id = self.banco.proximo_id
            self.banco.proximo_id += 1
            agora_naive = datetime(2026, 11, 1, 10, 0)
            novo = {
                "id": novo_id,
                "turma_id": turma_id,
                "aluno_id": aluno_id,
                "tipo_recorrencia": "reposicao",
                "dias_semana": None,
                "dia_mes": None,
                "data_inicio": data_ini,
                "data_fim": data_fim,
                "ativo": ativo,
                "created_by": None,
                "updated_by": None,
                "created_at": agora_naive,
                "updated_at": agora_naive,
            }
            self.banco.work_turmas_aluno.append(novo)
            self._resultado_one = copy.deepcopy(novo)
            self.rowcount = 1
            return

        if sql_norm.startswith("UPDATE public.turmas_aluno SET turma_id = %s"):
            turma_destino_id = int(params[0])
            nova_data = params[1]
            nova_data_fim = params[2]
            vinculo_id = int(params[3])
            for v in self.banco.work_turmas_aluno:
                if int(v["id"]) == vinculo_id:
                    v["turma_id"] = turma_destino_id
                    v["tipo_recorrencia"] = "reposicao"
                    v["dias_semana"] = None
                    v["dia_mes"] = None
                    v["data_inicio"] = nova_data
                    v["data_fim"] = nova_data_fim
                    v["updated_by"] = None
                    v["updated_at"] = datetime(2026, 11, 1, 12, 0)
                    self._resultado_one = copy.deepcopy(v)
                    self.rowcount = 1
                    return
            return

        if "FROM public.turmas t LEFT JOIN public.usuarios u ON t.usuario_id = u.id WHERE t.ativo = TRUE AND t.data_inicio <= %s" in sql_norm:
            data_alvo = params[0]
            rows = []
            for t in sorted(self.banco.work_turmas.values(), key=lambda item: (item["horario_inicio"], item["nome"])):
                if not t.get("ativo", True):
                    continue
                if t.get("data_inicio") and t["data_inicio"] > data_alvo:
                    continue
                if t.get("data_fim") and t["data_fim"] < data_alvo:
                    continue
                r = copy.deepcopy(t)
                r.setdefault("professor_nome", t.get("professor_nome", "Camila"))
                rows.append(r)
            self._resultado_all = rows
            self.rowcount = len(rows)
            return

        if "FROM public.turmas_aluno ta INNER JOIN public.alunos al ON ta.aluno_id = al.id WHERE ta.turma_id = ANY(%s)" in sql_norm:
            turma_ids = {int(x) for x in params[0]}
            data_alvo = params[1]
            rows = []
            for v in self.banco.work_turmas_aluno:
                if int(v["turma_id"]) not in turma_ids:
                    continue
                ativo = bool(v.get("ativo", True))
                eh_excecao = (
                    not ativo
                    and (v.get("tipo_recorrencia") or "").lower() == "reposicao"
                    and v.get("data_inicio") == v.get("data_fim")
                )
                if not (ativo or eh_excecao):
                    continue
                if v.get("data_inicio") and v["data_inicio"] > data_alvo:
                    continue
                if v.get("data_fim") and v["data_fim"] < data_alvo:
                    continue
                al = self.banco.work_alunos.get(int(v["aluno_id"]), {})
                r = copy.deepcopy(v)
                r["aluno_nome"] = al.get("nome", f"Aluno {v['aluno_id']}")
                r["email"] = al.get("email", "")
                r["telefone"] = al.get("telefone", "")
                rows.append(r)
            rows.sort(key=lambda item: item["aluno_nome"])
            self._resultado_all = rows
            self.rowcount = len(rows)
            return

        if sql_norm.startswith("SELECT pg_advisory_xact_lock"):
            self._resultado_one = {"pg_advisory_xact_lock": None}
            self.rowcount = 1
            return

        if "FROM public.auditoria WHERE entidade = 'notificacao_reagendamento' AND entidade_id = %s AND titulo = %s AND acao = 'enviado'" in sql_norm:
            entidade_id = int(params[0])
            titulo = str(params[1])
            encontrados = [
                copy.deepcopy(a)
                for a in self.banco.work_auditoria
                if a.get("entidade") == "notificacao_reagendamento"
                and int(a.get("entidade_id")) == entidade_id
                and str(a.get("titulo")) == titulo
                and a.get("acao") == "enviado"
            ]
            self._resultado_one = encontrados[-1] if encontrados else None
            self.rowcount = 1 if self._resultado_one else 0
            return

        if sql_norm.startswith("INSERT INTO public.auditoria"):
            acao, entidade_id, titulo, subtitulo, usuario_id, usuario_nome = (
                params[0],
                int(params[1]),
                str(params[2]),
                params[3],
                int(params[4]) if params[4] is not None else None,
                params[5],
            )
            novo_id = self.banco.proximo_auditoria_id
            self.banco.proximo_auditoria_id += 1
            registro = {
                "id": novo_id,
                "entidade": "notificacao_reagendamento",
                "acao": acao,
                "entidade_id": entidade_id,
                "titulo": titulo,
                "subtitulo": subtitulo,
                "usuario_id": usuario_id,
                "usuario_nome": usuario_nome,
                "criado_em": datetime(2026, 11, 1, 9, 0, tzinfo=obter_fuso_sao_paulo()),
            }
            self.banco.work_auditoria.append(registro)
            self._resultado_one = copy.deepcopy(registro)
            self.rowcount = 1
            return

        if "SELECT ta.id AS turma_aluno_id, ta.turma_id, ta.aluno_id" in sql_norm and "AS datas_notificadas" in sql_norm:
            amanha, hoje = params[0], params[1]
            rows = []
            for ta in self.banco.work_turmas_aluno:
                t = self.banco.work_turmas.get(int(ta["turma_id"]))
                al = self.banco.work_alunos.get(int(ta["aluno_id"]))
                if not t or not al:
                    continue
                if not t.get("ativo", True) or not al.get("ativo", True):
                    continue
                ativo = bool(ta.get("ativo", True))
                eh_excecao = (
                    not ativo
                    and (ta.get("tipo_recorrencia") or "").lower() == "reposicao"
                    and ta.get("data_inicio") == ta.get("data_fim")
                )
                if not (ativo or eh_excecao):
                    continue
                if ta.get("data_inicio") and ta["data_inicio"] > amanha:
                    continue
                if ta.get("data_fim") and ta["data_fim"] < hoje:
                    continue
                datas_notif = [
                    a["titulo"]
                    for a in self.banco.work_auditoria
                    if a.get("entidade") == "notificacao_reagendamento"
                    and a.get("acao") == "enviado"
                    and int(a.get("entidade_id")) == int(ta["id"])
                ]
                rows.append({
                    "turma_aluno_id": int(ta["id"]),
                    "turma_id": int(ta["turma_id"]),
                    "aluno_id": int(ta["aluno_id"]),
                    "tipo_recorrencia": ta.get("tipo_recorrencia"),
                    "dias_semana": copy.deepcopy(ta.get("dias_semana")),
                    "dia_mes": ta.get("dia_mes"),
                    "data_inicio": ta.get("data_inicio"),
                    "data_fim": ta.get("data_fim"),
                    "ativo": ativo,
                    "vinculo_created_at": ta.get("created_at"),
                    "vinculo_updated_at": ta.get("updated_at"),
                    "turma_nome": t["nome"],
                    "usuario_id": t["usuario_id"],
                    "horario_inicio": t["horario_inicio"],
                    "horario_fim": t["horario_fim"],
                    "turma_tipo_recorrencia": t.get("tipo_recorrencia", "semanal"),
                    "turma_dias_semana": copy.deepcopy(t.get("dias_semana")),
                    "turma_dia_mes": t.get("dia_mes"),
                    "turma_data_inicio": t.get("data_inicio"),
                    "turma_data_fim": t.get("data_fim"),
                    "turma_created_at": t.get("created_at"),
                    "aluno_nome": al["nome"],
                    "telefone": al.get("telefone"),
                    "professor_nome": t.get("professor_nome", "Camila"),
                    "datas_notificadas": datas_notif,
                })
            rows.sort(key=lambda r: (r["horario_inicio"], r["turma_aluno_id"]))
            self._resultado_all = rows
            self.rowcount = len(rows)
            return

        raise AssertionError(f"SQL não mapeado no banco de teste stateful: {sql_norm}")

    def fetchone(self):
        return self._resultado_one

    def fetchall(self):
        return self._resultado_all


class _ConexaoStatefulFake:
    def __init__(self, banco):
        self.banco = banco
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def cursor(self):
        return _CursorStatefulFake(self.banco)

    def commit(self):
        self.committed = True
        self.banco.confirmar_transacao()

    def rollback(self):
        self.rolled_back = True
        self.banco.reverter_transacao()

    def close(self):
        self.closed = True


class _BancoStatefulFake:
    def __init__(self, turmas, alunos, turmas_aluno):
        self.turmas = {int(t["id"]): copy.deepcopy(t) for t in turmas}
        self.alunos = {int(a["id"]): copy.deepcopy(a) for a in alunos}
        self.turmas_aluno = [copy.deepcopy(v) for v in turmas_aluno]
        self.auditoria = []
        self.proximo_id = max((int(v["id"]) for v in self.turmas_aluno), default=100) + 1
        self.proximo_auditoria_id = 1
        self._iniciar_copia_trabalho()

    def _iniciar_copia_trabalho(self):
        self.work_turmas = copy.deepcopy(self.turmas)
        self.work_alunos = copy.deepcopy(self.alunos)
        self.work_turmas_aluno = copy.deepcopy(self.turmas_aluno)
        self.work_auditoria = copy.deepcopy(self.auditoria)

    def nova_conexao(self):
        self._iniciar_copia_trabalho()
        return _ConexaoStatefulFake(self)

    def confirmar_transacao(self):
        self.turmas = copy.deepcopy(self.work_turmas)
        self.alunos = copy.deepcopy(self.work_alunos)
        self.turmas_aluno = copy.deepcopy(self.work_turmas_aluno)
        self.auditoria = copy.deepcopy(self.work_auditoria)

    def reverter_transacao(self):
        self._iniciar_copia_trabalho()


class ReagendamentoTest(unittest.TestCase):
    def setUp(self):
        self.fuso = obter_fuso_sao_paulo()
        self.secret_patch = patch.dict(
            os.environ,
            {
                "REAGENDAMENTO_SECRET_KEY": "segredo-exclusivo-reagendamento-teste",
                "REAGENDAMENTO_FRONTEND_URL": "https://fluire.app",
                "N8N_API_KEY": "chave-n8n-teste",
            },
        )
        self.secret_patch.start()
        self.addCleanup(self.secret_patch.stop)

        self.app = Flask(__name__)
        self.app.config.from_object(Config)
        self.app.config["TESTING"] = True
        self.app.config["REAGENDAMENTO_SECRET_KEY"] = "segredo-exclusivo-reagendamento-teste"
        self.app.config["REAGENDAMENTO_FRONTEND_URL"] = "https://fluire.app"
        init_limiter(self.app)
        limiter.reset()
        self.app.register_blueprint(reagendamento_bp)

        @self.app.errorhandler(429)
        def ratelimit_handler(_e):
            return jsonify({"erro": "Muitas requisições. Tente novamente em alguns minutos."}), 429

        self.client = self.app.test_client()

        self.agora_valido = datetime(2026, 11, 1, 10, 0, tzinfo=self.fuso)
        self.data_original = date(2026, 11, 2)
        self.horario_original = time(9, 0)
        self.expira_em = TokenReagendamentoService.calcular_expiracao(
            self.data_original,
            self.horario_original,
        )
        with self.app.app_context():
            self.token_valido = TokenReagendamentoService.gerar_token(
                aluno_id=10,
                turma_aluno_id=42,
                expira_em=self.expira_em,
            )

    def tearDown(self):
        limiter.reset()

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

    def _criar_cenario_stateful(self, ocupantes_destino=3):
        turmas = [
            {
                "id": 1,
                "nome": "Pilates 09h Seg/Qui",
                "usuario_id": 2,
                "professor_nome": "Camila",
                "horario_inicio": time(9, 0),
                "horario_fim": time(10, 0),
                "tipo_recorrencia": "semanal",
                "dias_semana": [0, 3],
                "dia_mes": None,
                "data_inicio": date(2026, 10, 1),
                "data_fim": None,
                "capacidade_maxima": 5,
                "ativo": True,
                "created_at": datetime(2026, 10, 1, 8, 0),
                "updated_at": datetime(2026, 10, 1, 8, 0),
            },
            {
                "id": 2,
                "nome": "Pilates 15h Terça",
                "usuario_id": 3,
                "professor_nome": "Renato",
                "horario_inicio": time(15, 0),
                "horario_fim": time(16, 0),
                "tipo_recorrencia": "semanal",
                "dias_semana": [1],
                "dia_mes": None,
                "data_inicio": date(2026, 10, 1),
                "data_fim": None,
                "capacidade_maxima": 5,
                "ativo": True,
                "created_at": datetime(2026, 10, 1, 8, 0),
                "updated_at": datetime(2026, 10, 1, 8, 0),
            },
            {
                "id": 3,
                "nome": "Pilates 11h Quarta",
                "usuario_id": 2,
                "professor_nome": "Camila",
                "horario_inicio": time(11, 0),
                "horario_fim": time(12, 0),
                "tipo_recorrencia": "semanal",
                "dias_semana": [2],
                "dia_mes": None,
                "data_inicio": date(2026, 10, 1),
                "data_fim": None,
                "capacidade_maxima": 5,
                "ativo": True,
                "created_at": datetime(2026, 10, 1, 8, 0),
                "updated_at": datetime(2026, 10, 1, 8, 0),
            },
            {
                "id": 4,
                "nome": "Pilates 17h Sexta",
                "usuario_id": 3,
                "professor_nome": "Renato",
                "horario_inicio": time(17, 0),
                "horario_fim": time(18, 0),
                "tipo_recorrencia": "semanal",
                "dias_semana": [4],
                "dia_mes": None,
                "data_inicio": date(2026, 10, 1),
                "data_fim": None,
                "capacidade_maxima": 5,
                "ativo": True,
                "created_at": datetime(2026, 10, 1, 8, 0),
                "updated_at": datetime(2026, 10, 1, 8, 0),
            },
        ]

        alunos = [
            {"id": 10, "nome": "Mariana Silva", "email": "mariana@fluire.com", "telefone": "(87) 99999-1234", "ativo": True},
            {"id": 11, "nome": "Carlos Souza", "email": "carlos@fluire.com", "telefone": "(87) 99999-0001", "ativo": True},
            {"id": 12, "nome": "Beatriz Lima", "email": "beatriz@fluire.com", "telefone": "(87) 99999-0002", "ativo": True},
            {"id": 13, "nome": "Fernanda Alves", "email": "fernanda@fluire.com", "telefone": "(87) 99999-0003", "ativo": True},
            {"id": 14, "nome": "Lucas Mendes", "email": "lucas@fluire.com", "telefone": "(87) 99999-0004", "ativo": True},
            {"id": 21, "nome": "Aluno Terça 1", "email": "t1@fluire.com", "telefone": "(87) 98888-0001", "ativo": True},
            {"id": 22, "nome": "Aluno Terça 2", "email": "t2@fluire.com", "telefone": "(87) 98888-0002", "ativo": True},
            {"id": 23, "nome": "Aluno Terça 3", "email": "t3@fluire.com", "telefone": "(87) 98888-0003", "ativo": True},
            {"id": 24, "nome": "Aluno Terça 4", "email": "t4@fluire.com", "telefone": "(87) 98888-0004", "ativo": True},
            {"id": 25, "nome": "Aluno Terça 5", "email": "t5@fluire.com", "telefone": "(87) 98888-0005", "ativo": True},
            {"id": 99, "nome": "Novo Aluno Vaga Liberada", "email": "novo@fluire.com", "telefone": "(87) 97777-0099", "ativo": True},
        ]

        turmas_aluno = [
            {
                "id": 42,
                "turma_id": 1,
                "aluno_id": 10,
                "tipo_recorrencia": "semanal",
                "dias_semana": [0, 3],
                "dia_mes": None,
                "data_inicio": date(2026, 10, 1),
                "data_fim": None,
                "ativo": True,
                "created_by": 1,
                "updated_by": 1,
                "created_at": datetime(2026, 10, 1, 10, 0),
                "updated_at": datetime(2026, 10, 1, 10, 0),
            },
            {
                "id": 43,
                "turma_id": 1,
                "aluno_id": 11,
                "tipo_recorrencia": "semanal",
                "dias_semana": [0, 3],
                "dia_mes": None,
                "data_inicio": date(2026, 10, 1),
                "data_fim": None,
                "ativo": True,
                "created_by": 1,
                "updated_by": 1,
                "created_at": datetime(2026, 10, 1, 10, 0),
                "updated_at": datetime(2026, 10, 1, 10, 0),
            },
            {
                "id": 44,
                "turma_id": 1,
                "aluno_id": 12,
                "tipo_recorrencia": "semanal",
                "dias_semana": [0, 3],
                "dia_mes": None,
                "data_inicio": date(2026, 10, 1),
                "data_fim": None,
                "ativo": True,
                "created_by": 1,
                "updated_by": 1,
                "created_at": datetime(2026, 10, 1, 10, 0),
                "updated_at": datetime(2026, 10, 1, 10, 0),
            },
            {
                "id": 45,
                "turma_id": 1,
                "aluno_id": 13,
                "tipo_recorrencia": "semanal",
                "dias_semana": [0, 3],
                "dia_mes": None,
                "data_inicio": date(2026, 10, 1),
                "data_fim": None,
                "ativo": True,
                "created_by": 1,
                "updated_by": 1,
                "created_at": datetime(2026, 10, 1, 10, 0),
                "updated_at": datetime(2026, 10, 1, 10, 0),
            },
            {
                "id": 46,
                "turma_id": 1,
                "aluno_id": 14,
                "tipo_recorrencia": "semanal",
                "dias_semana": [0, 3],
                "dia_mes": None,
                "data_inicio": date(2026, 10, 1),
                "data_fim": None,
                "ativo": True,
                "created_by": 1,
                "updated_by": 1,
                "created_at": datetime(2026, 10, 1, 10, 0),
                "updated_at": datetime(2026, 10, 1, 10, 0),
            },
        ]

        for idx in range(ocupantes_destino):
            turmas_aluno.append(
                {
                    "id": 60 + idx,
                    "turma_id": 2,
                    "aluno_id": 21 + idx,
                    "tipo_recorrencia": "semanal",
                    "dias_semana": [1],
                    "dia_mes": None,
                    "data_inicio": date(2026, 10, 1),
                    "data_fim": None,
                    "ativo": True,
                    "created_by": 1,
                    "updated_by": 1,
                    "created_at": datetime(2026, 10, 1, 10, 0),
                    "updated_at": datetime(2026, 10, 1, 10, 0),
                }
            )

        return _BancoStatefulFake(turmas, alunos, turmas_aluno)

    def test_1_2_3_6_7_10_reagendar_ocorrencia_semanal_preserva_demais_sessoes_e_atualiza_vagas(self):
        banco = self._criar_cenario_stateful(ocupantes_destino=4)

        with patch("models.turmas_aluno_model.get_connection", side_effect=banco.nova_conexao), \
             patch("models.turmas_aluno_model.agora_sao_paulo", return_value=self.agora_valido), \
             patch("services.token_reagendamento_service.agora_sao_paulo", return_value=self.agora_valido), \
             patch("controllers.reagendamento_controller._notificar_confirmacao_n8n", return_value=True):

            agenda_segunda_antes = TurmasAlunoModel.resolver_agenda_por_data(date(2026, 11, 2))
            self.assertEqual(agenda_segunda_antes[0]["vagas_ocupadas"], 5)
            self.assertEqual(agenda_segunda_antes[0]["vagas_disponiveis"], 0)
            self.assertTrue(agenda_segunda_antes[0]["lotada"])

            agenda_terca_antes = TurmasAlunoModel.resolver_agenda_por_data(date(2026, 11, 3))
            self.assertEqual(agenda_terca_antes[0]["vagas_ocupadas"], 4)
            self.assertEqual(agenda_terca_antes[0]["vagas_disponiveis"], 1)

            resp = self.client.post(
                f"/reagendamentos/{self.token_valido}/confirmar",
                json={"turma_id": 2, "data": "2026-11-03"},
            )
            self.assertEqual(resp.status_code, 200)
            dados_resp = resp.get_json()
            self.assertEqual(dados_resp["aulaAnterior"]["data"], "2026-11-02")
            self.assertEqual(dados_resp["aulaAnterior"]["turmaId"], 1)
            self.assertEqual(dados_resp["novaAula"]["data"], "2026-11-03")
            self.assertEqual(dados_resp["novaAula"]["turmaId"], 2)

            agenda_segunda_depois = TurmasAlunoModel.resolver_agenda_por_data(date(2026, 11, 2))
            turma_segunda = agenda_segunda_depois[0]
            ids_alunos_segunda = [a["aluno_id"] for a in turma_segunda["alunos"]]
            self.assertNotIn(10, ids_alunos_segunda)
            self.assertCountEqual(ids_alunos_segunda, [11, 12, 13, 14])
            self.assertEqual(turma_segunda["vagas_ocupadas"], 4)
            self.assertEqual(turma_segunda["vagas_disponiveis"], 1)
            self.assertFalse(turma_segunda["lotada"])

            agenda_terca_depois = TurmasAlunoModel.resolver_agenda_por_data(date(2026, 11, 3))
            turma_terca = agenda_terca_depois[0]
            ids_alunos_terca = [a["aluno_id"] for a in turma_terca["alunos"]]
            self.assertIn(10, ids_alunos_terca)
            self.assertCountEqual(ids_alunos_terca, [10, 21, 22, 23, 24])
            self.assertEqual(turma_terca["vagas_ocupadas"], 5)
            self.assertEqual(turma_terca["vagas_disponiveis"], 0)
            self.assertTrue(turma_terca["lotada"])

            agenda_quinta_mesma_semana = TurmasAlunoModel.resolver_agenda_por_data(date(2026, 11, 5))
            ids_quinta = [a["aluno_id"] for a in agenda_quinta_mesma_semana[0]["alunos"]]
            self.assertIn(10, ids_quinta)
            self.assertCountEqual(ids_quinta, [10, 11, 12, 13, 14])
            self.assertEqual(agenda_quinta_mesma_semana[0]["vagas_ocupadas"], 5)

            agenda_proxima_segunda = TurmasAlunoModel.resolver_agenda_por_data(date(2026, 11, 9))
            ids_prox_segunda = [a["aluno_id"] for a in agenda_proxima_segunda[0]["alunos"]]
            self.assertIn(10, ids_prox_segunda)
            self.assertCountEqual(ids_prox_segunda, [10, 11, 12, 13, 14])
            self.assertEqual(agenda_proxima_segunda[0]["vagas_ocupadas"], 5)

            agenda_proxima_quinta = TurmasAlunoModel.resolver_agenda_por_data(date(2026, 11, 12))
            ids_prox_quinta = [a["aluno_id"] for a in agenda_proxima_quinta[0]["alunos"]]
            self.assertIn(10, ids_prox_quinta)
            self.assertCountEqual(ids_prox_quinta, [10, 11, 12, 13, 14])

            agenda_terca_semana_seguinte = TurmasAlunoModel.resolver_agenda_por_data(date(2026, 11, 10))
            ids_terca_seguinte = [a["aluno_id"] for a in agenda_terca_semana_seguinte[0]["alunos"]]
            self.assertNotIn(10, ids_terca_seguinte)
            self.assertEqual(agenda_terca_semana_seguinte[0]["vagas_ocupadas"], 4)

    def test_4_5_reagendar_reposicao_e_reagendar_novamente_reposicao_anterior(self):
        banco = self._criar_cenario_stateful(ocupantes_destino=2)

        with patch("models.turmas_aluno_model.get_connection", side_effect=banco.nova_conexao), \
             patch("models.turmas_aluno_model.agora_sao_paulo", return_value=self.agora_valido), \
             patch("services.token_reagendamento_service.agora_sao_paulo", return_value=self.agora_valido), \
             patch("controllers.reagendamento_controller._notificar_confirmacao_n8n", return_value=True):

            r1 = self.client.post(
                f"/reagendamentos/{self.token_valido}/confirmar",
                json={"turma_id": 2, "data": "2026-11-03"},
            )
            self.assertEqual(r1.status_code, 200)
            reposicao_id = r1.get_json()["novaAula"]["turmaAlunoId"]

            expira_terca = TokenReagendamentoService.calcular_expiracao(date(2026, 11, 3), time(15, 0))
            with self.app.app_context():
                token_reposicao_1 = TokenReagendamentoService.gerar_token(
                    aluno_id=10,
                    turma_aluno_id=reposicao_id,
                    expira_em=expira_terca,
                )

            r2 = self.client.post(
                f"/reagendamentos/{token_reposicao_1}/confirmar",
                json={"turma_id": 3, "data": "2026-11-04"},
            )
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r2.get_json()["novaAula"]["turmaId"], 3)
            self.assertEqual(r2.get_json()["novaAula"]["data"], "2026-11-04")

            agenda_terca = TurmasAlunoModel.resolver_agenda_por_data(date(2026, 11, 3))
            self.assertNotIn(10, [a["aluno_id"] for a in agenda_terca[0]["alunos"]])
            self.assertEqual(agenda_terca[0]["vagas_ocupadas"], 2)

            agenda_quarta = TurmasAlunoModel.resolver_agenda_por_data(date(2026, 11, 4))
            self.assertIn(10, [a["aluno_id"] for a in agenda_quarta[0]["alunos"]])
            self.assertEqual(agenda_quarta[0]["vagas_ocupadas"], 1)

            expira_quarta = TokenReagendamentoService.calcular_expiracao(date(2026, 11, 4), time(11, 0))
            with self.app.app_context():
                token_reposicao_2 = TokenReagendamentoService.gerar_token(
                    aluno_id=10,
                    turma_aluno_id=reposicao_id,
                    expira_em=expira_quarta,
                )

            r3 = self.client.post(
                f"/reagendamentos/{token_reposicao_2}/confirmar",
                json={"turma_id": 4, "data": "2026-11-06"},
            )
            self.assertEqual(r3.status_code, 200)
            self.assertEqual(r3.get_json()["novaAula"]["turmaId"], 4)
            self.assertEqual(r3.get_json()["novaAula"]["data"], "2026-11-06")

            agenda_quarta_depois = TurmasAlunoModel.resolver_agenda_por_data(date(2026, 11, 4))
            self.assertNotIn(10, [a["aluno_id"] for a in agenda_quarta_depois[0]["alunos"]])
            self.assertEqual(agenda_quarta_depois[0]["vagas_ocupadas"], 0)

            agenda_sexta = TurmasAlunoModel.resolver_agenda_por_data(date(2026, 11, 6))
            self.assertIn(10, [a["aluno_id"] for a in agenda_sexta[0]["alunos"]])
            self.assertEqual(agenda_sexta[0]["vagas_ocupadas"], 1)

            agenda_segunda_original = TurmasAlunoModel.resolver_agenda_por_data(date(2026, 11, 2))
            self.assertNotIn(10, [a["aluno_id"] for a in agenda_segunda_original[0]["alunos"]])
            self.assertEqual(agenda_segunda_original[0]["vagas_ocupadas"], 4)

            agenda_quinta_fixa = TurmasAlunoModel.resolver_agenda_por_data(date(2026, 11, 5))
            self.assertIn(10, [a["aluno_id"] for a in agenda_quinta_fixa[0]["alunos"]])

    def test_8_bloqueio_quando_turma_destino_ja_possui_5_alunos_preservando_original(self):
        banco = self._criar_cenario_stateful(ocupantes_destino=5)

        with patch("models.turmas_aluno_model.get_connection", side_effect=banco.nova_conexao), \
             patch("models.turmas_aluno_model.agora_sao_paulo", return_value=self.agora_valido), \
             patch("services.token_reagendamento_service.agora_sao_paulo", return_value=self.agora_valido):

            resp = self.client.post(
                f"/reagendamentos/{self.token_valido}/confirmar",
                json={"turma_id": 2, "data": "2026-11-03"},
            )
            self.assertEqual(resp.status_code, 409)
            self.assertIn("5 alunos", resp.get_json()["erro"])

            agenda_segunda = TurmasAlunoModel.resolver_agenda_por_data(date(2026, 11, 2))
            self.assertIn(10, [a["aluno_id"] for a in agenda_segunda[0]["alunos"]])
            self.assertEqual(agenda_segunda[0]["vagas_ocupadas"], 5)

            agenda_terca = TurmasAlunoModel.resolver_agenda_por_data(date(2026, 11, 3))
            self.assertNotIn(10, [a["aluno_id"] for a in agenda_terca[0]["alunos"]])
            self.assertEqual(agenda_terca[0]["vagas_ocupadas"], 5)

    def test_9_11_bloqueio_duas_confirmacoes_para_mesma_ocorrencia_e_link_ja_utilizado(self):
        banco = self._criar_cenario_stateful(ocupantes_destino=3)

        with patch("models.turmas_aluno_model.get_connection", side_effect=banco.nova_conexao), \
             patch("models.turmas_aluno_model.agora_sao_paulo", return_value=self.agora_valido), \
             patch("services.token_reagendamento_service.agora_sao_paulo", return_value=self.agora_valido), \
             patch("controllers.reagendamento_controller._notificar_confirmacao_n8n", return_value=True):

            r1 = self.client.post(
                f"/reagendamentos/{self.token_valido}/confirmar",
                json={"turma_id": 2, "data": "2026-11-03"},
            )
            self.assertEqual(r1.status_code, 200)

            r2 = self.client.post(
                f"/reagendamentos/{self.token_valido}/confirmar",
                json={"turma_id": 3, "data": "2026-11-04"},
            )
            self.assertEqual(r2.status_code, 409)
            self.assertIn("já foi realizado", r2.get_json()["erro"])

            r_get = self.client.get(f"/reagendamentos/{self.token_valido}")
            self.assertEqual(r_get.status_code, 409)
            self.assertIn("já foi realizado", r_get.get_json()["erro"])

            agenda_terca = TurmasAlunoModel.resolver_agenda_por_data(date(2026, 11, 3))
            self.assertIn(10, [a["aluno_id"] for a in agenda_terca[0]["alunos"]])
            agenda_quarta = TurmasAlunoModel.resolver_agenda_por_data(date(2026, 11, 4))
            self.assertNotIn(10, [a["aluno_id"] for a in agenda_quarta[0]["alunos"]])

    def test_vaga_liberada_na_origem_permite_outro_aluno_ocupar_aquela_data(self):
        banco = self._criar_cenario_stateful(ocupantes_destino=2)
        banco.turmas_aluno.append(
            {
                "id": 90,
                "turma_id": 2,
                "aluno_id": 99,
                "tipo_recorrencia": "pontual",
                "dias_semana": None,
                "dia_mes": None,
                "data_inicio": date(2026, 11, 3),
                "data_fim": date(2026, 11, 3),
                "ativo": True,
                "created_by": 1,
                "updated_by": 1,
                "created_at": datetime(2026, 10, 20, 10, 0),
                "updated_at": datetime(2026, 10, 20, 10, 0),
            }
        )

        with patch("models.turmas_aluno_model.get_connection", side_effect=banco.nova_conexao), \
             patch("models.turmas_aluno_model.agora_sao_paulo", return_value=self.agora_valido), \
             patch("services.token_reagendamento_service.agora_sao_paulo", return_value=self.agora_valido), \
             patch("controllers.reagendamento_controller._notificar_confirmacao_n8n", return_value=True):

            r1 = self.client.post(
                f"/reagendamentos/{self.token_valido}/confirmar",
                json={"turma_id": 3, "data": "2026-11-04"},
            )
            self.assertEqual(r1.status_code, 200)

            expira_99 = TokenReagendamentoService.calcular_expiracao(date(2026, 11, 3), time(15, 0))
            with self.app.app_context():
                token_aluno_99 = TokenReagendamentoService.gerar_token(
                    aluno_id=99,
                    turma_aluno_id=90,
                    expira_em=expira_99,
                )

            r2 = self.client.post(
                f"/reagendamentos/{token_aluno_99}/confirmar",
                json={"turma_id": 1, "data": "2026-11-02"},
            )
            self.assertEqual(r2.status_code, 200)

            agenda_segunda = TurmasAlunoModel.resolver_agenda_por_data(date(2026, 11, 2))
            ids_segunda = [a["aluno_id"] for a in agenda_segunda[0]["alunos"]]
            self.assertCountEqual(ids_segunda, [11, 12, 13, 14, 99])
            self.assertEqual(agenda_segunda[0]["vagas_ocupadas"], 5)

    def test_11_tokens_expirados_adulterados_ou_horario_banco_antecipado(self):
        banco = self._criar_cenario_stateful(ocupantes_destino=2)

        with self.app.app_context():
            no_limite_2h = datetime(2026, 11, 2, 7, 0, tzinfo=self.fuso)
            self.assertIsNone(
                TokenReagendamentoService.validar_token(self.token_valido, agora=no_limite_2h)
            )
            self.assertIsNone(
                TokenReagendamentoService.validar_token(self.token_valido[:-4] + "XXXX", agora=self.agora_valido)
            )
            self.assertIsNone(
                TokenReagendamentoService.validar_token("invalido.assinatura", agora=self.agora_valido)
            )

        banco.turmas[1]["horario_inicio"] = time(8, 0)
        banco.turmas[1]["horario_fim"] = time(9, 0)
        banco.turmas[1]["updated_at"] = datetime(2026, 11, 1, 18, 0)
        agora_0630 = datetime(2026, 11, 2, 6, 30, tzinfo=self.fuso)

        with patch("models.turmas_aluno_model.get_connection", side_effect=banco.nova_conexao), \
             patch("models.turmas_aluno_model.agora_sao_paulo", return_value=agora_0630), \
             patch("services.token_reagendamento_service.agora_sao_paulo", return_value=agora_0630):
            resp = self.client.get(f"/reagendamentos/{self.token_valido}")
            self.assertEqual(resp.status_code, 409)
            self.assertIn("2 horas", resp.get_json()["erro"])

    def test_acesso_repetido_ao_link_nao_consome_token_e_nao_expoe_dados_pessoais(self):
        banco = self._criar_cenario_stateful(ocupantes_destino=3)

        with patch("models.turmas_aluno_model.get_connection", side_effect=banco.nova_conexao), \
             patch("models.turmas_aluno_model.agora_sao_paulo", return_value=self.agora_valido), \
             patch("services.token_reagendamento_service.agora_sao_paulo", return_value=self.agora_valido):

            r1 = self.client.get(f"/reagendamentos/{self.token_valido}")
            r2 = self.client.get(f"/reagendamentos/{self.token_valido}")
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r2.status_code, 200)

            body = r2.get_json()
            self.assertEqual(body["aluno"]["nome"], "Mariana Silva")
            self.assertNotIn("telefone", body["aluno"])
            self.assertEqual(len(body["datas"]), 7)
            for opcao in body["aulas"]:
                self.assertNotIn("alunos", opcao)
                self.assertNotIn("98888", str(opcao))
                self.assertEqual(opcao["capacidadeMaxima"], 5)

    def test_rate_limiting_bloqueia_excesso_confirmacoes(self):
        for _ in range(5):
            res = self.client.post("/reagendamentos/token-invalido/confirmar", json={})
            self.assertEqual(res.status_code, 410)
        bloqueado = self.client.post("/reagendamentos/token-invalido/confirmar", json={})
        self.assertEqual(bloqueado.status_code, 429)

    @patch("models.turmas_aluno_model.get_connection")
    def test_consulta_n8n_idempotente_ignora_ocorrencia_recorrente_ja_reagendada(self, mock_conn):
        registros_db = [
            {
                "turma_aluno_id": 42,
                "turma_id": 1,
                "aluno_id": 10,
                "tipo_recorrencia": "semanal",
                "dias_semana": [0, 3],
                "dia_mes": None,
                "data_inicio": date(2026, 10, 1),
                "data_fim": None,
                "ativo": True,
                "vinculo_created_at": datetime(2026, 10, 1, 10, 0),
                "vinculo_updated_at": datetime(2026, 10, 1, 10, 0),
                "turma_nome": "Pilates 09h",
                "usuario_id": 2,
                "horario_inicio": time(9, 0),
                "horario_fim": time(10, 0),
                "turma_tipo_recorrencia": "semanal",
                "turma_dias_semana": [0, 3],
                "turma_dia_mes": None,
                "turma_data_inicio": date(2026, 10, 1),
                "turma_data_fim": None,
                "turma_created_at": datetime(2026, 10, 1, 10, 0),
                "aluno_nome": "Mariana Silva",
                "telefone": "(87) 99999-1234",
                "professor_nome": "Camila",
            },
            {
                "turma_aluno_id": 105,
                "turma_id": 1,
                "aluno_id": 10,
                "tipo_recorrencia": "reposicao",
                "dias_semana": None,
                "dia_mes": None,
                "data_inicio": date(2026, 11, 2),
                "data_fim": date(2026, 11, 2),
                "ativo": False,
                "vinculo_created_at": datetime(2026, 11, 1, 8, 30),
                "vinculo_updated_at": datetime(2026, 11, 1, 8, 30),
                "turma_nome": "Pilates 09h",
                "usuario_id": 2,
                "horario_inicio": time(9, 0),
                "horario_fim": time(10, 0),
                "turma_tipo_recorrencia": "semanal",
                "turma_dias_semana": [0, 3],
                "turma_dia_mes": None,
                "turma_data_inicio": date(2026, 10, 1),
                "turma_data_fim": None,
                "turma_created_at": datetime(2026, 10, 1, 10, 0),
                "aluno_nome": "Mariana Silva",
                "telefone": "(87) 99999-1234",
                "professor_nome": "Camila",
            },
        ]

        conn1, _ = self._mock_db(fetchall_side_effect=[registros_db])
        mock_conn.return_value = conn1

        headers = {"X-N8N-API-KEY": "chave-n8n-teste"}
        r = self.client.get(
            "/automacoes/reagendamentos?data_hora=2026-11-01T09:00:00-03:00&janela_minutos=5",
            headers=headers,
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["total"], 0)

    def test_notificacao_n8n_autenticacao_obrigatoria(self):
        payload = {"turma_aluno_id": 42, "data": "2026-11-02"}
        r_sem_chave_envio = self.client.post("/automacoes/reagendamentos/enviado", json=payload)
        self.assertEqual(r_sem_chave_envio.status_code, 401)

        r_sem_chave_falha = self.client.post("/automacoes/reagendamentos/falha", json=payload)
        self.assertEqual(r_sem_chave_falha.status_code, 401)

        r_chave_invalida = self.client.post(
            "/automacoes/reagendamentos/enviado",
            json=payload,
            headers={"X-N8N-API-KEY": "errada"},
        )
        self.assertEqual(r_chave_invalida.status_code, 401)

    def test_notificacao_n8n_sucesso_impede_reenvio_mesma_ocorrencia_preservando_outras(self):
        banco = self._criar_cenario_stateful(ocupantes_destino=2)
        headers = {"X-N8N-API-KEY": "chave-n8n-teste"}

        with patch("models.turmas_aluno_model.get_connection", side_effect=banco.nova_conexao), \
             patch("models.turmas_aluno_model.agora_sao_paulo", return_value=self.agora_valido), \
             patch("services.token_reagendamento_service.agora_sao_paulo", return_value=self.agora_valido):

            r_lista_1 = self.client.get(
                "/automacoes/reagendamentos?data_hora=2026-11-01T09:02:00-03:00&janela_minutos=5",
                headers=headers,
            )
            self.assertEqual(r_lista_1.status_code, 200)
            agendamentos_1 = r_lista_1.get_json()["agendamentos"]
            ids_elegiveis_1 = [a["turma_aluno_id"] for a in agendamentos_1]
            self.assertIn(42, ids_elegiveis_1)
            self.assertIn(43, ids_elegiveis_1)

            r_envio = self.client.post(
                "/automacoes/reagendamentos/enviado",
                headers=headers,
                json={
                    "turma_aluno_id": 42,
                    "aluno_id": 10,
                    "data": "2026-11-02",
                    "message_id": "MSG-WPP-001",
                    "execution_id": "exec-n8n-100",
                },
            )
            self.assertEqual(r_envio.status_code, 201)
            dados_envio = r_envio.get_json()
            self.assertTrue(dados_envio["registrado"])
            self.assertEqual(dados_envio["status"], "enviado")
            self.assertEqual(dados_envio["turma_aluno_id"], 42)
            self.assertEqual(dados_envio["data"], "2026-11-02")
            self.assertEqual(dados_envio["message_id"], "MSG-WPP-001")

            r_duplicado = self.client.post(
                "/automacoes/reagendamentos/enviado",
                headers=headers,
                json={
                    "turma_aluno_id": 42,
                    "data": "2026-11-02",
                    "message_id": "MSG-WPP-002",
                },
            )
            self.assertEqual(r_duplicado.status_code, 409)
            self.assertIn("já foi enviada", r_duplicado.get_json()["erro"])

            r_lista_2 = self.client.get(
                "/automacoes/reagendamentos?data_hora=2026-11-01T09:03:00-03:00&janela_minutos=5",
                headers=headers,
            )
            self.assertEqual(r_lista_2.status_code, 200)
            ids_elegiveis_2 = [a["turma_aluno_id"] for a in r_lista_2.get_json()["agendamentos"]]
            self.assertNotIn(42, ids_elegiveis_2)
            self.assertIn(43, ids_elegiveis_2)

            r_quinta_lista = self.client.get(
                "/automacoes/reagendamentos?data_hora=2026-11-04T09:02:00-03:00&janela_minutos=5",
                headers=headers,
            )
            self.assertEqual(r_quinta_lista.status_code, 200)
            ids_quinta = [a["turma_aluno_id"] for a in r_quinta_lista.get_json()["agendamentos"]]
            self.assertIn(42, ids_quinta)

            r_envio_quinta = self.client.post(
                "/automacoes/reagendamentos/enviado",
                headers=headers,
                json={
                    "turma_aluno_id": 42,
                    "data": "2026-11-05",
                    "message_id": "MSG-WPP-QUINTA",
                },
            )
            self.assertEqual(r_envio_quinta.status_code, 201)

    def test_notificacao_n8n_falha_permite_nova_tentativa_ate_sucesso(self):
        banco = self._criar_cenario_stateful(ocupantes_destino=2)
        headers = {"X-N8N-API-KEY": "chave-n8n-teste"}

        with patch("models.turmas_aluno_model.get_connection", side_effect=banco.nova_conexao), \
             patch("models.turmas_aluno_model.agora_sao_paulo", return_value=self.agora_valido), \
             patch("services.token_reagendamento_service.agora_sao_paulo", return_value=self.agora_valido):

            r_falha = self.client.post(
                "/automacoes/reagendamentos/falha",
                headers=headers,
                json={
                    "turma_aluno_id": 42,
                    "data": "2026-11-02",
                    "erro": "Timeout na API do WhatsApp",
                    "execution_id": "exec-falha-1",
                },
            )
            self.assertEqual(r_falha.status_code, 201)
            dados_falha = r_falha.get_json()
            self.assertTrue(dados_falha["registrado"])
            self.assertEqual(dados_falha["status"], "falha")
            self.assertEqual(dados_falha["erro"], "Timeout na API do WhatsApp")

            r_lista = self.client.get(
                "/automacoes/reagendamentos?data_hora=2026-11-01T09:02:00-03:00&janela_minutos=5",
                headers=headers,
            )
            ids_elegiveis = [a["turma_aluno_id"] for a in r_lista.get_json()["agendamentos"]]
            self.assertIn(42, ids_elegiveis)

            r_sucesso = self.client.post(
                "/automacoes/reagendamentos/enviado",
                headers=headers,
                json={
                    "turma_aluno_id": 42,
                    "data": "2026-11-02",
                    "message_id": "MSG-RETRY-OK",
                },
            )
            self.assertEqual(r_sucesso.status_code, 201)

            r_falha_apos_sucesso = self.client.post(
                "/automacoes/reagendamentos/falha",
                headers=headers,
                json={
                    "turma_aluno_id": 42,
                    "data": "2026-11-02",
                    "erro": "Erro tardio",
                },
            )
            self.assertEqual(r_falha_apos_sucesso.status_code, 409)

    def test_notificacao_n8n_validacoes_payload_e_token(self):
        banco = self._criar_cenario_stateful(ocupantes_destino=2)
        headers = {"X-N8N-API-KEY": "chave-n8n-teste"}

        with patch("models.turmas_aluno_model.get_connection", side_effect=banco.nova_conexao), \
             patch("models.turmas_aluno_model.agora_sao_paulo", return_value=self.agora_valido), \
             patch("services.token_reagendamento_service.agora_sao_paulo", return_value=self.agora_valido), \
             patch("controllers.reagendamento_controller.agora_sao_paulo", return_value=self.agora_valido):

            r_por_token = self.client.post(
                "/automacoes/reagendamentos/enviado",
                headers=headers,
                json={"token": self.token_valido, "message_id": "MSG-TOKEN-1"},
            )
            self.assertEqual(r_por_token.status_code, 201)
            self.assertEqual(r_por_token.get_json()["turma_aluno_id"], 42)
            self.assertEqual(r_por_token.get_json()["data"], "2026-11-02")

            r_inexistente = self.client.post(
                "/automacoes/reagendamentos/enviado",
                headers=headers,
                json={"turma_aluno_id": 9999, "data": "2026-11-02"},
            )
            self.assertEqual(r_inexistente.status_code, 404)

            r_dia_sem_aula = self.client.post(
                "/automacoes/reagendamentos/enviado",
                headers=headers,
                json={"turma_aluno_id": 42, "data": "2026-11-03"},
            )
            self.assertEqual(r_dia_sem_aula.status_code, 400)

    def test_notificacao_n8n_bloqueia_quando_ocorrencia_ja_foi_reagendada(self):
        banco = self._criar_cenario_stateful(ocupantes_destino=2)
        headers = {"X-N8N-API-KEY": "chave-n8n-teste"}

        with patch("models.turmas_aluno_model.get_connection", side_effect=banco.nova_conexao), \
             patch("models.turmas_aluno_model.agora_sao_paulo", return_value=self.agora_valido), \
             patch("services.token_reagendamento_service.agora_sao_paulo", return_value=self.agora_valido), \
             patch("controllers.reagendamento_controller._notificar_confirmacao_n8n", return_value=True):

            r_confirmar = self.client.post(
                f"/reagendamentos/{self.token_valido}/confirmar",
                json={"turma_id": 2, "data": "2026-11-03"},
            )
            self.assertEqual(r_confirmar.status_code, 200)
            reposicao_id = r_confirmar.get_json()["novaAula"]["turmaAlunoId"]

            r_notif_recorrente_reagendada = self.client.post(
                "/automacoes/reagendamentos/enviado",
                headers=headers,
                json={
                    "turma_aluno_id": 42,
                    "data": "2026-11-02",
                    "message_id": "MSG-ATRASADA-001",
                },
            )
            self.assertEqual(r_notif_recorrente_reagendada.status_code, 409)
            self.assertIn("reagendada", r_notif_recorrente_reagendada.get_json()["erro"])

            r_falha_recorrente_reagendada = self.client.post(
                "/automacoes/reagendamentos/falha",
                headers=headers,
                json={
                    "turma_aluno_id": 42,
                    "data": "2026-11-02",
                    "erro": "Falha tardia",
                },
            )
            self.assertEqual(r_falha_recorrente_reagendada.status_code, 409)

            expira_terca = TokenReagendamentoService.calcular_expiracao(date(2026, 11, 3), time(15, 0))
            with self.app.app_context():
                token_reposicao = TokenReagendamentoService.gerar_token(
                    aluno_id=10,
                    turma_aluno_id=reposicao_id,
                    expira_em=expira_terca,
                )

            r_reagendar_rep = self.client.post(
                f"/reagendamentos/{token_reposicao}/confirmar",
                json={"turma_id": 3, "data": "2026-11-04"},
            )
            self.assertEqual(r_reagendar_rep.status_code, 200)

            r_notif_reposicao_antiga = self.client.post(
                "/automacoes/reagendamentos/enviado",
                headers=headers,
                json={
                    "turma_aluno_id": reposicao_id,
                    "data": "2026-11-03",
                    "message_id": "MSG-ATRASADA-002",
                },
            )
            self.assertEqual(r_notif_reposicao_antiga.status_code, 409)
            self.assertIn("reagendada", r_notif_reposicao_antiga.get_json()["erro"])


if __name__ == "__main__":
    unittest.main()
