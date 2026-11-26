"""Validação reutilizável dos dados de entrada da API."""
import re

# DDD (2 dígitos) + 9 + 8 dígitos
PADRAO_TELEFONE = re.compile(r"[0-9]{2}9[0-9]{8}")
# Sinais aceitos como máscara; qualquer outro caractere (ex.: letras) é recusado.
PADRAO_CARACTERES_TELEFONE = re.compile(r"[0-9\s()+.\-]*")
PADRAO_EMAIL = re.compile(r"[^@\s.]+(\.[^@\s.]+)*@[^@\s.]+(\.[^@\s.]+)+")
MAX_EMAIL = 254


class ErroValidacao(ValueError):
    def __init__(self, campo, mensagem):
        super().__init__(mensagem)
        self.campo = campo
        self.mensagem = mensagem

    def corpo(self):
        return {"erro": self.mensagem, "campo": self.campo}


def _texto_opcional(valor, campo, mensagem):
    if valor is None:
        return ""
    if not isinstance(valor, str):
        raise ErroValidacao(campo, mensagem)
    return valor.strip()


def validar_nome(valor):
    mensagem = "Nome obrigatório"
    nome = _texto_opcional(valor, "nome", mensagem)
    if not nome:
        raise ErroValidacao("nome", mensagem)
    return nome


def validar_telefone(valor):
    """Retorna os 11 dígitos, ou None quando o telefone não é informado."""
    mensagem = "Telefone inválido. Informe 11 dígitos: DDD + 9 + 8 dígitos."
    texto = _texto_opcional(valor, "telefone", mensagem)
    if not PADRAO_CARACTERES_TELEFONE.fullmatch(texto):
        raise ErroValidacao("telefone", mensagem)
    digitos = re.sub(r"[^0-9]", "", texto)
    if not digitos:
        return None
    if not PADRAO_TELEFONE.fullmatch(digitos):
        raise ErroValidacao("telefone", mensagem)
    return digitos


def validar_email(valor):
    """Retorna o e-mail sem espaços nas pontas, ou None quando não é informado."""
    mensagem = "E-mail inválido."
    email = _texto_opcional(valor, "email", mensagem)
    if not email:
        return None
    if len(email) > MAX_EMAIL or not PADRAO_EMAIL.fullmatch(email):
        raise ErroValidacao("email", mensagem)
    return email
