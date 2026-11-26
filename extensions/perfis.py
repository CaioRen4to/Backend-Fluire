from functools import wraps

from flask import g, jsonify
from flask_jwt_extended import get_jwt_identity

from models.usuario_model import UsuarioModel

PERFIL_ADMIN = "admin"
PERFIL_PROFESSOR = "professor"
PERFIL_DEV = "dev"

# Perfis com acesso completo (Professores, Financeiro, gestão de usuários).
PERFIS_GESTAO = (PERFIL_ADMIN, PERFIL_DEV)
# Perfis que podem ser atribuídos pela interface do Fluire. 'dev' nunca entra aqui.
PERFIS_ATRIBUIVEIS = (PERFIL_ADMIN, PERFIL_PROFESSOR)


def perfil_usuario_logado():
    """Perfil do usuário do token, lido do banco (reflete alterações imediatamente)."""
    if "perfil_usuario" in g:
        return g.perfil_usuario

    perfil = None
    identidade = get_jwt_identity()
    if identidade is not None and str(identidade).isdigit():
        usuario = UsuarioModel.buscar_usuario_id(int(identidade))
        if usuario and usuario.get("ativo") is not False:
            perfil = usuario.get("perfil")

    g.perfil_usuario = perfil
    return perfil


def registrar_verificacao_de_conta(jwt):
    """Toda rota com JWT confere no banco se a conta segue ativa (o token vale 1 dia)."""

    @jwt.token_in_blocklist_loader
    def _conta_inativa(_cabecalho, payload):
        identidade = payload.get("sub")
        if identidade is None or not str(identidade).isdigit():
            return True
        usuario = UsuarioModel.buscar_usuario_id(int(identidade))
        ativa = bool(usuario) and usuario.get("ativo") is not False
        # Reaproveitado por perfil_usuario_logado(), sem segunda consulta.
        g.perfil_usuario = usuario.get("perfil") if ativa else None
        return not ativa

    @jwt.revoked_token_loader
    def _resposta_conta_inativa(_cabecalho, _payload):
        return jsonify({"erro": "Sessão encerrada: usuário inativo ou removido. Faça login novamente."}), 401


def perfil_requerido(*perfis):
    """Usar sempre abaixo de @jwt_required()."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if perfil_usuario_logado() not in perfis:
                return jsonify({"erro": "Seu perfil não tem permissão para acessar este recurso"}), 403
            return fn(*args, **kwargs)
        return wrapper
    return decorator

