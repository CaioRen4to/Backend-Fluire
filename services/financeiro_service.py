from decimal import Decimal, InvalidOperation
from models.financeiro_model import (
    FinanceiroModel, ErroFinanceiro, primeiro_dia_outro_mes, resumo_financeiro,
)
from datetime import date, datetime, time, timedelta
import hashlib
import json
import re
from zoneinfo import ZoneInfo

FUSO_SP = ZoneInfo("America/Sao_Paulo")
MAX_DIAS_RETROATIVOS = 90
TOLERANCIA_RELOGIO = timedelta(minutes=5)
MEIOS_PAGAMENTO = ("pix", "boleto", "dinheiro", "cartao", "outro")
PADRAO_DATA = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
PADRAO_DATA_HORA = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]{1,6})?)?(Z|[+-][0-9]{2}:[0-9]{2})"
)
PADRAO_UUID_V4 = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
)


def agora_sao_paulo():
    return datetime.now(FUSO_SP)


def ajustar_inicio_ciclo(inicio_em, dia_vencimento):
    """
    Contrato no mês atual com o vencimento já passado começa no mês seguinte,
    para a 1ª parcela não nascer vencida. Retorna (inicio_em, ajustado).
    """
    hoje = agora_sao_paulo().date()
    if inicio_em == hoje.replace(day=1) and dia_vencimento < hoje.day:
        return primeiro_dia_outro_mes(inicio_em, 1), True
    return inicio_em, False


def _recebido_em_invalido():
    return ErroFinanceiro(
        "recebido_em deve ser AAAA-MM-DD ou data e hora ISO 8601 com fuso",
        400, "RECEBIDO_EM_INVALIDO"
    )


def _interpretar_recebido_em(texto):
    """
    Confere o formato já; devolve a função que valida o prazo e define o valor
    a gravar (None = NOW() do banco).
    """
    if texto is None:
        return None
    if not isinstance(texto, str):
        raise _recebido_em_invalido()
    try:
        if PADRAO_DATA.fullmatch(texto):
            valor = date.fromisoformat(texto)
        elif PADRAO_DATA_HORA.fullmatch(texto):
            valor = datetime.fromisoformat(texto)
        else:
            raise _recebido_em_invalido()
    except ValueError:
        raise _recebido_em_invalido() from None

    def resolver():
        agora = agora_sao_paulo()
        hoje = agora.date()
        limite = hoje - timedelta(days=MAX_DIAS_RETROATIVOS)
        com_hora = isinstance(valor, datetime)
        if (valor > agora + TOLERANCIA_RELOGIO) if com_hora else (valor > hoje):
            raise ErroFinanceiro(
                "A data do recebimento não pode estar no futuro", 422, "RECEBIDO_EM_FUTURO"
            )
        inicio_limite = datetime.combine(limite, time.min, tzinfo=FUSO_SP)
        if valor < (inicio_limite if com_hora else limite):
            raise ErroFinanceiro(
                f"A data do recebimento não pode ter mais de {MAX_DIAS_RETROATIVOS} dias",
                422, "RECEBIDO_EM_MUITO_ANTIGO"
            )
        if com_hora:
            return valor
        if valor == hoje:
            return None  # antes das 12h, o meio-dia de hoje ficaria no futuro
        return datetime.combine(valor, time(12, 0), tzinfo=FUSO_SP)

    return resolver


def _validar_meio(meio):
    if meio not in MEIOS_PAGAMENTO:
        raise ErroFinanceiro("Meio de pagamento inválido")
    return meio


def _validar_observacao(observacao):
    if observacao is not None and not isinstance(observacao, str):
        raise ErroFinanceiro("observacao deve ser um texto")
    return observacao


