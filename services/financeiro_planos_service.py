"""Validações das operações de catálogo e vínculos de planos."""

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from models.financeiro_model import ErroFinanceiro, primeiro_dia_outro_mes
from models.financeiro_planos_model import FinanceiroPlanosModel
from services.financeiro_service import (
    FUSO_SP, agora_sao_paulo, ajustar_inicio_ciclo, preparar_pagamento_renovacao,
)

DIAS_ALERTA_ENCERRADO = 60


class FinanceiroPlanosService:
    @staticmethod
    def buscar_plano(plano_id):
        plano = FinanceiroPlanosModel.buscar_plano(plano_id)
        if plano is None:
            raise ErroFinanceiro("Plano não encontrado", 404)
        return plano

    @staticmethod
    def atualizar_plano(plano_id, dados):
        if not isinstance(dados, dict):
            raise ErroFinanceiro("Envie os dados do plano em JSON")

        nome = dados.get("nome")
        descricao = dados.get("descricao")
        duracao = dados.get("duracao_meses")
        if not isinstance(nome, str) or not nome.strip():
            raise ErroFinanceiro("Nome do plano é obrigatório")
        if descricao is not None and not isinstance(descricao, str):
            raise ErroFinanceiro("descricao deve ser um texto")
        if type(duracao) is not int or not 1 <= duracao <= 12:
            raise ErroFinanceiro("A duração deve ser de 1 a 12 meses")

        try:
            valor = Decimal(str(dados["valor_ciclo"]))
        except (KeyError, InvalidOperation, TypeError, ValueError):
            raise ErroFinanceiro("Valor do ciclo inválido")
        if (not valor.is_finite() or valor < 0
                or valor > Decimal("9999999999.99")
                or valor != valor.quantize(Decimal("0.01"))):
            raise ErroFinanceiro("Valor do ciclo inválido ou com mais de duas casas")

        ativo = dados.get("ativo")
        if ativo is not None and type(ativo) is not bool:
            raise ErroFinanceiro("ativo deve ser true ou false")

        return FinanceiroPlanosModel.atualizar_plano(
            plano_id, nome.strip(), descricao.strip() if descricao else None,
            duracao, valor, ativo
        )

    @staticmethod
    def desativar_plano(plano_id):
        return FinanceiroPlanosModel.desativar_plano(plano_id)

    @staticmethod
    def listar_vinculos(aluno_id):
        return FinanceiroPlanosModel.listar_vinculos(aluno_id)

    @staticmethod
    def _inicio_mes(valor, campo):
        if not isinstance(valor, str):
            raise ErroFinanceiro(f"{campo} deve estar no formato AAAA-MM-01")
        try:
            data = date.fromisoformat(valor)
        except ValueError:
            raise ErroFinanceiro(f"{campo} deve estar no formato AAAA-MM-01")
        if data.isoformat() != valor or data.day != 1:
            raise ErroFinanceiro(f"{campo} deve ser o primeiro dia do mês")

        hoje = agora_sao_paulo().date()
        if data < hoje.replace(day=1):
            raise ErroFinanceiro("Não é permitido alterar meses anteriores")
        return data

    @staticmethod
    def trocar_plano(aluno_id, vinculo_id, dados):
        if not isinstance(dados, dict):
            raise ErroFinanceiro("Envie os dados do novo plano em JSON")
        plano_id = dados.get("plano_id")
        dia = dados.get("dia_vencimento")
        if type(plano_id) is not int or plano_id <= 0:
            raise ErroFinanceiro("plano_id inválido")
        if type(dia) is not int or not 1 <= dia <= 28:
            raise ErroFinanceiro("dia_vencimento deve estar entre 1 e 28")
        inicio = FinanceiroPlanosService._inicio_mes(
            dados.get("inicio_em"), "inicio_em"
        )
        inicio, ajustado = ajustar_inicio_ciclo(inicio, dia)
        resultado = FinanceiroPlanosModel.trocar_plano(
            aluno_id, vinculo_id, plano_id, inicio, dia, inicio_ajustado=ajustado
        )
        return {**resultado, "inicio_em": inicio.isoformat(), "inicio_ajustado": ajustado}

    @staticmethod
    def cancelar_vinculo(aluno_id, vinculo_id, a_partir):
        data = FinanceiroPlanosService._inicio_mes(a_partir, "a_partir")
        return FinanceiroPlanosModel.cancelar_vinculo(aluno_id, vinculo_id, data)

    @staticmethod
    def listar_alertas(dias_texto):
        if dias_texto is None:
            dias_texto = "30"
        if (len(dias_texto) > 4 or not (dias_texto.isascii() and dias_texto.isdigit())
                or not 1 <= int(dias_texto) <= 90):
            raise ErroFinanceiro("dias deve ser um número de 1 a 90")
        dias = int(dias_texto)
        hoje = agora_sao_paulo().date()
        linhas = FinanceiroPlanosModel.listar_alertas(
            hoje, hoje + timedelta(days=dias), hoje - timedelta(days=DIAS_ALERTA_ENCERRADO)
        )
        alertas = [{
            **linha,
            "fim_em": linha["fim_em"].isoformat(),
            "valor_ciclo": str(linha["valor_ciclo"]),
            "dias_restantes": (linha["fim_em"] - hoje).days,
            "alerta": "encerrado" if linha["fim_em"] < hoje else "vencendo",
        } for linha in linhas]
        return {"dias": dias, "total": len(alertas), "alertas": alertas}

    @staticmethod
    def renovar_vinculo(aluno_id, vinculo_id, dados, usuario_id=None, chave_idempotencia=None):
        if not isinstance(dados, dict):
            raise ErroFinanceiro("Envie os dados da renovação em JSON")
        plano_id = dados.get("plano_id")
        dia = dados.get("dia_vencimento")
        if plano_id is not None and (type(plano_id) is not int or plano_id <= 0):
            raise ErroFinanceiro("plano_id inválido")
        if dia is not None and (type(dia) is not int or not 1 <= dia <= 28):
            raise ErroFinanceiro("dia_vencimento deve estar entre 1 e 28")

        pagamento = None
        if dados.get("pagamento") is not None:
            pagamento = preparar_pagamento_renovacao(
                aluno_id, vinculo_id, plano_id, dia, dados["pagamento"],
                usuario_id, chave_idempotencia,
            )

        def inicio_natural(fim_em, quando):
            inicio = fim_em + timedelta(days=1)
            if inicio.day != 1:  # o ciclo sempre começa no dia 1
                inicio = primeiro_dia_outro_mes(inicio, 1)
            return max(inicio, quando.astimezone(FUSO_SP).date().replace(day=1))

        def calcular_inicio(fim_em, dia_vencimento):
            return ajustar_inicio_ciclo(inicio_natural(fim_em, agora_sao_paulo()), dia_vencimento)

        return FinanceiroPlanosModel.renovar_vinculo(
            aluno_id, vinculo_id, plano_id, dia, calcular_inicio,
            pagamento=pagamento, inicio_natural=inicio_natural,
        )
