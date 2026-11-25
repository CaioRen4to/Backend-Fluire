import os
import re
from datetime import date, datetime, time, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from flask import current_app, has_app_context
from itsdangerous import URLSafeSerializer, BadSignature, BadData


def obter_fuso_sao_paulo():
    """
    Retorna o fuso horário America/Sao_Paulo.
    Utiliza fallback UTC-3 nomeado caso o pacote tzdata não esteja instalado no SO local.
    """
    try:
        return ZoneInfo("America/Sao_Paulo")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=-3), name="America/Sao_Paulo")


def agora_sao_paulo():
    """Retorna o datetime atual no fuso America/Sao_Paulo."""
    return datetime.now(obter_fuso_sao_paulo())


def normalizar_datetime_sao_paulo(valor):
    """
    Converte um datetime ou string ISO 8601 para datetime timezone-aware em America/Sao_Paulo.
    """
    if isinstance(valor, str):
        dt = datetime.fromisoformat(valor.strip())
    elif isinstance(valor, datetime):
        dt = valor
    else:
        raise TypeError("Valor de data/hora inválido.")

    fuso = obter_fuso_sao_paulo()
    if dt.tzinfo is None:
        return dt.replace(tzinfo=fuso)
    return dt.astimezone(fuso)


class TokenReagendamentoService:
    SALT = "fluire-reagendamento-v1"
    MAX_TOKEN_LENGTH = 512
    # Tokens assinados sempre contêm ".", então não colidem com o código curto.
    PADRAO_CODIGO_CURTO = re.compile(r"[A-Za-z0-9_-]{8,16}")

    @staticmethod
    def _obter_serializer():
        """
        Obtém o mecanismo responsável por assinar e validar os tokens.
        """
        secret_key = None
        if has_app_context():
            secret_key = current_app.config.get("REAGENDAMENTO_SECRET_KEY")

        if not secret_key:
            secret_key = os.getenv("REAGENDAMENTO_SECRET_KEY")

        if not isinstance(secret_key, str) or not secret_key.strip():
            raise RuntimeError("REAGENDAMENTO_SECRET_KEY não configurada.")

        return URLSafeSerializer(
            secret_key=secret_key.strip(),
            salt=TokenReagendamentoService.SALT,
        )

    @staticmethod
    def calcular_expiracao(data_aula, horario_inicio):
        """
        Calcula dinamicamente a expiração do link: horário original da aula menos 2 horas,
        em America/Sao_Paulo.
        """
        if isinstance(data_aula, str):
            data_aula = date.fromisoformat(data_aula.strip())
        elif isinstance(data_aula, datetime):
            data_aula = data_aula.date()
        elif not isinstance(data_aula, date):
            raise ValueError("data_aula inválida.")

        if isinstance(horario_inicio, str):
            texto_h = horario_inicio.strip()[:5]
            horario_inicio = datetime.strptime(texto_h, "%H:%M").time()
        elif not isinstance(horario_inicio, time):
            raise ValueError("horario_inicio inválido.")

        fuso = obter_fuso_sao_paulo()
        dt_aula = datetime.combine(
            data_aula,
            horario_inicio.replace(second=0, microsecond=0),
            tzinfo=fuso,
        )
        return dt_aula - timedelta(hours=2)

    @staticmethod
    def gerar_token(aluno_id, turma_aluno_id, expira_em, *, novo_envio=False):
        """
        Gera um token por ocorrência, com identidade nova quando usado num envio.
        """
        if type(aluno_id) is not int or aluno_id <= 0:
            raise ValueError("aluno_id deve ser um inteiro positivo.")
        if type(turma_aluno_id) is not int or turma_aluno_id <= 0:
            raise ValueError("turma_aluno_id deve ser um inteiro positivo.")

        expira_em_sp = normalizar_datetime_sao_paulo(expira_em)

        payload = {
            "aluno_id": aluno_id,
            "turma_aluno_id": turma_aluno_id,
            "expira_em": expira_em_sp.isoformat(),
        }

        if novo_envio:
            payload["envio_id"] = uuid4().hex
        serializer = TokenReagendamentoService._obter_serializer()
        return serializer.dumps(payload)

    @staticmethod
    def validar_token(token, agora=None):
        """
        Valida a assinatura, a estrutura do payload e a expiração do token em America/Sao_Paulo.
        """
        if not isinstance(token, str):
            return None

        token_limpo = token.strip()
        if not token_limpo or len(token_limpo) > TokenReagendamentoService.MAX_TOKEN_LENGTH:
            return None

        serializer = TokenReagendamentoService._obter_serializer()

        try:
            payload = serializer.loads(token_limpo)
        except (BadSignature, BadData, ValueError, TypeError):
            return None

        if not isinstance(payload, dict):
            return None

        campos = {"aluno_id", "turma_aluno_id", "expira_em"}
        if "envio_id" in payload:
            envio_id = payload["envio_id"]
            if not isinstance(envio_id, str) or len(envio_id) != 32:
                return None
            campos.add("envio_id")
        if set(payload) != campos:
            return None

        aluno_id = payload.get("aluno_id")
        turma_aluno_id = payload.get("turma_aluno_id")
        expira_em_raw = payload.get("expira_em")

        if type(aluno_id) is not int or aluno_id <= 0:
            return None
        if type(turma_aluno_id) is not int or turma_aluno_id <= 0:
            return None
        if not isinstance(expira_em_raw, str) or not expira_em_raw.strip():
            return None

        try:
            expira_em = normalizar_datetime_sao_paulo(expira_em_raw)
        except (TypeError, ValueError):
            return None

        referencia = (
            normalizar_datetime_sao_paulo(agora)
            if agora is not None
            else agora_sao_paulo()
        )

        if referencia >= expira_em:
            return None

        return {
            "aluno_id": aluno_id,
            "turma_aluno_id": turma_aluno_id,
            "expira_em": expira_em.isoformat(),
        }

    @staticmethod
    def extrair_referencia_original(payload):
        """
        Recupera (data_original, horario_original, datetime_original) a partir de expira_em + 2 horas.
        """
        expira_em = normalizar_datetime_sao_paulo(payload["expira_em"])
        dt_aula_original = expira_em + timedelta(hours=2)
        return (
            dt_aula_original.date(),
            dt_aula_original.time().replace(second=0, microsecond=0),
            dt_aula_original,
        )

    @staticmethod
    def eh_codigo_curto(identificador):
        return (
            isinstance(identificador, str)
            and TokenReagendamentoService.PADRAO_CODIGO_CURTO.fullmatch(identificador) is not None
        )

    @staticmethod
    def montar_link_curto(codigo_curto):
        """
        Monta a URL pública curta (/r/<codigo>) enviada ao aluno.
        """
        return f"{TokenReagendamentoService._url_frontend()}/r/{codigo_curto}"

    @staticmethod
    def montar_link_reagendamento(token):
        """
        Monta a URL pública completa para a página existente de reagendamento no frontend.
        """
        return f"{TokenReagendamentoService._url_frontend()}/reagendar/{token}"

    @staticmethod
    def _url_frontend():
        base_url = None
        if has_app_context():
            base_url = current_app.config.get("REAGENDAMENTO_FRONTEND_URL")
        if not base_url:
            base_url = os.getenv("REAGENDAMENTO_FRONTEND_URL", "http://localhost:5173")

        return str(base_url).strip().rstrip("/")
