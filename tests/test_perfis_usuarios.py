import sys
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

from flask import Flask
from flask_jwt_extended import create_access_token

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.modules.setdefault("PIL", MagicMock())

from extensions.jwt_config import init_jwt  # noqa: E402
from models.usuario_model import UsuarioModel  # noqa: E402
from routes.alunos_routes import alunos_bp  # noqa: E402
from routes.auditoria_routes import auditoria_bp  # noqa: E402
from routes.dashboard_routes import dashboard_bp  # noqa: E402
from routes.financeiro_routes import financeiros_bp  # noqa: E402
from routes.turmas_routes import turmas_bp  # noqa: E402
from routes.usuarios_routes import usuarios_bp  # noqa: E402
from services.dashboard_service import DashboardService  # noqa: E402
import controllers.alunos_controller as alunos_controller  # noqa: E402
import controllers.auditoria_controller as auditoria_controller  # noqa: E402
import controllers.financeiro_controller as financeiro_controller  # noqa: E402
import controllers.turmas_controller as turmas_controller  # noqa: E402


USUARIOS_FAKE = {
    1: {"id": 1, "nome": "Ana Admin", "email": "admin@fluire.com", "ativo": True, "perfil": "admin"},
    2: {"id": 2, "nome": "Paulo Prof", "email": "prof@fluire.com", "ativo": True, "perfil": "professor"},
    3: {"id": 3, "nome": "Diego Dev", "email": "dev@fluire.com", "ativo": True, "perfil": "dev"},
}


