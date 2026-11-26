"""Sprint 2 (26/11) - Hierarquia Dev -> Admin -> Professor: matriz perfil x rota.

Dados fictícios. O usuário de cada token é lido de USUARIOS (o banco é simulado).
"""
import re
import unittest
from unittest.mock import patch

from flask_jwt_extended import create_access_token, decode_token

from app import app
from extensions.limiter_config import limiter
from models.usuario_model import UsuarioModel

ADMIN, PROFESSOR, DEV, PROFESSOR_INATIVO, OUTRO_ADMIN = 1, 2, 3, 4, 5
USUARIOS = {
    ADMIN: {"id": ADMIN, "nome": "Admin Ficticio", "email": "admin@exemplo.com", "ativo": True, "perfil": "admin"},
    PROFESSOR: {"id": PROFESSOR, "nome": "Prof Ficticio", "email": "prof@exemplo.com", "ativo": True, "perfil": "professor"},
    DEV: {"id": DEV, "nome": "Dev Ficticio", "email": "dev@exemplo.com", "ativo": True, "perfil": "dev"},
    PROFESSOR_INATIVO: {"id": PROFESSOR_INATIVO, "nome": "Prof Inativo", "email": "inativo@exemplo.com", "ativo": False, "perfil": "professor"},
    OUTRO_ADMIN: {"id": OUTRO_ADMIN, "nome": "Outro Admin", "email": "admin2@exemplo.com", "ativo": True, "perfil": "admin"},
}
METODOS_IGNORADOS = {"HEAD", "OPTIONS"}


def _url_de_exemplo(regra):
    url = re.sub(r"<uuid:[^>]+>", "00000000-0000-0000-0000-000000000001", regra)
    return re.sub(r"<[^>]+>", "1", url)


