"""Sprint 1 (25/11) - Segurança P0 do backend: proxy, limite de tentativas e rotas de usuário."""
import os
import unittest
from unittest.mock import patch

from flask import Flask
from flask_jwt_extended import create_access_token
from werkzeug.middleware.proxy_fix import ProxyFix

from app import app
from extensions.limiter_config import init_limiter, limiter

MODELO = "controllers.usuarios_controller.UsuarioModel"
MENSAGEM_RECUPERACAO = "Se o email estiver cadastrado, o código será enviado"


class ProxyELimiteTest(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True)
        self.client = app.test_client()
        limiter.enabled = True
        limiter.reset()

    def tearDown(self):
        limiter.reset()

    def test_app_confia_em_um_unico_proxy(self):
        self.assertIsInstance(app.wsgi_app, ProxyFix)
        self.assertEqual(app.wsgi_app.x_for, 1)
        self.assertEqual(app.wsgi_app.x_proto, 1)

    def test_limite_de_login_e_contado_por_ip_real_atras_do_proxy(self):
        with patch(f"{MODELO}.login_usuario", return_value=None):
            for _ in range(5):
                resposta = self.client.post(
                    "/login",
                    json={"email": "pessoa@exemplo.com", "senha": "senha-ficticia"},
                    headers={"X-Forwarded-For": "203.0.113.10"},
                )
                self.assertEqual(resposta.status_code, 401)

            bloqueado = self.client.post(
                "/login",
                json={"email": "pessoa@exemplo.com", "senha": "senha-ficticia"},
                headers={"X-Forwarded-For": "203.0.113.10"},
            )
            outro_ip = self.client.post(
                "/login",
                json={"email": "pessoa@exemplo.com", "senha": "senha-ficticia"},
                headers={"X-Forwarded-For": "198.51.100.20"},
            )

        self.assertEqual(bloqueado.status_code, 429)
        self.assertEqual(outro_ip.status_code, 401)

    def test_armazenamento_do_limite_vem_do_ambiente_ja_carregado(self):
        novo_app = Flask("teste_limiter")
        uri = "redis://:senha-ficticia@redis:6379/1"
        with patch.dict(os.environ, {"RATELIMIT_STORAGE_URI": uri}), patch.object(limiter, "init_app") as init_app:
            init_limiter(novo_app)

        self.assertEqual(novo_app.config["RATELIMIT_STORAGE_URI"], uri)
        init_app.assert_called_once_with(novo_app)


class RotasDeUsuarioTest(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True)
        self.client = app.test_client()
        limiter.enabled = False
        with app.app_context():
            self.token = create_access_token(identity="1")
        # Sprint 2: POST /usuarios exige perfil admin ou dev, lido do banco (aqui simulado).
        self._perfil = patch(
            "extensions.perfis.UsuarioModel.buscar_usuario_id",
            return_value={"id": 1, "ativo": True, "perfil": "admin"},
        )
        self._perfil.start()

    def tearDown(self):
        self._perfil.stop()
        limiter.enabled = True

    # Recuperar senha: mesma resposta exista ou não o e-mail (sem oráculo).
    def test_recuperar_senha_responde_igual_para_email_inexistente_e_existente(self):
        mail = app.extensions["mail"]
        with patch(f"{MODELO}.buscar_usuario_email", return_value=None):
            inexistente = self.client.post("/recuperar-senha", json={"email": "ninguem@exemplo.com"})

        with patch(f"{MODELO}.buscar_usuario_email", return_value={"id": 1, "nome": "Pessoa Ficticia", "ativo": True}), \
                patch(f"{MODELO}.salvar_codigo_recuperacao", return_value=True), \
                patch.object(mail, "send") as enviar:
            existente = self.client.post("/recuperar-senha", json={"email": "pessoa@exemplo.com"})

        enviar.assert_called_once()
        self.assertEqual((inexistente.status_code, inexistente.get_json()), (existente.status_code, existente.get_json()))
        self.assertEqual(existente.status_code, 200)
        self.assertEqual(existente.get_json(), {"mensagem": MENSAGEM_RECUPERACAO})

    def test_recuperar_senha_nao_revela_falha_de_envio_para_email_existente(self):
        mail = app.extensions["mail"]
        with patch(f"{MODELO}.buscar_usuario_email", return_value={"id": 1, "nome": "Pessoa Ficticia", "ativo": True}), \
                patch(f"{MODELO}.salvar_codigo_recuperacao", return_value=True), \
                patch.object(mail, "send", side_effect=RuntimeError("smtp fora do ar")):
            resposta = self.client.post("/recuperar-senha", json={"email": "pessoa@exemplo.com"})

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.get_json(), {"mensagem": MENSAGEM_RECUPERACAO})

    def test_recuperar_senha_nao_revela_falha_ao_gravar_codigo(self):
        with patch(f"{MODELO}.buscar_usuario_email", return_value={"id": 1, "nome": "Pessoa Ficticia", "ativo": True}), \
                patch(f"{MODELO}.salvar_codigo_recuperacao", return_value=False):
            resposta = self.client.post("/recuperar-senha", json={"email": "pessoa@exemplo.com"})

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.get_json(), {"mensagem": MENSAGEM_RECUPERACAO})

    # Senha mínima de 8 caracteres.
    def test_criar_usuario_rejeita_senha_com_menos_de_8_caracteres(self):
        with patch(f"{MODELO}.buscar_usuario_email", return_value=None), \
                patch(f"{MODELO}.criar_usuario", return_value=10) as criar:
            curta = self.client.post(
                "/usuarios",
                json={"nome": "Pessoa Ficticia", "email": "nova@exemplo.com", "senha": "1234567"},
                headers={"Authorization": f"Bearer {self.token}"},
            )
            valida = self.client.post(
                "/usuarios",
                json={"nome": "Pessoa Ficticia", "email": "nova@exemplo.com", "senha": "12345678"},
                headers={"Authorization": f"Bearer {self.token}"},
            )

        self.assertEqual(curta.status_code, 400)
        self.assertIn("8 caracteres", curta.get_json()["erro"])
        self.assertEqual(valida.status_code, 201)
        criar.assert_called_once()

    def test_alterar_senha_rejeita_nova_senha_curta_antes_de_consultar_o_codigo(self):
        with patch(f"{MODELO}.validar_codigo_recuperacao") as validar:
            resposta = self.client.post(
                "/validar-codigo-alterar-senha",
                json={"email": "pessoa@exemplo.com", "codigo": "123456", "nova_senha": "1234567"},
            )

        self.assertEqual(resposta.status_code, 400)
        self.assertIn("8 caracteres", resposta.get_json()["erro"])
        validar.assert_not_called()

    # Corpo ausente, que não é JSON ou que não é objeto: 400, nunca 500.
    def test_rotas_de_usuario_tratam_corpo_invalido_com_400(self):
        rotas = [
            ("/login", {}),
            ("/recuperar-senha", {}),
            ("/validar-codigo-alterar-senha", {}),
            ("/usuarios", {"Authorization": f"Bearer {self.token}"}),
        ]
        corpos = [
            {"data": "isto não é json", "content_type": "text/plain"},
            {"data": "[1, 2]", "content_type": "application/json"},
            {"data": "{quebrado", "content_type": "application/json"},
        ]
        for url, headers in rotas:
            for corpo in corpos:
                with self.subTest(url=url, corpo=corpo["data"]):
                    resposta = self.client.post(url, headers=headers, **corpo)
                    self.assertEqual(resposta.status_code, 400)


if __name__ == "__main__":
    unittest.main()
