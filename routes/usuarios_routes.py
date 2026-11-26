from extensions.limiter_config import limiter
from extensions.perfis import perfil_requerido, PERFIS_GESTAO
from flask import Blueprint
from controllers.usuarios_controller import *
from flask_jwt_extended import jwt_required

usuarios_bp = Blueprint ("usuarios_bd", __name__)

# Validado 
@usuarios_bp.route("/usuarios", methods=["POST"], strict_slashes=False)
@usuarios_bp.route("/usuarios/", methods=["POST"], strict_slashes=False)
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def criar_usuario():
    return criar_usuario_controller()

@usuarios_bp.route("/usuarios/professores", methods=["POST"], strict_slashes=False)
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def criar_professor():
    return criar_professor_controller()

@usuarios_bp.route("/usuarios/me", methods=["GET"])
@jwt_required()
def usuario_logado():
    return usuario_logado_controller()

@usuarios_bp.route("/usuarios/<int:id>/ativo", methods=["PATCH"])
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def alterar_ativo_usuario(id):
    return alterar_ativo_usuario_controller(id)

@usuarios_bp.route("/usuarios/<int:id>/perfil", methods=["PATCH"])
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def alterar_perfil_usuario(id):
    return alterar_perfil_usuario_controller(id)

# Validado 
@usuarios_bp.route("/usuarios/<string:nome>", methods=["GET"])
@jwt_required()
def buscar_usuario_nome(nome):
    return buscar_usuario_nome_controller(nome)

# Validado 
@usuarios_bp.route("/usuarios", methods=["GET"])
@jwt_required()
def buscar_todos_usuarios():
    return buscar_todos_usuarios_controller()

# Validado 
@usuarios_bp.route("/usuarios/<int:id>", methods=["PUT"])
@jwt_required()
def atualizar_usuario(id):
    return atualizar_usuario_controller(id)

# Validado
@usuarios_bp.route("/usuarios/<int:id>", methods=["DELETE"])
@jwt_required()
def deletar_usuario(id):
    return deletar_usuario_controller(id)

# Validado
@usuarios_bp.route("/login", methods=["POST"])
@limiter.limit("5 per minute; 30 per hour")
def login_usuario():
    return login_usuario_controller()

@usuarios_bp.route("/recuperar-senha", methods=["POST"])
@limiter.limit("3 per 15 minutes")
def recuperar_senha():
    return recuperar_senha_controller()

@usuarios_bp.route("/validar-codigo-alterar-senha", methods=["POST"])
@limiter.limit("5 per 15 minutes")
def validar_codigo_alterar_senha():
    return validar_codigo_alterar_senha_controller()