class HierarquiaTest(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True)
        self.client = app.test_client()
        limiter.enabled = False
        self._busca = patch.object(UsuarioModel, "buscar_usuario_id", side_effect=lambda i: USUARIOS.get(int(i)))
        self._busca.start()

    def tearDown(self):
        self._busca.stop()
        limiter.enabled = True

    def _headers(self, usuario_id):
        with app.app_context():
            token = create_access_token(identity=str(usuario_id))
        return {"Authorization": f"Bearer {token}"}

    # Financeiro: exclusivo de admin e dev.
    def test_professor_recebe_403_em_todas_as_rotas_do_financeiro(self):
        rotas = [r for r in app.url_map.iter_rules() if r.rule.startswith("/financeiro")]
        self.assertGreater(len(rotas), 10)
        for regra in rotas:
            for metodo in sorted(regra.methods - METODOS_IGNORADOS):
                with self.subTest(rota=regra.rule, metodo=metodo):
                    resposta = self.client.open(
                        _url_de_exemplo(regra.rule), method=metodo, json={}, headers=self._headers(PROFESSOR)
                    )
                    self.assertEqual(resposta.status_code, 403)

    def test_admin_acessa_o_financeiro(self):
        with patch("routes.financeiro_routes.listar_planos_controller", return_value=({"ok": True}, 200)):
            resposta = self.client.get("/financeiro/planos", headers=self._headers(ADMIN))
        self.assertEqual(resposta.status_code, 200)

    # Professor mantém acesso a turmas, alunos, frequência e auditoria.
    def test_professor_acessa_turmas_alunos_frequencia_e_auditoria(self):
        alvos = [
            ("/turmas", "routes.turmas_routes.listar_turmas_controller"),
            ("/alunos", "routes.alunos_routes.buscar_todos_alunos_controller"),
            ("/frequencias", "routes.frequencias_routes.listar_frequencias_controller"),
            ("/auditoria", "routes.auditoria_routes.buscar_auditoria_controller"),
        ]
        for url, alvo in alvos:
            with self.subTest(url=url), patch(alvo, return_value=({"ok": True}, 200)):
                resposta = self.client.get(url, headers=self._headers(PROFESSOR))
                self.assertEqual(resposta.status_code, 200)

    # Conta desativada perde o acesso na hora, mesmo com token ainda válido.
    def test_token_de_conta_desativada_recebe_401_em_qualquer_rota(self):
        for url, alvo in [
            ("/turmas", "routes.turmas_routes.listar_turmas_controller"),
            ("/alunos", "routes.alunos_routes.buscar_todos_alunos_controller"),
        ]:
            with self.subTest(url=url), patch(alvo, return_value=({"ok": True}, 200)):
                resposta = self.client.get(url, headers=self._headers(PROFESSOR_INATIVO))
                self.assertEqual(resposta.status_code, 401)

    # Só dev cria ou promove administrador.
    def test_somente_dev_cria_conta_admin(self):
        corpo = {"nome": "Novo Admin", "email": "novo@exemplo.com", "senha": "senha-ficticia", "perfil": "admin"}
        with patch.object(UsuarioModel, "buscar_usuario_email", return_value=None), \
                patch.object(UsuarioModel, "criar_usuario", return_value=99) as criar:
            por_admin = self.client.post("/usuarios", json=corpo, headers=self._headers(ADMIN))
            por_dev = self.client.post("/usuarios", json=corpo, headers=self._headers(DEV))

        self.assertEqual(por_admin.status_code, 403)
        self.assertEqual(por_dev.status_code, 201)
        criar.assert_called_once()

    def test_admin_cadastra_professor(self):
        corpo = {"nome": "Novo Prof", "email": "novoprof@exemplo.com", "senha": "senha-ficticia"}
        with patch.object(UsuarioModel, "buscar_usuario_email", return_value=None), \
                patch.object(UsuarioModel, "criar_usuario", return_value=98):
            resposta = self.client.post("/usuarios/professores", json=corpo, headers=self._headers(ADMIN))
        self.assertEqual(resposta.status_code, 201)
        self.assertEqual(resposta.get_json()["perfil"], "professor")

    def test_somente_dev_promove_ou_rebaixa_admin(self):
        with patch.object(UsuarioModel, "alterar_perfil", return_value=True) as alterar:
            promover_por_admin = self.client.patch(
                f"/usuarios/{PROFESSOR}/perfil", json={"perfil": "admin"}, headers=self._headers(ADMIN))
            rebaixar_por_admin = self.client.patch(
                f"/usuarios/{OUTRO_ADMIN}/perfil", json={"perfil": "professor"}, headers=self._headers(ADMIN))
            promover_por_dev = self.client.patch(
                f"/usuarios/{PROFESSOR}/perfil", json={"perfil": "admin"}, headers=self._headers(DEV))

        self.assertEqual(promover_por_admin.status_code, 403)
        self.assertEqual(rebaixar_por_admin.status_code, 403)
        self.assertEqual(promover_por_dev.status_code, 200)
        alterar.assert_called_once_with(PROFESSOR, "admin")

    # Admin ativa e desativa o acesso de professores.
    def test_admin_desativa_e_reativa_professor(self):
        with patch.object(UsuarioModel, "alterar_ativo", return_value=True) as alterar:
            desativar = self.client.patch(
                f"/usuarios/{PROFESSOR}/ativo", json={"ativo": False}, headers=self._headers(ADMIN))
            reativar = self.client.patch(
                f"/usuarios/{PROFESSOR_INATIVO}/ativo", json={"ativo": True}, headers=self._headers(ADMIN))

        self.assertEqual((desativar.status_code, reativar.status_code), (200, 200))
        self.assertEqual(desativar.get_json()["usuario"], {"id": PROFESSOR, "ativo": False})
        alterar.assert_any_call(PROFESSOR, False)
        alterar.assert_any_call(PROFESSOR_INATIVO, True)

    def test_regras_de_quem_pode_mudar_o_acesso(self):
        casos = [
            ("professor não gerencia acesso", PROFESSOR, PROFESSOR_INATIVO, {"ativo": True}, 403),
            ("admin não muda o próprio acesso", ADMIN, ADMIN, {"ativo": False}, 403),
            ("admin não muda acesso de outro admin", ADMIN, OUTRO_ADMIN, {"ativo": False}, 403),
            ("ninguém muda acesso de conta dev", ADMIN, DEV, {"ativo": False}, 403),
            ("dev muda acesso de admin", DEV, OUTRO_ADMIN, {"ativo": False}, 200),
            ("ativo precisa ser true ou false", ADMIN, PROFESSOR, {"ativo": "nao"}, 400),
            ("usuário inexistente", ADMIN, 404, {"ativo": False}, 404),
        ]
        with patch.object(UsuarioModel, "alterar_ativo", return_value=True):
            for nome, autor, alvo, corpo, esperado in casos:
                with self.subTest(caso=nome):
                    resposta = self.client.patch(f"/usuarios/{alvo}/ativo", json=corpo, headers=self._headers(autor))
                    self.assertEqual(resposta.status_code, esperado)

    # O login devolve o perfil também dentro do token.
    def test_login_inclui_perfil_no_token(self):
        usuario = {k: USUARIOS[PROFESSOR][k] for k in ("id", "nome", "email", "perfil")}
        with patch.object(UsuarioModel, "login_usuario", return_value=usuario):
            resposta = self.client.post("/login", json={"email": "prof@exemplo.com", "senha": "senha-ficticia"})

        self.assertEqual(resposta.status_code, 200)
        with app.app_context():
            claims = decode_token(resposta.get_json()["token"])
        self.assertEqual(claims["perfil"], "professor")
        self.assertEqual(resposta.get_json()["usuario"]["perfil"], "professor")


if __name__ == "__main__":
    unittest.main()
