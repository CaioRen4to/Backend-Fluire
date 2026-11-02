import unittest
from datetime import date
from unittest.mock import MagicMock, patch
from flask import Flask
from flask_jwt_extended import JWTManager, create_access_token

from routes.avaliacoes_routes import avaliacoes_bp


class AvaliacoesEndpointsTest(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config["TESTING"] = True
        self.app.config["JWT_SECRET_KEY"] = "test-only-key-with-at-least-32-characters"
        JWTManager(self.app)
        self.app.register_blueprint(avaliacoes_bp)
        self.client = self.app.test_client()
        with self.app.app_context():
            self.headers = {"Authorization": "Bearer " + create_access_token(identity="2")}

    def test_rotas_avaliacoes_exigem_jwt(self):
        self.assertEqual(self.client.get("/alunos/10/avaliacoes").status_code, 401)
        self.assertEqual(self.client.post("/alunos/10/avaliacoes", json={}).status_code, 401)
        self.assertEqual(self.client.get("/avaliacoes/1").status_code, 401)
        self.assertEqual(self.client.put("/avaliacoes/1", json={}).status_code, 401)
        self.assertEqual(self.client.get("/avaliacoes/1/imagem/antes").status_code, 401)
        self.assertEqual(self.client.delete("/avaliacoes/1").status_code, 401)

    @patch("models.avaliacoes_model.get_connection")
    def test_deletar_avaliacao_inexistente_retorna_404(self, conectar):
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        conectar.return_value.cursor.return_value.__enter__.return_value = cursor

        resposta = self.client.delete("/avaliacoes/999999", headers=self.headers)

        self.assertEqual(resposta.status_code, 404)
        self.assertIn("FOR UPDATE OF av", cursor.execute.call_args.args[0])
        cursor.execute.assert_called_once()

    @patch("controllers.avaliacoes_controller.AvaliacoesModel.criar_avaliacao")
    @patch("controllers.avaliacoes_controller.AppsScriptDriveService.sincronizar_avaliacao_no_drive")
    @patch("controllers.avaliacoes_controller.AppsScriptDriveService.obter_configuracao")
    @patch("controllers.avaliacoes_controller.AlunosModel.buscar_aluno_por_id")
    def test_criar_avaliacao_com_foto_antes_sincroniza_drive(
        self, mock_buscar_aluno, mock_cfg, mock_sync_drive, mock_criar_db
    ):
        mock_buscar_aluno.return_value = {
            "id": 10,
            "nome": "Maria Clara",
            "telefone": "87999990000",
        }
        mock_cfg.return_value = {
            "webhook_url": "https://script.google.com/macros/s/fake/exec",
            "secret_key": "segredo",
            "configurado": True,
        }
        mock_sync_drive.return_value = {
            "studentFolderId": "stu_folder_10",
            "folderId": "eval_folder_1",
            "folderUrl": "https://drive.google.com/drive/folders/eval_folder_1",
            "pdfFileId": "pdf_1",
            "pdfUrl": "https://drive.google.com/file/d/pdf_1/view",
            "fotoAntesId": "img_antes_1",
            "fotoAntesUrl": "https://drive.google.com/file/d/img_antes_1/view",
            "fotoDepoisId": None,
            "fotoDepoisUrl": None,
        }
        mock_criar_db.side_effect = lambda dados, usuario_logado_id=None: {
            "id": 1,
            **dados,
            "possui_foto_antes": True,
            "possui_foto_depois": False,
            "possui_pdf": True,
        }

        payload = {
            "data_avaliacao": "2026-11-04",
            "sexo": "F",
            "idade": 31,
            "data_nascimento": "1995-03-10",
            "endereco": "Av. Brasil, 200",
            "profissao": "Fisioterapeuta",
            "diagnostico_clinico": "Escoliose leve",
            "qp": "Dor dorsal",
            "eva": 5,
            "historico_familiar": {"has": True, "diabetes": False},
            "historico_pessoal": {"outra": "Nenhuma"},
            "foto_antes_base64": "data:image/jpeg;base64,QUJDRA==",
        }

        resp = self.client.post(
            "/alunos/10/avaliacoes", json=payload, headers=self.headers
        )
        self.assertEqual(resp.status_code, 201)
        corpo = resp.get_json()
        self.assertEqual(corpo["dados"]["pdf_file_id"], "pdf_1")
        self.assertEqual(corpo["dados"]["foto_antes_file_id"], "img_antes_1")
        self.assertTrue(corpo["dados"]["possui_foto_antes"])
        self.assertFalse(corpo["dados"]["possui_foto_depois"])

    @patch("controllers.avaliacoes_controller.AvaliacoesModel.atualizar_avaliacao")
    @patch("controllers.avaliacoes_controller.AppsScriptDriveService.sincronizar_avaliacao_no_drive")
    @patch("controllers.avaliacoes_controller.AppsScriptDriveService.obter_configuracao")
    @patch("controllers.avaliacoes_controller.AlunosModel.buscar_aluno_por_id")
    @patch("controllers.avaliacoes_controller.AvaliacoesModel.buscar_por_id")
    def test_atualizar_avaliacao_adicionando_foto_depois_preserva_foto_antes(
        self,
        mock_buscar_av,
        mock_buscar_aluno,
        mock_cfg,
        mock_sync_drive,
        mock_atualizar_db,
    ):
        mock_buscar_av.return_value = {
            "id": 1,
            "aluno_id": 10,
            "data_avaliacao": "2026-11-04",
            "sexo": "F",
            "idade": 31,
            "drive_folder_id": "eval_folder_1",
            "pdf_file_id": "pdf_1",
            "foto_antes_file_id": "img_antes_1",
            "foto_antes_url": "https://drive.google.com/file/d/img_antes_1/view",
            "data_foto_antes": "2026-11-04",
            "foto_depois_file_id": None,
            "foto_depois_url": None,
            "data_foto_depois": None,
            "historico_familiar": {},
            "historico_pessoal": {},
        }
        mock_buscar_aluno.return_value = {"id": 10, "nome": "Maria Clara", "telefone": "87999990000"}
        mock_cfg.return_value = {
            "webhook_url": "https://script.google.com/macros/s/fake/exec",
            "secret_key": "segredo",
            "configurado": True,
        }
        mock_sync_drive.return_value = {
            "folderId": "eval_folder_1",
            "pdfFileId": "pdf_2_atualizado",
            "pdfUrl": "https://drive.google.com/file/d/pdf_2_atualizado/view",
            "fotoAntesId": "img_antes_1",
            "fotoDepoisId": "img_depois_1",
            "fotoDepoisUrl": "https://drive.google.com/file/d/img_depois_1/view",
        }
        mock_atualizar_db.side_effect = lambda av_id, dados, usuario_logado_id=None: {
            "id": av_id,
            **dados,
            "possui_foto_antes": True,
            "possui_foto_depois": True,
            "possui_pdf": True,
        }

        resp = self.client.put(
            "/avaliacoes/1",
            json={
                "foto_depois_base64": "data:image/jpeg;base64,REU1Ng==",
                "data_foto_depois": "2027-02-04",
            },
            headers=self.headers,
        )
        self.assertEqual(resp.status_code, 200)
        corpo = resp.get_json()
        self.assertEqual(corpo["dados"]["foto_antes_file_id"], "img_antes_1")
        self.assertEqual(corpo["dados"]["foto_depois_file_id"], "img_depois_1")
        self.assertEqual(corpo["dados"]["pdf_file_id"], "pdf_2_atualizado")

    @patch("controllers.avaliacoes_controller.AppsScriptDriveService.obter_imagem_base64")
    @patch("controllers.avaliacoes_controller.AvaliacoesModel.buscar_por_id")
    def test_obter_imagem_antes_e_depois_privada(self, mock_buscar_av, mock_obter_img):
        mock_buscar_av.return_value = {
            "id": 1,
            "aluno_id": 10,
            "foto_antes_file_id": "img_antes_1",
            "foto_depois_file_id": None,
        }
        mock_obter_img.return_value = {
            "dataUri": "data:image/jpeg;base64,QUJDRA==",
            "mimeType": "image/jpeg",
        }

        # Foto Antes presente -> 200 OK
        resp_antes = self.client.get("/avaliacoes/1/imagem/antes", headers=self.headers)
        self.assertEqual(resp_antes.status_code, 200)
        self.assertIn("data:image/jpeg;base64,", resp_antes.get_json()["dataUri"])

        # Foto Depois ainda não anexada -> 404
        resp_depois = self.client.get("/avaliacoes/1/imagem/depois", headers=self.headers)
        self.assertEqual(resp_depois.status_code, 404)

        # Tipo inválido -> 400
        resp_invalido = self.client.get("/avaliacoes/1/imagem/outro", headers=self.headers)
        self.assertEqual(resp_invalido.status_code, 400)

    @patch("controllers.avaliacoes_controller.AlunosModel.buscar_aluno_por_id")
    def test_rejeita_eva_fora_da_faixa_0_a_10(self, mock_buscar_aluno):
        mock_buscar_aluno.return_value = {"id": 10, "nome": "Maria Clara"}
        resp = self.client.post(
            "/alunos/10/avaliacoes",
            json={"eva": 15},
            headers=self.headers,
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("eva deve estar entre 0 e 10", resp.get_json()["erro"])

    def test_obter_configuracao_recarrega_env_dinamicamente(self):
        import os
        from services.appscript_drive_service import AppsScriptDriveService

        def _fake_load_dotenv(dotenv_path=None, override=False):
            os.environ["FLUIRE_APPSCRIPT_WEBHOOK_URL"] = '"https://script.google.com/macros/s/fake/exec"'
            os.environ["FLUIRE_APPSCRIPT_SECRET_KEY"] = "'chave_secreta_teste'"
            return True

        with patch.dict(
            os.environ,
            {"FLUIRE_APPSCRIPT_WEBHOOK_URL": "", "FLUIRE_APPSCRIPT_SECRET_KEY": ""},
            clear=False,
        ), patch("services.appscript_drive_service.load_dotenv", side_effect=_fake_load_dotenv) as mock_ld, patch(
            "services.appscript_drive_service._ENV_PATH"
        ) as mock_path:
            mock_path.exists.return_value = True
            cfg = AppsScriptDriveService.obter_configuracao()
            self.assertTrue(mock_ld.called)
            self.assertTrue(cfg["configurado"])
            self.assertEqual(cfg["webhook_url"], "https://script.google.com/macros/s/fake/exec")
            self.assertEqual(cfg["secret_key"], "chave_secreta_teste")


if __name__ == "__main__":
    unittest.main()

