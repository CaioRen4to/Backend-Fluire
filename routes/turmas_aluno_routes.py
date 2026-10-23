from flask import Blueprint
from flask_jwt_extended import jwt_required
from controllers.turmas_aluno_controller import (
    associar_aluno_a_turma_controller,
    atualizar_turma_aluno_controller,
    remover_aluno_da_turma_controller,
    listar_turmas_aluno_controller,
    buscar_turma_aluno_por_id_controller,
    obter_alunos_por_turma_controller,
    obter_turmas_por_aluno_controller,
)

turmas_aluno_bp = Blueprint("turmas_aluno_bp", __name__)


@turmas_aluno_bp.route("/turmas-aluno", methods=["POST"])
@turmas_aluno_bp.route("/turma-alunos", methods=["POST"])
@jwt_required()
def associar_aluno_a_turma():
    return associar_aluno_a_turma_controller()


@turmas_aluno_bp.route("/turmas-aluno", methods=["DELETE"])
@turmas_aluno_bp.route("/turma-alunos", methods=["DELETE"])
@jwt_required()
def remover_aluno_da_turma():
    return remover_aluno_da_turma_controller()


@turmas_aluno_bp.route("/turmas-aluno/<int:id>", methods=["DELETE"])
@turmas_aluno_bp.route("/turma-alunos/<int:id>", methods=["DELETE"])
@jwt_required()
def remover_aluno_da_turma_por_id(id):
    return remover_aluno_da_turma_controller(id)


@turmas_aluno_bp.route("/turmas-aluno/<int:id>", methods=["PUT"])
@turmas_aluno_bp.route("/turma-alunos/<int:id>", methods=["PUT"])
@jwt_required()
def atualizar_turma_aluno(id):
    return atualizar_turma_aluno_controller(id)


@turmas_aluno_bp.route("/turmas-aluno", methods=["GET"])
@turmas_aluno_bp.route("/turma-alunos", methods=["GET"])
@jwt_required()
def listar_turmas_aluno():
    return listar_turmas_aluno_controller()


@turmas_aluno_bp.route("/turmas-aluno/<int:id>", methods=["GET"])
@turmas_aluno_bp.route("/turma-alunos/<int:id>", methods=["GET"])
@jwt_required()
def buscar_turma_aluno_por_id(id):
    return buscar_turma_aluno_por_id_controller(id)


@turmas_aluno_bp.route("/turmas/<int:turma_id>/alunos", methods=["GET"])
@jwt_required()
def obter_alunos_por_turma(turma_id):
    return obter_alunos_por_turma_controller(turma_id)


@turmas_aluno_bp.route("/alunos/<int:aluno_id>/turmas", methods=["GET"])
@jwt_required()
def obter_turmas_por_aluno(aluno_id):
    return obter_turmas_por_aluno_controller(aluno_id)