class PerfisUsuariosTestCase(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config["JWT_SECRET_KEY"] = "segredo-teste-perfis-fluire-2026-32b"
        init_jwt(self.app)
        self.app.register_blueprint(usuarios_bp)
        self.app.register_blueprint(financeiros_bp)
        self.app.register_blueprint(turmas_bp)
        self.app.register_blueprint(alunos_bp)
        self.app.register_blueprint(auditoria_bp)
        self.app.register_blueprint(dashboard_bp)
        self.client = self.app.test_client()

        self.banco = {uid: dict(dados) for uid, dados in USUARIOS_FAKE.items()}
        banco = self.banco

        def _criar_usuario(nome, email, senha_hash, perfil="professor"):
            if perfil not in ("admin", "professor"):
                raise ValueError("Perfil inválido")
            novo_id = max(banco) + 1
            banco[novo_id] = {
                "id": novo_id,
                "nome": nome,
                "email": email,
                "ativo": True,
                "perfil": perfil,
            }
            return novo_id

        def _alterar_perfil(uid, perfil):
            if perfil not in ("admin", "professor"):
                raise ValueError("Perfil inválido")
            alvo = banco.get(int(uid))
            if not alvo or alvo["perfil"] == "dev":
                return False
            alvo["perfil"] = perfil
            return True

        def _atualizar_usuario(uid, nome, email, senha_hash=None):
            alvo = banco.get(int(uid))
            if not alvo:
                return False
            alvo["nome"] = nome
            alvo["email"] = email
            return True

        def _deletar_usuario(uid):
            alvo = banco.get(int(uid))
            if not alvo or alvo["perfil"] == "dev":
                return False
            alvo["ativo"] = False
            return True

        self._patches = [
            patch.object(
                UsuarioModel,
                "buscar_usuario_id",
                staticmethod(lambda uid: dict(banco[int(uid)]) if int(uid) in banco else None),
            ),
            patch.object(
                UsuarioModel,
                "buscar_todos_usuarios",
                staticmethod(
                    lambda incluir_inativos=False, incluir_dev=False: [
                        dict(u)
                        for u in banco.values()
                        if (incluir_dev or u["perfil"] != "dev") and (incluir_inativos or u["ativo"])
                    ]
                ),
            ),
            patch.object(
                UsuarioModel,
                "buscar_usuario_nome",
                staticmethod(
                    lambda nome: next(
                        (dict(u) for u in banco.values() if u["nome"] == nome and u["perfil"] != "dev"),
                        None,
                    )
                ),
            ),
            patch.object(
                UsuarioModel,
                "buscar_usuario_email",
                staticmethod(
                    lambda email: next((dict(u) for u in banco.values() if u["email"] == email), None)
                ),
            ),
            patch.object(
                UsuarioModel,
                "usuario_pode_ser_professor",
                staticmethod(
                    lambda uid: int(uid) in banco
                    and banco[int(uid)]["ativo"]
                    and banco[int(uid)]["perfil"] in ("admin", "professor")
                ),
            ),
            patch.object(UsuarioModel, "criar_usuario", staticmethod(_criar_usuario)),
            patch.object(UsuarioModel, "alterar_perfil", staticmethod(_alterar_perfil)),
            patch.object(UsuarioModel, "atualizar_usuario", staticmethod(_atualizar_usuario)),
            patch.object(UsuarioModel, "deletar_usuario", staticmethod(_deletar_usuario)),
            patch.object(
                UsuarioModel,
                "login_usuario",
                staticmethod(
                    lambda email, senha: next(
                        (
                            {
                                "id": u["id"],
                                "nome": u["nome"],
                                "email": u["email"],
                                "perfil": u["perfil"],
                            }
                            for u in banco.values()
                            if u["email"] == email and senha == "123456"
                        ),
                        None,
                    )
                ),
            ),
            patch.object(
                financeiro_controller.FinanceiroService,
                "listar_planos",
                staticmethod(lambda: [{"id": 10, "nome": "Plano Mensal"}]),
            ),
            patch.object(
                alunos_controller.AlunosModel,
                "buscar_todos_alunos",
                staticmethod(lambda: [{"id": 100, "nome": "Aluno Teste"}]),
            ),
            patch.object(
                auditoria_controller.AuditoriaModel,
                "listar",
                staticmethod(lambda limite=100: [{"id": 1, "acao": "CRIAR_ALUNO"}]),
            ),
            patch.object(
                turmas_controller.TurmasModel,
                "criar_turma",
                staticmethod(lambda **kwargs: {"id": 50, **kwargs}),
            ),
            patch.object(
                turmas_controller.TurmasModel,
                "buscar_turma_por_id",
                staticmethod(
                    lambda tid: {
                        "id": tid,
                        "nome": "Turma Pilates",
                        "usuario_id": 2,
                        "horario_inicio": "08:00",
                        "horario_fim": "09:00",
                        "tipo_recorrencia": "semanal",
                        "dias_semana": [0],
                        "dia_mes": None,
                        "data_inicio": "2026-11-25",
                        "data_fim": None,
                        "ativo": True,
                    }
                ),
            ),
            patch.object(
                turmas_controller.TurmasModel,
                "atualizar_turma",
                staticmethod(lambda **kwargs: {"id": kwargs["turma_id"], **kwargs}),
            ),
            patch.object(
                DashboardService,
                "get_proximas_aulas",
                staticmethod(
                    lambda usuario_id=None: [
                        c
                        for c in [
                            {"id": 1, "turma_id": 1, "usuario_id": 1, "title": "Pilates Admin"},
                            {"id": 2, "turma_id": 2, "usuario_id": 2, "title": "Pilates Prof"},
                        ]
                        if usuario_id is None or str(c["usuario_id"]) == str(usuario_id)
                    ]
                ),
            ),
            patch.object(
                DashboardService,
                "get_total_aulas",
                staticmethod(lambda usuario_id=None: 1 if usuario_id == 2 else 4),
            ),
            patch.object(
                DashboardService,
                "get_total_alunos_professor",
                staticmethod(lambda usuario_id=None: 3),
            ),
            patch.object(
                DashboardService,
                "get_total_alunos",
                staticmethod(lambda: 15),
            ),
            patch.object(
                DashboardService,
                "get_media_frequencias",
                staticmethod(lambda: 90),
            ),
            patch.object(
                DashboardService,
                "get_semana_frequencias",
                staticmethod(lambda: [{"day": "Seg", "value": 80.0}]),
            ),
            patch.object(
                DashboardService,
                "get_total_alunos_com_falta",
                staticmethod(lambda: 2),
            ),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()

    def headers(self, uid):
        with self.app.app_context():
            token = create_access_token(identity=str(uid))
        return {"Authorization": f"Bearer {token}"}

    def test_1_e_2_dashboard_operacional_geral_sem_financeiro_e_sem_fallback_admin(self):
        # 1. Professor acessa /dashboard visualizando aulas e turmas de todos os professores (2 aulas hoje, 4 turmas) e zero dados financeiros
        r_prof = self.client.get("/dashboard", headers=self.headers(2))
        self.assertEqual(r_prof.status_code, 200)
        body_prof = r_prof.get_json()
        self.assertEqual(body_prof["perfil"], "professor")
        self.assertEqual(body_prof["data"]["total_turmas"], 4)
        self.assertEqual(len(body_prof["data"]["today_classes"]), 2)
        for campo_fin in ("financeiro", "mensalidades", "saldo", "receitas", "despesas", "inadimplencia"):
            self.assertNotIn(campo_fin, body_prof["data"])

        # 2. Admin e Dev acessam o Dashboard completo do estúdio
        for uid, perfil in ((1, "admin"), (3, "dev")):
            r_gestao = self.client.get("/dashboard", headers=self.headers(uid))
            self.assertEqual(r_gestao.status_code, 200)
            body_gestao = r_gestao.get_json()
            self.assertEqual(body_gestao["perfil"], perfil)
            self.assertEqual(body_gestao["data"]["total_turmas"], 4)
            self.assertEqual(len(body_gestao["data"]["today_classes"]), 2)

        # 3. Usuário sem perfil válido ou inativo recebe 403 em /dashboard (sem fallback para 'admin')
        self.banco[99] = {"id": 99, "nome": "Sem Perfil", "email": "sem@fluire.com", "ativo": True, "perfil": None}
        r_sem_perfil = self.client.get("/dashboard", headers=self.headers(99))
        self.assertEqual(r_sem_perfil.status_code, 403)

        self.banco[98] = {"id": 98, "nome": "Inativo", "email": "inativo@fluire.com", "ativo": False, "perfil": "admin"}
        r_inativo = self.client.get("/dashboard", headers=self.headers(98))
        # Conta inativa perde a sessão em qualquer rota com JWT (401), antes de chegar à checagem de perfil.
        self.assertEqual(r_inativo.status_code, 401)

    def test_3_e_4_acesso_a_financeiro_e_gestao_professores(self):
        # 3. Professor não acessa rotas financeiras nem rotas de criação/gestão de professores/usuários
        h_prof = self.headers(2)
        self.assertEqual(self.client.get("/financeiro/planos", headers=h_prof).status_code, 403)
        self.assertEqual(self.client.get("/financeiro/mensalidades", headers=h_prof).status_code, 403)
        self.assertEqual(self.client.get("/financeiro/resumo", headers=h_prof).status_code, 403)
        self.assertEqual(
            self.client.post(
                "/usuarios/professores",
                headers=h_prof,
                json={"nome": "Prof X", "email": "profx@fluire.com", "senha": "senha-ficticia"},
            ).status_code,
            403,
        )

        # 4. Admin e Dev acessam Financeiro e gestão de Professores
        for uid in (1, 3):
            h = self.headers(uid)
            self.assertEqual(self.client.get("/financeiro/planos", headers=h).status_code, 200)
            self.assertEqual(self.client.get("/usuarios", headers=h).status_code, 200)

    def test_5_e_6_elegibilidade_professor_admin_e_professor_sim_dev_nao(self):
        h_admin = self.headers(1)

        # 5. Admin (id=1) e Professor (id=2) podem ser atribuídos a aulas/turmas
        for prof_id in (1, 2):
            r_ok = self.client.post(
                "/turmas",
                headers=h_admin,
                json={
                    "nome": f"Turma Prof {prof_id}",
                    "usuario_id": prof_id,
                    "horario_inicio": "09:00",
                    "tipo_recorrencia": "semanal",
                    "data_inicio": "2026-11-25",
                },
            )
            self.assertEqual(r_ok.status_code, 201)

        # 6. Dev (id=3) não aparece na listagem de professores elegíveis nem pode ser atribuído via API
        lista_elegiveis = self.client.get("/usuarios", headers=h_admin).get_json()
        self.assertTrue(all(u["perfil"] != "dev" and u["id"] != 3 for u in lista_elegiveis))

        r_criar_dev = self.client.post(
            "/turmas",
            headers=h_admin,
            json={
                "nome": "Turma Inválida Dev",
                "usuario_id": 3,
                "horario_inicio": "10:00",
                "tipo_recorrencia": "semanal",
                "data_inicio": "2026-11-25",
            },
        )
        self.assertEqual(r_criar_dev.status_code, 400)

        r_editar_dev = self.client.put("/turmas/50", headers=h_admin, json={"usuario_id": 3})
        self.assertEqual(r_editar_dev.status_code, 400)

    def test_7_cadastro_de_professor_cria_sempre_perfil_professor_e_valida_dados(self):
        h_admin = self.headers(1)

        # 7. Cadastro dedicado cria conta com perfil='professor' e rejeita escolha de Admin/Dev ou e-mail duplicado
        r_cad = self.client.post(
            "/usuarios/professores",
            headers=h_admin,
            json={"nome": "Marina Professora", "email": "marina@fluire.com", "senha": "senha-ficticia"},
        )
        self.assertEqual(r_cad.status_code, 201)
        self.assertEqual(r_cad.get_json()["perfil"], "professor")

        # E-mail duplicado
        r_dup = self.client.post(
            "/usuarios/professores",
            headers=h_admin,
            json={"nome": "Outra Marina", "email": "marina@fluire.com", "senha": "senha-ficticia"},
        )
        self.assertEqual(r_dup.status_code, 400)

        # Tentativa de forçar perfil admin ou dev pelo endpoint de cadastro de professor
        for perfil_invalido in ("admin", "dev"):
            r_forcar = self.client.post(
                "/usuarios/professores",
                headers=h_admin,
                json={"nome": "Teste", "email": f"t_{perfil_invalido}@fluire.com", "senha": "senha-ficticia", "perfil": perfil_invalido},
            )
            self.assertEqual(r_forcar.status_code, 400)

    def test_8_e_9_admin_nao_gerencia_dev_e_ninguem_eleva_proprio_perfil(self):
        h_admin = self.headers(1)
        h_prof = self.headers(2)
        h_dev = self.headers(3)

        # 8. Hierarquia do plano (Sprint 2): só dev promove ou rebaixa admin; admin não mexe em contas dev.
        self.assertEqual(
            self.client.patch("/usuarios/2/perfil", headers=h_admin, json={"perfil": "admin"}).status_code,
            403,
        )
        self.assertEqual(
            self.client.patch("/usuarios/2/perfil", headers=h_dev, json={"perfil": "admin"}).status_code,
            200,
        )
        self.assertEqual(
            self.client.patch("/usuarios/2/perfil", headers=h_dev, json={"perfil": "professor"}).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                "/usuarios",
                headers=h_admin,
                json={"nome": "Falso Dev", "email": "fdev@fluire.com", "senha": "senha-ficticia", "perfil": "dev"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.patch("/usuarios/2/perfil", headers=h_admin, json={"perfil": "dev"}).status_code,
            403,
        )
        self.assertEqual(
            self.client.patch("/usuarios/3/perfil", headers=h_admin, json={"perfil": "professor"}).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete("/usuarios/3", headers=h_admin).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete("/usuarios/3", headers=h_dev).status_code,
            403,
        )
        self.assertEqual(self.banco[3]["perfil"], "dev")
        self.assertTrue(self.banco[3]["ativo"])

        # 9. Nenhum usuário consegue elevar ou alterar o próprio perfil via PUT /usuarios/<id> ou PATCH /usuarios/<id>/perfil
        self.assertEqual(
            self.client.put(
                "/usuarios/2",
                headers=h_prof,
                json={"nome": "Paulo Prof", "email": "prof@fluire.com", "perfil": "admin"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.put(
                "/usuarios/1",
                headers=h_admin,
                json={"nome": "Ana Admin", "email": "admin@fluire.com", "perfil": "dev"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.patch("/usuarios/1/perfil", headers=h_admin, json={"perfil": "professor"}).status_code,
            403,
        )
        self.assertEqual(
            self.client.patch("/usuarios/3/perfil", headers=h_dev, json={"perfil": "admin"}).status_code,
            403,
        )
        self.assertEqual(self.banco[2]["perfil"], "professor")
        self.assertEqual(self.banco[1]["perfil"], "admin")
        self.assertEqual(self.banco[3]["perfil"], "dev")


if __name__ == "__main__":
    unittest.main(verbosity=2)
