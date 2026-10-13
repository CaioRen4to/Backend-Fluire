"""Validações das operações de catálogo e vínculos de planos."""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from models.financeiro_model import ErroFinanceiro
from models.financeiro_planos_model import FinanceiroPlanosModel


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

        hoje = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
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
        return FinanceiroPlanosModel.trocar_plano(
            aluno_id, vinculo_id, plano_id, inicio, dia
        )

    @staticmethod
    def cancelar_vinculo(aluno_id, vinculo_id, a_partir):
        data = FinanceiroPlanosService._inicio_mes(a_partir, "a_partir")
        return FinanceiroPlanosModel.cancelar_vinculo(aluno_id, vinculo_id, data)
