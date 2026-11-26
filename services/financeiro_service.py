from decimal import Decimal, InvalidOperation
from models.financeiro_model import FinanceiroModel, ErroFinanceiro, resumo_financeiro
from datetime import date, datetime, timedelta
import re
from zoneinfo import ZoneInfo

class FinanceiroService:
    @staticmethod
    def listar_planos():
        return FinanceiroModel.listar_planos()

    @staticmethod
    def criar_plano(dados):
        if not isinstance(dados, dict):
            raise ValueError("Envie os dados do plano em JSON")

        nome = dados.get("nome")
        descricao = dados.get("descricao")
        duracao = dados.get("duracao_meses")

        if not isinstance(nome, str) or not nome.strip():
            raise ValueError("Nome do plano é obrigatório")

        if descricao is not None and not isinstance(descricao, str):
            raise ValueError("")

        if type(duracao) is not int or not 1 <= duracao <= 12:
            raise ValueError("A duração deve ser de 1 a 12 meses")

        try:
            valor = Decimal(str(dados["valor_ciclo"]))
        except (KeyError, InvalidOperation, TypeError):
            raise ValueError("Valor do ciclo inválido")

        if not valor.is_finite() or valor < 0 or valor > Decimal("9999999999.99"):
            raise ValueError("Valor do ciclo inválido")

        if valor != valor.quantize(Decimal("0.01")):
            raise ValueError("Informe no máximo duas casas decimais")

        return FinanceiroModel.criar_plano(
            nome.strip(),
            descricao.strip() if descricao else None,
            duracao,
            valor
        )
        
    @staticmethod
    def contratar_aluno(aluno_id, dados):
        plano_id, inicio_em, dia_vencimento = FinanceiroService.validar_contrato(dados)
        return FinanceiroModel.contratar_aluno(
            aluno_id, plano_id, inicio_em, dia_vencimento
        )

    @staticmethod
    def validar_contrato(dados):
        """Valida plano_id, inicio_em e dia_vencimento. Retorna (plano_id, inicio_em, dia_vencimento)."""
        if not isinstance(dados, dict):
            raise ValueError("Envie os dados do contrato em JSON")

        plano_id = dados.get("plano_id")
        dia_vencimento = dados.get("dia_vencimento")

        if type(plano_id) is not int or plano_id <= 0:
            raise ValueError("plano_id inválido")

        if type(dia_vencimento) is not int or not 1 <= dia_vencimento <= 28:
            raise ValueError("dia_vencimento deve estar entre 1 e 28")

        try:
            inicio_em = date.fromisoformat(dados["inicio_em"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("inicio_em deve estar no formato AAAA-MM-DD")

        if inicio_em.day != 1:
            raise ValueError("O ciclo deve começar no primeiro dia do mês")

        return plano_id, inicio_em, dia_vencimento
        
    @staticmethod
    def _valor_monetario(valor):
        if isinstance(valor, bool):
            raise ErroFinanceiro("Valor monetário inválido")

        try:
            numero = Decimal(str(valor))
            if not numero.is_finite():
                raise ValueError()

            arredondado = numero.quantize(Decimal("0.01"))
            if (
                numero <= 0
                or numero != arredondado
                or numero > Decimal("9999999999.99")
            ):
                raise ValueError()

            return arredondado
        except (InvalidOperation, ValueError):
            raise ErroFinanceiro(
                "Os valores devem ser positivos e ter até duas casas decimais"
            )


    @staticmethod
    def registrar_pagamento_service(aluno_id, dados, usuario_id):
        if not isinstance(dados, dict):
            raise ErroFinanceiro("Envie um JSON válido")

        meio = dados.get("meio")
        if meio not in ("pix", "boleto", "dinheiro", "cartao", "outro"):
            raise ErroFinanceiro("Meio de pagamento inválido")

        valor_total = FinanceiroService._valor_monetario(dados.get("valor_informado"))
        mensalidades = dados.get("mensalidades")

        if not isinstance(mensalidades, list) or not mensalidades:
            raise ErroFinanceiro("Informe ao menos uma mensalidade")

        itens = []
        ids_usados = set()

        for entrada in mensalidades:
            if not isinstance(entrada, dict):
                raise ErroFinanceiro("Mensalidade inválida")

            mensalidade_id = entrada.get("mensalidade_id")
            if (
                not isinstance(mensalidade_id, int)
                or isinstance(mensalidade_id, bool)
                or mensalidade_id <= 0
            ):
                raise ErroFinanceiro("mensalidade_id inválido")

            if mensalidade_id in ids_usados:
                raise ErroFinanceiro(
                    "Não repita a mesma mensalidade no pagamento"
                )

            ids_usados.add(mensalidade_id)
            itens.append({
                "mensalidade_id": mensalidade_id,
                "valor_alocado": FinanceiroService._valor_monetario(
                    entrada.get("valor_alocado")
                )
            })

        if sum(
            (item["valor_alocado"] for item in itens),
            Decimal("0")
        ) != valor_total:
            raise ErroFinanceiro(
                "A soma dos valores alocados deve ser igual "
                "ao valor informado"
            )

        observacao = dados.get("observacao")
        if observacao is not None and not isinstance(observacao, str):
            raise ErroFinanceiro("observacao deve ser um texto")

        return FinanceiroModel.registrar_pagamento(
            aluno_id, meio, valor_total, itens, observacao, usuario_id
        )
    
    @staticmethod
    def _data_iso(valor, campo):
        if not isinstance(valor, str) or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}", valor
        ):
            raise ErroFinanceiro(f"{campo} deve estar no formato AAAA-MM-DD")

        try:
            return date.fromisoformat(valor)
        except ValueError:
            raise ErroFinanceiro(f"{campo} contém uma data inválida")


    @staticmethod
    def criar_lancamento_service(dados, usuario_id):
        if not isinstance(dados, dict):
            raise ErroFinanceiro("Envie um JSON válido")

        tipo = dados.get("tipo")
        if tipo not in ("entrada", "saida"):
            raise ErroFinanceiro("tipo deve ser entrada ou saida")

        descricao = dados.get("descricao")
        if not isinstance(descricao, str) or not descricao.strip():
            raise ErroFinanceiro("descricao é obrigatória")

        valor = FinanceiroService._valor_monetario(dados.get("valor"))
        data_prevista = FinanceiroService._data_iso(
            dados.get("data_prevista"), "data_prevista"
        )

        return FinanceiroModel.criar_lancamento(
            tipo, descricao.strip(), valor, data_prevista, usuario_id
        )


    @staticmethod
    def listar_lancamentos_service(inicio_texto, fim_texto, tipo):
        inicio = FinanceiroService._data_iso(inicio_texto, "inicio")
        fim = FinanceiroService._data_iso(fim_texto, "fim")

        if fim <= inicio:
            raise ErroFinanceiro("fim deve ser posterior a inicio")

        if tipo not in (None, "entrada", "saida"):
            raise ErroFinanceiro("tipo inválido")

        return FinanceiroModel.listar_lancamentos(inicio, fim, tipo)


    @staticmethod
    def realizar_lancamento_service(lancamento_id, dados):
        if dados is not None and not isinstance(dados, dict):
            raise ErroFinanceiro("Envie um JSON válido")

        dados = dados or {}
        data_texto = dados.get("realizado_em")

        if data_texto is None:
            realizado_em = datetime.now(
                ZoneInfo("America/Sao_Paulo")
            ).date()
        else:
            realizado_em = FinanceiroService._data_iso(
                data_texto, "realizado_em"
            )

        if realizado_em > datetime.now(
            ZoneInfo("America/Sao_Paulo")
        ).date():
            raise ErroFinanceiro(
                "Um lançamento não pode ser realizado em data futura"
            )

        return FinanceiroModel.realizar_lancamento(
            lancamento_id, realizado_em
        )

    @staticmethod
    def atualizar_lancamento_service(lancamento_id, dados, usuario_id):
        if type(lancamento_id) is not int or lancamento_id <= 0:
            raise ErroFinanceiro("lancamento_id inválido", 400)

        if not isinstance(dados, dict):
            raise ErroFinanceiro("Envie um JSON válido")

        tipo = dados.get("tipo")
        if tipo not in ("entrada", "saida"):
            raise ErroFinanceiro("tipo deve ser entrada ou saida")

        descricao = dados.get("descricao")
        if not isinstance(descricao, str) or not descricao.strip():
            raise ErroFinanceiro("descricao é obrigatória")

        valor = FinanceiroService._valor_monetario(dados.get("valor"))
        data_prevista = FinanceiroService._data_iso(
            dados.get("data_prevista"), "data_prevista"
        )

        return FinanceiroModel.atualizar_lancamento(
            lancamento_id, tipo, descricao.strip(), valor, data_prevista, usuario_id
        )

    @staticmethod
    def excluir_lancamento_service(lancamento_id, usuario_id):
        if type(lancamento_id) is not int or lancamento_id <= 0:
            raise ErroFinanceiro("lancamento_id inválido", 400)
        return FinanceiroModel.excluir_lancamento(lancamento_id, usuario_id)

    @staticmethod
    def excluir_mensalidade_service(mensalidade_id, usuario_id):
        if type(mensalidade_id) is not int or mensalidade_id <= 0:
            raise ErroFinanceiro("mensalidade_id inválido", 400)
        return FinanceiroModel.excluir_mensalidade(mensalidade_id, usuario_id)

    @staticmethod
    def resumo_financeiro_service(inicio_texto):
        if inicio_texto is None:
            inicio_texto = datetime.now(
                ZoneInfo("America/Sao_Paulo")
            ).strftime("%Y-%m")

        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", inicio_texto):
            raise ErroFinanceiro("inicio deve estar no formato AAAA-MM")

        inicio = date.fromisoformat(f"{inicio_texto}-01")
        linhas = resumo_financeiro(inicio)

        def moeda(valor):
            return str(Decimal(valor).quantize(Decimal("0.01")))

        meses = []
        for linha in linhas:
            entradas_realizadas = (
                linha["pagamentos_recebidos"]
                + linha["outras_entradas_realizadas"]
            )
            entradas_previstas = (
                linha["mensalidades_em_aberto"]
                + linha["outras_entradas_previstas"]
            )
            saldo_realizado = (
                entradas_realizadas - linha["saidas_realizadas"]
            )
            saldo_projetado = (
                saldo_realizado
                + entradas_previstas
                - linha["saidas_previstas"]
            )

            meses.append({
                "mes": linha["mes"].strftime("%Y-%m"),
                "pagamentos_recebidos": moeda(
                    linha["pagamentos_recebidos"]
                ),
                "mensalidades_em_aberto": moeda(
                    linha["mensalidades_em_aberto"]
                ),
                "entradas_realizadas": moeda(entradas_realizadas),
                "saidas_realizadas": moeda(
                    linha["saidas_realizadas"]
                ),
                "entradas_previstas": moeda(entradas_previstas),
                "saidas_previstas": moeda(
                    linha["saidas_previstas"]
                ),
                "saldo_realizado": moeda(saldo_realizado),
                "saldo_projetado": moeda(saldo_projetado),
            })

        return {"inicio": inicio_texto, "meses": meses}
    
    @staticmethod
    def listar_cobrancas_automacao_service(data_texto=None):
        if data_texto is None:
            data_referencia = datetime.now(
                ZoneInfo("America/Sao_Paulo")
            ).date()

        else:
            data_referencia = FinanceiroService._data_iso(
                data_texto,
                "data"
            )

        # Uma cobrança somente na data exata do vencimento.
        cobrancas = FinanceiroModel.listar_cobrancas_automacao(data_referencia)

        resultado = []

        for cobranca in cobrancas:
            telefone = "".join(
                caractere
                for caractere in str(cobranca["telefone"])
                if caractere.isdigit()
            )

            # Número brasileiro sem código do país
            if len(telefone) in (10, 11):
                telefone = "55" + telefone

            resultado.append({
                "mensalidade_id": cobranca["mensalidade_id"],
                "aluno_id": cobranca["aluno_id"],
                "aluno_nome": cobranca["aluno_nome"],
                "telefone": telefone,

                "plano_id": cobranca["plano_id"],
                "plano_nome": cobranca["plano_nome"],

                "competencia": cobranca[
                    "competencia"
                ].isoformat(),

                "vencimento": cobranca[
                    "vencimento"
                ].isoformat(),

                "valor": str(cobranca["valor"]),
                "valor_pago": str(cobranca["valor_pago"]),
                "saldo": str(cobranca["saldo"]),

                "tipo_aviso": cobranca["tipo_aviso"]
            })

        return {
            "data_referencia": data_referencia.isoformat(),
            "total": len(resultado),
            "cobrancas": resultado
        }
