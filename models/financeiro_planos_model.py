"""Operações de catálogo e troca/cancelamento de vínculos financeiros."""

from datetime import timedelta
from decimal import Decimal

from psycopg2.errors import UniqueViolation

from config.database import get_connection
from models.financeiro_model import (
    ContratoSobreposto, ErroFinanceiro, FinanceiroModel, PagamentoRepetido,
    primeiro_dia_outro_mes,
)


class FinanceiroPlanosModel:
    @staticmethod
    def buscar_plano(plano_id):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT id, nome, descricao, duracao_meses, valor_ciclo,
                           ativo, criado_em
                    FROM public.planos WHERE id = %s
                """, (plano_id,))
                return cursor.fetchone()
        finally:
            connection.close()

    @staticmethod
    def atualizar_plano(plano_id, nome, descricao, duracao, valor, ativo):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("""
                    UPDATE public.planos
                    SET nome = %s, descricao = %s, duracao_meses = %s,
                        valor_ciclo = %s, ativo = COALESCE(%s, ativo)
                    WHERE id = %s
                    RETURNING id, nome, descricao, duracao_meses, valor_ciclo,
                              ativo, criado_em
                """, (nome, descricao, duracao, valor, ativo, plano_id))
                plano = cursor.fetchone()
            if plano is None:
                raise ErroFinanceiro("Plano não encontrado", 404)
            connection.commit()
            return plano
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def desativar_plano(plano_id):
        # Preserva o catálogo e os vínculos históricos; contratos existentes
        # continuam a usar os valores copiados em aluno_planos.
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("""
                    UPDATE public.planos SET ativo = false WHERE id = %s
                    RETURNING id, nome, ativo
                """, (plano_id,))
                plano = cursor.fetchone()
            if plano is None:
                raise ErroFinanceiro("Plano não encontrado", 404)
            connection.commit()
            return plano
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def listar_vinculos(aluno_id):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT id FROM public.alunos WHERE id = %s", (aluno_id,))
                if cursor.fetchone() is None:
                    raise ErroFinanceiro("Aluno não encontrado", 404)
                cursor.execute("""
                    SELECT ap.id AS aluno_plano_id, ap.aluno_id, ap.plano_id,
                           p.nome AS plano_nome, ap.inicio_em, ap.fim_em,
                           ap.dia_vencimento, ap.duracao_meses,
                           ap.valor_ciclo, ap.situacao, ap.criado_em
                    FROM public.aluno_planos AS ap
                    JOIN public.planos AS p ON p.id = ap.plano_id
                    WHERE ap.aluno_id = %s
                    ORDER BY ap.inicio_em DESC, ap.id DESC
                """, (aluno_id,))
                return cursor.fetchall()
        finally:
            connection.close()

    @staticmethod
    def _bloquear_vinculo(cursor, aluno_id, vinculo_id):
        # Contratar um novo plano também bloqueia a linha do aluno. Assim,
        # as duas operações não podem criar contratos sobrepostos em paralelo.
        cursor.execute("SELECT id FROM public.alunos WHERE id = %s FOR UPDATE", (aluno_id,))
        if cursor.fetchone() is None:
            raise ErroFinanceiro("Aluno não encontrado", 404)
        cursor.execute("""
            SELECT id, aluno_id, plano_id, inicio_em, fim_em, situacao
            FROM public.aluno_planos
            WHERE id = %s AND aluno_id = %s FOR UPDATE
        """, (vinculo_id, aluno_id))
        vinculo = cursor.fetchone()
        if vinculo is None:
            raise ErroFinanceiro("Vínculo de plano não encontrado", 404)
        if vinculo["situacao"] != "ativo":
            raise ErroFinanceiro("O vínculo já foi encerrado ou cancelado", 409)
        return vinculo

    @staticmethod
    def _cancelar_mensalidades_sem_pagamento(cursor, vinculo_id, a_partir):
        cursor.execute("""
            SELECT id FROM public.mensalidades
            WHERE aluno_plano_id = %s AND competencia >= %s
              AND situacao = 'ativa'
            ORDER BY id FOR UPDATE
        """, (vinculo_id, a_partir))
        ids = [row["id"] for row in cursor.fetchall()]
        if not ids:
            raise ErroFinanceiro("Não há mensalidades ativas a partir dessa data", 409)

        # Mesmo um pagamento aguardando validação precisa ser resolvido por
        # uma pessoa antes de se alterar a obrigação correspondente.
        cursor.execute("""
            SELECT 1 FROM public.pagamento_mensalidades
            WHERE mensalidade_id = ANY(%s) LIMIT 1
        """, (ids,))
        if cursor.fetchone() is not None:
            raise ErroFinanceiro(
                "Existem pagamentos vinculados às mensalidades afetadas; "
                "regularize-os antes de alterar o plano", 409
            )
        cursor.execute("""
            UPDATE public.mensalidades SET situacao = 'cancelada'
            WHERE id = ANY(%s)
        """, (ids,))
        return ids

    @staticmethod
    def _encerrar_vinculo(cursor, vinculo, a_partir):
        if a_partir == vinculo["inicio_em"]:
            cursor.execute("""
                UPDATE public.aluno_planos SET situacao = 'cancelado'
                WHERE id = %s
            """, (vinculo["id"],))
            return "cancelado"

        cursor.execute("""
            UPDATE public.aluno_planos
            SET situacao = 'encerrado', fim_em = %s
            WHERE id = %s
        """, (a_partir - timedelta(days=1), vinculo["id"]))
        return "encerrado"

    @staticmethod
    def _criar_vinculo(cursor, aluno_id, plano, inicio_em, dia_vencimento):
        duracao = plano["duracao_meses"]
        valor_ciclo = plano["valor_ciclo"]
        fim_em = primeiro_dia_outro_mes(inicio_em, duracao) - timedelta(days=1)
        cursor.execute("""
            INSERT INTO public.aluno_planos
                (aluno_id, plano_id, inicio_em, fim_em,
                 dia_vencimento, duracao_meses, valor_ciclo)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING id
        """, (aluno_id, plano["id"], inicio_em, fim_em,
              dia_vencimento, duracao, valor_ciclo))
        vinculo_id = cursor.fetchone()["id"]

        centavos = int(valor_ciclo * 100)
        base, resto = divmod(centavos, duracao)
        mensalidades = []
        for indice in range(duracao):
            competencia = primeiro_dia_outro_mes(inicio_em, indice)
            vencimento = competencia.replace(day=dia_vencimento)
            valor_mensal = Decimal(base + (resto if indice == duracao - 1 else 0)) / 100
            cursor.execute("""
                INSERT INTO public.mensalidades
                    (aluno_plano_id, aluno_id, competencia, vencimento, valor)
                VALUES (%s, %s, %s, %s, %s) RETURNING id
            """, (vinculo_id, aluno_id, competencia, vencimento, valor_mensal))
            mensalidades.append({
                "id": cursor.fetchone()["id"],
                "competencia": competencia.isoformat(),
                "vencimento": vencimento.isoformat(),
                "valor": str(valor_mensal),
            })
        return {
            "aluno_plano_id": vinculo_id,
            "aluno_id": aluno_id,
            "plano_id": plano["id"],
            "inicio_em": inicio_em.isoformat(),
            "fim_em": fim_em.isoformat(),
            "valor_ciclo": str(valor_ciclo),
            "mensalidades": mensalidades,
        }

    @staticmethod
    def trocar_plano(aluno_id, vinculo_id, plano_id, inicio_em, dia_vencimento,
                     inicio_ajustado=False):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                vinculo = FinanceiroPlanosModel._bloquear_vinculo(
                    cursor, aluno_id, vinculo_id
                )
                # Último mês do vínculo: o pedido era válido, mas o ajuste do
                # vencimento levou o início para depois do término.
                if (inicio_ajustado and vinculo["fim_em"] is not None
                        and inicio_em > vinculo["fim_em"]
                        and primeiro_dia_outro_mes(inicio_em, -1) <= vinculo["fim_em"]):
                    raise ErroFinanceiro(
                        "O vencimento deste mês já passou e o plano atual termina antes "
                        "do próximo ciclo. Use a renovação do plano.",
                        409, "USAR_RENOVACAO"
                    )
                if inicio_em < vinculo["inicio_em"] or (
                    vinculo["fim_em"] is not None and inicio_em > vinculo["fim_em"]
                ):
                    raise ErroFinanceiro(
                        "A troca deve começar durante a vigência do vínculo", 409
                    )
                cursor.execute("""
                    SELECT id, duracao_meses, valor_ciclo
                    FROM public.planos WHERE id = %s AND ativo = true FOR SHARE
                """, (plano_id,))
                plano = cursor.fetchone()
                if plano is None:
                    raise ErroFinanceiro("Novo plano ativo não encontrado", 404)

                novo_fim = primeiro_dia_outro_mes(
                    inicio_em, plano["duracao_meses"]
                ) - timedelta(days=1)
                cursor.execute("""
                    SELECT 1 FROM public.aluno_planos
                    WHERE aluno_id = %s AND id <> %s AND situacao = 'ativo'
                      AND inicio_em <= %s
                      AND (fim_em IS NULL OR fim_em >= %s)
                    LIMIT 1
                """, (aluno_id, vinculo_id, novo_fim, inicio_em))
                if cursor.fetchone() is not None:
                    raise ErroFinanceiro(
                        "Outro plano ativo se sobrepõe ao novo período", 409
                    )

                ids = FinanceiroPlanosModel._cancelar_mensalidades_sem_pagamento(
                    cursor, vinculo_id, inicio_em
                )
                FinanceiroPlanosModel._encerrar_vinculo(cursor, vinculo, inicio_em)
                novo = FinanceiroPlanosModel._criar_vinculo(
                    cursor, aluno_id, plano, inicio_em, dia_vencimento
                )
                novo["vinculo_anterior_id"] = vinculo_id
                novo["mensalidades_canceladas"] = ids
            connection.commit()
            return novo
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def cancelar_vinculo(aluno_id, vinculo_id, a_partir):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                vinculo = FinanceiroPlanosModel._bloquear_vinculo(
                    cursor, aluno_id, vinculo_id
                )
                if a_partir < vinculo["inicio_em"] or (
                    vinculo["fim_em"] is not None and a_partir > vinculo["fim_em"]
                ):
                    raise ErroFinanceiro(
                        "O cancelamento deve ocorrer durante a vigência do vínculo", 409
                    )
                ids = FinanceiroPlanosModel._cancelar_mensalidades_sem_pagamento(
                    cursor, vinculo_id, a_partir
                )
                situacao = FinanceiroPlanosModel._encerrar_vinculo(
                    cursor, vinculo, a_partir
                )
            connection.commit()
            return {
                "aluno_id": aluno_id,
                "aluno_plano_id": vinculo_id,
                "situacao": situacao,
                "a_partir": a_partir.isoformat(),
                "mensalidades_canceladas": ids,
            }
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def listar_alertas(hoje, fim_ate, encerrado_desde):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                # valor_ciclo é o atual do plano: é o que a renovação vai cobrar.
                cursor.execute("""
                    SELECT
                        ap.id AS aluno_plano_id,
                        ap.aluno_id,
                        a.nome AS aluno_nome,
                        ap.plano_id,
                        pl.nome AS plano_nome,
                        pl.ativo AS plano_ativo,
                        ap.fim_em,
                        pl.valor_ciclo,
                        ap.dia_vencimento
                    FROM public.aluno_planos AS ap
                    JOIN public.alunos AS a ON a.id = ap.aluno_id
                    JOIN public.planos AS pl ON pl.id = ap.plano_id
                    WHERE (
                        (ap.situacao = 'ativo' AND ap.fim_em BETWEEN %s AND %s)
                        OR (
                            ap.situacao IN ('ativo', 'encerrado')
                            AND ap.fim_em < %s AND ap.fim_em >= %s
                        )
                    )
                    AND NOT EXISTS (
                        SELECT 1 FROM public.aluno_planos AS novo
                        WHERE novo.aluno_id = ap.aluno_id
                          AND novo.id <> ap.id
                          AND novo.situacao <> 'cancelado'
                          AND novo.inicio_em > ap.fim_em
                    )
                    ORDER BY ap.fim_em, a.nome, ap.id
                """, (hoje, fim_ate, hoje, encerrado_desde))
                return cursor.fetchall()
        finally:
            connection.close()

    @staticmethod
    def _renovacao_repetida(cursor, aluno_id, vinculo_id, pagamento, inicio_natural):
        """None se a chave é nova; a resposta original, remontada do banco, num reenvio."""
        recibo = FinanceiroModel._buscar_pagamento_repetido(
            cursor, aluno_id, pagamento["chave"], pagamento["hash_payload"]
        )
        if recibo is None:
            return None
        cursor.execute("""
            SELECT ap.id, ap.plano_id, ap.inicio_em, ap.fim_em, ap.valor_ciclo,
                   antigo.fim_em AS fim_anterior, p.validado_em
            FROM public.pagamento_mensalidades AS pm
            JOIN public.mensalidades AS m ON m.id = pm.mensalidade_id
            JOIN public.aluno_planos AS ap ON ap.id = m.aluno_plano_id
            JOIN public.pagamentos AS p ON p.id = pm.pagamento_id
            JOIN public.aluno_planos AS antigo ON antigo.id = %s
            WHERE pm.pagamento_id = %s
            LIMIT 1
        """, (vinculo_id, recibo["id"]))
        novo = cursor.fetchone()
        cursor.execute("""
            SELECT id, competencia, vencimento, valor
            FROM public.mensalidades
            WHERE aluno_plano_id = %s
            ORDER BY competencia, id
        """, (novo["id"],))
        contrato = {
            "aluno_plano_id": novo["id"],
            "aluno_id": aluno_id,
            "plano_id": novo["plano_id"],
            "inicio_em": novo["inicio_em"].isoformat(),
            "fim_em": novo["fim_em"].isoformat(),
            "valor_ciclo": str(novo["valor_ciclo"]),
            "mensalidades": [{
                "id": linha["id"],
                "competencia": linha["competencia"].isoformat(),
                "vencimento": linha["vencimento"].isoformat(),
                # mesmo formato gerado na contratação
                "valor": str(Decimal(int(linha["valor"] * 100)) / Decimal(100)),
            } for linha in cursor.fetchall()],
            # não é gravado: o início foi adiado se passou do início natural na época
            "inicio_ajustado": novo["inicio_em"] > inicio_natural(
                novo["fim_anterior"], novo["validado_em"]
            ),
            "renovado_de": vinculo_id,
        }
        return PagamentoRepetido(
            {**contrato, "contrato": contrato, "pagamento": dict(recibo)}
        )

    @staticmethod
    def _recusar_se_ha_parcelas_abertas(cursor, aluno_id):
        cursor.execute("""
            SELECT 1 FROM public.mensalidades AS m
            WHERE m.aluno_id = %s AND m.situacao = 'ativa'
              AND m.valor > COALESCE((
                  SELECT SUM(pm.valor_alocado)
                  FROM public.pagamento_mensalidades AS pm
                  JOIN public.pagamentos AS p
                    ON p.id = pm.pagamento_id AND p.aluno_id = pm.aluno_id
                  WHERE pm.mensalidade_id = m.id AND pm.aluno_id = m.aluno_id
                    AND p.situacao = 'confirmado'
              ), 0)
            LIMIT 1
        """, (aluno_id,))
        if cursor.fetchone() is not None:
            raise ErroFinanceiro(
                "O aluno ainda tem mensalidades em aberto. Quite-as antes de "
                "renovar com pagamento.", 409, "HA_PARCELAS_ABERTAS"
            )

    @staticmethod
    def _pagar_ciclo(cursor, aluno_id, contrato, pagamento, recebido_em):
        cobraveis = [
            parcela for parcela in contrato["mensalidades"] if Decimal(parcela["valor"]) > 0
        ]
        if pagamento["quitar"] == "primeira":
            cobraveis = cobraveis[:1]
        if not cobraveis:
            raise ErroFinanceiro(
                "O plano não tem valor a cobrar. Renove sem o bloco de pagamento.",
                422, "SEM_VALOR_A_PAGAR"
            )
        itens = sorted(({
            "mensalidade_id": parcela["id"],
            "valor_alocado": Decimal(parcela["valor"]).quantize(Decimal("0.01")),
        } for parcela in cobraveis), key=lambda item: item["mensalidade_id"])
        return FinanceiroModel.registrar_pagamento_no_cursor(
            cursor, aluno_id, pagamento["meio"],
            sum(item["valor_alocado"] for item in itens), itens,
            pagamento["observacao"], pagamento["usuario_id"], recebido_em,
            pagamento["chave"], pagamento["hash_payload"],
        )

    @staticmethod
    def renovar_vinculo(aluno_id, vinculo_id, plano_id, dia_vencimento, calcular_inicio,
                        pagamento=None, inicio_natural=None):
        """calcular_inicio(fim_em, dia_vencimento) -> (inicio_em, inicio_ajustado)."""
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT id FROM public.alunos WHERE id = %s FOR UPDATE", (aluno_id,))
                if cursor.fetchone() is None:
                    raise ErroFinanceiro("Aluno não encontrado", 404)
                # Antes das conferências: num reenvio a renovação já existe.
                if pagamento and pagamento["chave"]:
                    repetida = FinanceiroPlanosModel._renovacao_repetida(
                        cursor, aluno_id, vinculo_id, pagamento, inicio_natural
                    )
                    if repetida is not None:
                        connection.rollback()
                        return repetida
                cursor.execute("""
                    SELECT id, plano_id, fim_em, dia_vencimento, situacao
                    FROM public.aluno_planos
                    WHERE id = %s AND aluno_id = %s FOR UPDATE
                """, (vinculo_id, aluno_id))
                vinculo = cursor.fetchone()
                if vinculo is None:
                    raise ErroFinanceiro("Vínculo de plano não encontrado", 404)
                if vinculo["situacao"] == "cancelado":
                    raise ErroFinanceiro(
                        "Um vínculo cancelado não pode ser renovado", 422, "VINCULO_CANCELADO"
                    )
                if vinculo["fim_em"] is None:
                    raise ErroFinanceiro(
                        "O vínculo não tem data de término para renovar", 422, "VINCULO_SEM_FIM"
                    )
                cursor.execute("""
                    SELECT 1 FROM public.aluno_planos
                    WHERE aluno_id = %s AND id <> %s AND situacao <> 'cancelado'
                      AND inicio_em > %s
                    LIMIT 1
                """, (aluno_id, vinculo_id, vinculo["fim_em"]))
                if cursor.fetchone() is not None:
                    raise ErroFinanceiro("Este vínculo já foi renovado", 409, "JA_RENOVADO")

                if pagamento:
                    # Não deixa pagar o ciclo novo pulando uma parcela em aberto.
                    FinanceiroPlanosModel._recusar_se_ha_parcelas_abertas(cursor, aluno_id)
                    recebido_em = (pagamento["resolver_recebido_em"]()
                                   if pagamento["resolver_recebido_em"] else None)

                novo_plano_id = plano_id or vinculo["plano_id"]
                cursor.execute("SELECT ativo FROM public.planos WHERE id = %s", (novo_plano_id,))
                plano = cursor.fetchone()
                if plano is None:
                    raise ErroFinanceiro("Plano não encontrado", 404)
                if not plano["ativo"]:
                    raise ErroFinanceiro(
                        "O plano está inativo. Escolha um plano ativo para renovar",
                        422, "PLANO_INATIVO"
                    )

                dia = dia_vencimento or vinculo["dia_vencimento"]
                inicio_em, ajustado = calcular_inicio(vinculo["fim_em"], dia)
                try:
                    contrato = FinanceiroModel.contratar_aluno_no_cursor(
                        cursor, aluno_id, novo_plano_id, inicio_em, dia
                    )
                except ContratoSobreposto as erro:
                    raise ErroFinanceiro(str(erro), 409, "JA_RENOVADO") from None
                contrato["inicio_ajustado"] = ajustado
                contrato["renovado_de"] = vinculo_id
                if pagamento:
                    recibo = FinanceiroPlanosModel._pagar_ciclo(
                        cursor, aluno_id, contrato, pagamento, recebido_em
                    )
            connection.commit()
            if pagamento:
                return {**contrato, "contrato": contrato, "pagamento": recibo}
            return contrato
        except UniqueViolation:
            connection.rollback()
            if pagamento and pagamento["chave"]:
                with connection.cursor() as cursor:
                    repetida = FinanceiroPlanosModel._renovacao_repetida(
                        cursor, aluno_id, vinculo_id, pagamento, inicio_natural
                    )
                connection.rollback()
                if repetida is not None:
                    return repetida
            raise
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
