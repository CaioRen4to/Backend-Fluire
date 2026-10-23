from flask import Blueprint
from flask_jwt_extended import jwt_required
from controllers.turmas_controller import (
    criar_turma_controller,
    listar_turmas_controller,
    buscar_turma_por_id_controller,
    atualizar_turma_controller,
    deletar_turma_controller,
    consultar_agenda_turmas_controller,
)

turmas_bp = Blueprint("turmas_bp", __name__)


@turmas_bp.route("/turmas", methods=["POST"])
@jwt_required()
def criar_turma():
    return criar_turma_controller()


@turmas_bp.route("/turmas", methods=["GET"])
@jwt_required()
def listar_turmas():
    return listar_turmas_controller()


@turmas_bp.route("/turmas/agenda", methods=["GET"])
@jwt_required()
def consultar_agenda_turmas():
    return consultar_agenda_turmas_controller()


@turmas_bp.route("/turmas/<int:id>", methods=["GET"])
@jwt_required()
def buscar_turma_por_id(id):
    return buscar_turma_por_id_controller(id)


@turmas_bp.route("/turmas/<int:id>", methods=["PUT"])
@jwt_required()
def atualizar_turma(id):
    return atualizar_turma_controller(id)


@turmas_bp.route("/turmas/<int:id>", methods=["DELETE"])
@jwt_required()
def deletar_turma(id):
    return deletar_turma_controller(id)
