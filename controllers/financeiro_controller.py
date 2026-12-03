from flask import request, jsonify, current_app
from psycopg2.errors import UniqueViolation
from services.financeiro_service import FinanceiroService
from models.financeiro_model import *
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo
from flask_jwt_extended import get_jwt_identity


def usuario_financeiro_logado():
    identidade = get_jwt_identity()

    if not isinstance(identidade, (str, int)) or not str(identidade).isdigit():
        raise ErroFinanceiro("Identidade inválida no token", 401)

    return int(identidade)

def listar_planos_controller():
    try:
        planos = FinanceiroService.listar_planos()
        return jsonify(planos), 200
    except Exception:
        current_app.logger.exception("Erro ao listar planos")
        return jsonify({"erro": "Não foi possível listar os planos"}), 500


def criar_plano_controller():
    try:
        dados = request.get_json(silent=True)
        plano = FinanceiroService.criar_plano(dados)
        return jsonify(plano), 201
    except ValueError as erro:
        return jsonify({"erro": str(erro)}), 400
    except UniqueViolation:
        return jsonify({"erro": "Já existe um plano com esse nome e duração"}), 409
    except Exception:
        current_app.logger.exception("Erro ao criar plano")
        return jsonify({"erro": "Não foi possível criar o plano"}), 500
    
def contratar_aluno_controller(aluno_id):
    try:
        dados = request.get_json(silent=True)
        contrato = FinanceiroService.contratar_aluno(aluno_id, dados)
        return jsonify(contrato), 201

    except RecursoNaoEncontrado as erro:
        return jsonify({"erro": str(erro)}), 404

    except ContratoSobreposto as erro:
        return jsonify({"erro": str(erro)}), 409

    except ValueError as erro:
        return jsonify({"erro": str(erro)}), 400

    except Exception:
        current_app.logger.exception("Erro ao contratar plano")
        return jsonify({"erro": "Não foi possível contratar o plano"}), 500
    
def listar_mensalidades_controller():
    inicio_texto = request.args.get("inicio") or datetime.now(
        ZoneInfo("America/Sao_Paulo")
    ).strftime("%Y-%m")

    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", inicio_texto):
        return jsonify({"erro": "inicio deve estar no formato AAAA-MM"}), 400

    meses_texto = request.args.get("meses", "4")
    if not meses_texto.isdigit() or not 1 <= int(meses_texto) <= 4:
        return jsonify({"erro": "meses deve ser um número de 1 a 4"}), 400
    meses = int(meses_texto)

    aluno_texto = request.args.get("aluno_id")
    if aluno_texto is not None and (
        not aluno_texto.isdigit() or int(aluno_texto) <= 0
    ):
        return jsonify({"erro": "aluno_id deve ser um inteiro positivo"}), 400
    aluno_id = int(aluno_texto) if aluno_texto is not None else None

    status = request.args.get("status")
    if status not in (None, "pendente", "parcial", "pago", "vencido"):
        return jsonify({"erro": "status inválido"}), 400

    atrasados_texto = request.args.get("incluir_atrasados", "false")
    if atrasados_texto not in ("true", "false"):
        return jsonify({"erro": "incluir_atrasados deve ser true ou false"}), 400

    inicio = date.fromisoformat(f"{inicio_texto}-01")
    ano_fim = inicio.year + (inicio.month - 1 + meses) // 12
    mes_fim = (inicio.month - 1 + meses) % 12 + 1
    fim = date(ano_fim, mes_fim, 1)

    try:
        mensalidades = FinanceiroModel.listar_mensalidades(
            inicio, fim, aluno_id, status,
            incluir_atrasados=atrasados_texto == "true",
        )
    except Exception:
        current_app.logger.exception("Erro ao listar mensalidades")
        return jsonify({"erro": "Não foi possível consultar as mensalidades"}), 500

    return jsonify({
        "inicio": inicio.isoformat(),
        "meses": meses,
        "total": len(mensalidades),
        "mensalidades": mensalidades,
    }), 200
    
def listar_mensalidades_abertas_controller(aluno_id):
    try:
        return jsonify(FinanceiroService.listar_abertas(aluno_id)), 200
    except ErroFinanceiro as erro:
        return jsonify(erro.corpo()), erro.status
    except Exception:
        current_app.logger.exception("Erro ao listar mensalidades em aberto")
        return jsonify({"erro": "Não foi possível consultar as mensalidades em aberto"}), 500


