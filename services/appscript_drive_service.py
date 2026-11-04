import json
import os
import uuid
from pathlib import Path
from urllib import request as urllib_request
from urllib.error import URLError, HTTPError
# pyrefly: ignore[missing-import]
from dotenv import load_dotenv

_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


class AppsScriptDriveError(Exception):
    """Exceção lançada quando a comunicação ou resposta da API Apps Script falha."""


class AppsScriptDriveService:
    """
    Cliente HTTP para comunicação com a Web App do Google Apps Script
    implantada na conta oficial fluirepilates.studio@gmail.com.
    """

    DEFAULT_TIMEOUT_SECONDS = 60

    @staticmethod
    def obter_configuracao(recarregar_env: bool = True):
        webhook_url = (os.getenv("FLUIRE_APPSCRIPT_WEBHOOK_URL") or "").strip().strip("'\"")
        secret_key = (os.getenv("FLUIRE_APPSCRIPT_SECRET_KEY") or "").strip().strip("'\"")

        if recarregar_env and (not webhook_url or not secret_key) and _ENV_PATH.exists():
            load_dotenv(dotenv_path=_ENV_PATH, override=True)
            webhook_url = (os.getenv("FLUIRE_APPSCRIPT_WEBHOOK_URL") or "").strip().strip("'\"")
            secret_key = (os.getenv("FLUIRE_APPSCRIPT_SECRET_KEY") or "").strip().strip("'\"")

        return {
            "webhook_url": webhook_url,
            "secret_key": secret_key,
            "configurado": bool(webhook_url and secret_key),
        }

    @classmethod
    def _enviar_post_json(cls, payload: dict) -> dict:
        cfg = cls.obter_configuracao()
        if not cfg["configurado"]:
            raise AppsScriptDriveError(
                "Integração com Google Drive (Apps Script) não configurada no servidor "
                "(defina FLUIRE_APPSCRIPT_WEBHOOK_URL e FLUIRE_APPSCRIPT_SECRET_KEY no .env)."
            )

        corpo = dict(payload)
        corpo["apiKey"] = cfg["secret_key"]
        corpo.setdefault("requestId", str(uuid.uuid4()))

        dados_bytes = json.dumps(corpo).encode("utf-8")
        req = urllib_request.Request(
            cfg["webhook_url"],
            data=dados_bytes,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )

        try:
            with urllib_request.urlopen(req, timeout=cls.DEFAULT_TIMEOUT_SECONDS) as resp:
                conteudo_texto = resp.read().decode("utf-8", errors="replace")
        except HTTPError as err:
            raise AppsScriptDriveError(
                f"Erro HTTP {err.code} ao comunicar com a API do Google Drive."
            ) from err
        except URLError as err:
            raise AppsScriptDriveError(
                "Falha de conexão com a API do Google Drive (Apps Script)."
            ) from err

        try:
            resposta = json.loads(conteudo_texto)
        except json.JSONDecodeError as err:
            raise AppsScriptDriveError(
                "Resposta inválida recebida da API do Google Drive (verifique se a Web App está publicada)."
            ) from err

        if not isinstance(resposta, dict) or not resposta.get("ok"):
            mensagem_erro = (
                resposta.get("error")
                if isinstance(resposta, dict)
                else "Erro desconhecido na API do Google Drive."
            )
            raise AppsScriptDriveError(str(mensagem_erro or "Erro na API do Google Drive."))

        return resposta.get("data") or {}

    @classmethod
    def sincronizar_avaliacao_no_drive(
        cls,
        avaliacao_dados: dict,
        foto_antes_base64: str | None = None,
        foto_depois_base64: str | None = None,
        drive_folder_id: str | None = None,
        pdf_file_id: str | None = None,
        foto_antes_id: str | None = None,
        foto_depois_id: str | None = None,
        request_id: str | None = None,
    ) -> dict:
        """
        Envia os dados da Ficha de Avaliação e fotos (Antes / Depois) para a Web App
        do Google Apps Script criar/atualizar a pasta do aluno, salvar fotos e gerar o PDF.
        """
        payload = {
            "requestId": request_id or str(uuid.uuid4()),
            "action": "UPSERT_EVALUATION",
            "driveFolderId": drive_folder_id,
            "pdfFileId": pdf_file_id,
            "fotoAntesId": foto_antes_id,
            "fotoDepoisId": foto_depois_id,
            "avaliacao": avaliacao_dados,
        }
        if foto_antes_base64:
            payload["fotoAntes"] = foto_antes_base64
        if foto_depois_base64:
            payload["fotoDepois"] = foto_depois_base64

        return cls._enviar_post_json(payload)

    @classmethod
    def obter_imagem_base64(cls, file_id: str) -> dict:
        """
        Busca uma imagem privada (Antes ou Depois) no Google Drive via Apps Script
        retornando { dataUri, mimeType, base64, nome } para exibição autenticada no sistema.
        """
        if not file_id or not str(file_id).strip():
            raise ValueError("file_id da imagem é obrigatório.")

        return cls._enviar_post_json(
            {
                "action": "GET_IMAGE_BASE64",
                "fileId": str(file_id).strip(),
            }
        )
