"""Operações de catálogo e troca/cancelamento de vínculos financeiros."""

from datetime import timedelta
from decimal import Decimal

from config.database import get_connection
from models.financeiro_model import ErroFinanceiro, primeiro_dia_outro_mes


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
    def trocar_plano(aluno_id, vinculo_id, plano_id, inicio_em, dia_vencimento):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                vinculo = FinanceiroPlanosModel._bloquear_vinculo(
                    cursor, aluno_id, vinculo_id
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