def preparar_pagamento_renovacao(aluno_id, vinculo_id, plano_id, dia_vencimento,
                                 dados, usuario_id, chave_idempotencia):
    """Bloco "pagamento" da renovação, com as mesmas regras do registro avulso."""
    chave = _validar_chave_idempotencia(chave_idempotencia)
    if not isinstance(dados, dict):
        raise ErroFinanceiro("pagamento deve ser um objeto JSON")
    meio = _validar_meio(dados.get("meio"))
    observacao = _validar_observacao(dados.get("observacao"))
    quitar = dados.get("quitar")
    if quitar is None:
        quitar = "primeira"
    if quitar not in ("primeira", "todas"):
        raise ErroFinanceiro("quitar deve ser primeira ou todas", 400, "QUITAR_INVALIDO")
    recebido_em = dados.get("recebido_em")
    resolver = _interpretar_recebido_em(recebido_em)

    # "operacao" impede que a chave de um pagamento avulso sirva para renovar.
    hash_payload = _hash_canonico({
        "operacao": "renovar", "aluno_id": aluno_id, "vinculo_id": vinculo_id,
        "plano_id": plano_id, "dia_vencimento": dia_vencimento, "meio": meio,
        "recebido_em": recebido_em, "observacao": observacao, "quitar": quitar,
    }) if chave else None

    return {
        "meio": meio, "observacao": observacao, "quitar": quitar, "usuario_id": usuario_id,
        "resolver_recebido_em": resolver, "chave": chave, "hash_payload": hash_payload,
    }


def _hash_canonico(conteudo):
    canonico = json.dumps(conteudo, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


def _validar_chave_idempotencia(chave):
    if chave is None:
        return None
    chave = chave.lower()
    if not PADRAO_UUID_V4.fullmatch(chave):
        raise ErroFinanceiro(
            "Idempotency-Key deve ser um UUID v4", 400, "IDEMPOTENCY_KEY_INVALIDA"
        )
    return chave


def _hash_pagamento(aluno_id, meio, valor_total, itens, observacao, recebido_em):
    return _hash_canonico({
        "aluno_id": aluno_id,
        "meio": meio,
        "valor_informado": str(valor_total),
        "mensalidades": [
            [item["mensalidade_id"], str(item["valor_alocado"])]
            for item in sorted(itens, key=lambda item: item["mensalidade_id"])
        ],
        "observacao": observacao,
        "recebido_em": recebido_em,
    })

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
    def listar_abertas(aluno_id):
        resultado = FinanceiroModel.listar_abertas(aluno_id)
        if resultado is None:
            raise ErroFinanceiro("Aluno não encontrado", 404)
        linhas, vinculo = resultado
        mes_atual = agora_sao_paulo().date().replace(day=1)
        mensalidades = [{
            **linha,
            "atraso_anterior": linha["competencia"] < mes_atual and linha["status_pagamento"] == "vencido",
            "futura": linha["competencia"] > mes_atual,
        } for linha in linhas]
        if vinculo is not None:
            vinculo = {
                **vinculo,
                "valor_ciclo": str(vinculo["valor_ciclo"]),
                "fim_em": vinculo["fim_em"].isoformat() if vinculo["fim_em"] else None,
            }
        return {
            "aluno_id": aluno_id,
            "total": len(mensalidades),
            "mensalidades": mensalidades,
            "ultimo_vinculo": vinculo,
        }

    @staticmethod
    def contratar_aluno(aluno_id, dados):
        plano_id, inicio_em, dia_vencimento = FinanceiroService.validar_contrato(dados)
        inicio_em, ajustado = ajustar_inicio_ciclo(inicio_em, dia_vencimento)
        contrato = FinanceiroModel.contratar_aluno(
            aluno_id, plano_id, inicio_em, dia_vencimento
        )
        return {**contrato, "inicio_em": inicio_em.isoformat(), "inicio_ajustado": ajustado}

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
    def registrar_pagamento_service(aluno_id, dados, usuario_id, chave_idempotencia=None):
        chave = _validar_chave_idempotencia(chave_idempotencia)

        if not isinstance(dados, dict):
            raise ErroFinanceiro("Envie um JSON válido")

        meio = _validar_meio(dados.get("meio"))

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

        observacao = _validar_observacao(dados.get("observacao"))

        recebido_em = dados.get("recebido_em")
        resolver_recebido_em = _interpretar_recebido_em(recebido_em)
        hash_payload = _hash_pagamento(
            aluno_id, meio, valor_total, itens, observacao, recebido_em
        ) if chave else None

        return FinanceiroModel.registrar_pagamento(
            aluno_id, meio, valor_total, itens, observacao, usuario_id,
            resolver_recebido_em=resolver_recebido_em,
            chave=chave, hash_payload=hash_payload,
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