def registrar_pagamento_controller(aluno_id):
    try:
        resultado = FinanceiroService.registrar_pagamento_service(
            aluno_id,
            request.get_json(silent=True),
            usuario_financeiro_logado(),
            chave_idempotencia=request.headers.get("Idempotency-Key"),
        )
        if isinstance(resultado, PagamentoRepetido):
            return jsonify(resultado), 200, {"Idempotent-Replayed": "true"}
        return jsonify(resultado), 201

    except ErroFinanceiro as erro:
        return jsonify(erro.corpo()), erro.status

    except Exception:
        current_app.logger.exception("Erro ao registrar pagamento")
        return jsonify({"erro": "Não foi possível registrar o pagamento"}), 500
    
def criar_lancamento_controller():
    try:
        resultado = FinanceiroService.criar_lancamento_service(
            request.get_json(silent=True),
            usuario_financeiro_logado()
        )
        return jsonify(resultado), 201
    except ErroFinanceiro as erro:
        return jsonify({"erro": str(erro)}), erro.status
    except Exception:
        current_app.logger.exception("Erro ao criar lançamento")
        return jsonify({"erro": "Não foi possível criar o lançamento"}), 500


def listar_lancamentos_controller():
    try:
        resultados = FinanceiroService.listar_lancamentos_service(
            request.args.get("inicio"),
            request.args.get("fim"),
            request.args.get("tipo")
        )
        return jsonify({
            "total": len(resultados),
            "lancamentos": resultados
        }), 200
    except ErroFinanceiro as erro:
        return jsonify({"erro": str(erro)}), erro.status
    except Exception:
        current_app.logger.exception("Erro ao listar lançamentos")
        return jsonify({"erro": "Não foi possível listar os lançamentos"}), 500


def realizar_lancamento_controller(lancamento_id):
    try:
        resultado = FinanceiroService.realizar_lancamento_service(
            lancamento_id,
            request.get_json(silent=True)
        )
        return jsonify(resultado), 200
    except ErroFinanceiro as erro:
        return jsonify({"erro": str(erro)}), erro.status
    except Exception:
        current_app.logger.exception("Erro ao realizar lançamento")
        return jsonify({"erro": "Não foi possível realizar o lançamento"}), 500
    
def atualizar_lancamento_controller(lancamento_id):
    try:
        resultado = FinanceiroService.atualizar_lancamento_service(
            lancamento_id,
            request.get_json(silent=True),
            usuario_financeiro_logado()
        )
        return jsonify(resultado), 200
    except ErroFinanceiro as erro:
        return jsonify({"erro": str(erro)}), erro.status
    except Exception:
        current_app.logger.exception("Erro ao atualizar lançamento")
        return jsonify({"erro": "Não foi possível atualizar o lançamento"}), 500


def excluir_lancamento_controller(lancamento_id):
    try:
        resultado = FinanceiroService.excluir_lancamento_service(
            lancamento_id,
            usuario_financeiro_logado()
        )
        return jsonify(resultado), 200
    except ErroFinanceiro as erro:
        return jsonify({"erro": str(erro)}), erro.status
    except Exception:
        current_app.logger.exception("Erro ao excluir lançamento")
        return jsonify({"erro": "Não foi possível excluir o lançamento"}), 500


def excluir_mensalidade_controller(mensalidade_id):
    try:
        resultado = FinanceiroService.excluir_mensalidade_service(
            mensalidade_id,
            usuario_financeiro_logado()
        )
        return jsonify(resultado), 200
    except ErroFinanceiro as erro:
        return jsonify({"erro": str(erro)}), erro.status
    except Exception:
        current_app.logger.exception("Erro ao excluir mensalidade")
        return jsonify({"erro": "Não foi possível excluir a mensalidade"}), 500

def resumo_financeiro_controller():
    try:
        resultado = FinanceiroService.resumo_financeiro_service(
            request.args.get("inicio")
        )
        return jsonify(resultado), 200
    except ErroFinanceiro as erro:
        return jsonify({"erro": str(erro)}), erro.status
    except Exception:
        current_app.logger.exception("Erro no resumo financeiro")
        return jsonify({
            "erro": "Não foi possível gerar o resumo financeiro"
        }), 500
        
def listar_cobrancas_automacao_controller():
    try:
        resultado = (
            FinanceiroService
            .listar_cobrancas_automacao_service(
                request.args.get("data")
            )
        )

        return jsonify(resultado), 200

    except ErroFinanceiro as erro:
        return jsonify({
            "erro": str(erro)
        }), erro.status

    except Exception:
        current_app.logger.exception(
            "Erro ao consultar cobranças para o n8n"
        )

        return jsonify({
            "erro": "Não foi possível consultar as cobranças"
        }), 500