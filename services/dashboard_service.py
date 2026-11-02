from config.database import get_connection
from datetime import datetime, timedelta
from models.turmas_aluno_model import TurmasAlunoModel
from services.token_reagendamento_service import obter_fuso_sao_paulo


class DashboardService:

    @staticmethod
    def get_dashboard():
        try:
            proximas_aulas = DashboardService.get_proximas_aulas()
            total_turmas = DashboardService.get_total_aulas()
            return {
                "success": True,
                "data": {
                    "alunos_presentes": DashboardService.get_total_alunos(),
                    "aulas_hoje": len(proximas_aulas),
                    "turmas_hoje": len(proximas_aulas),
                    "em_andamento": min(len(proximas_aulas), 1),
                    "frequencias_media": DashboardService.get_media_frequencias(),
                    "semana_frequencias": DashboardService.get_semana_frequencias(),
                    "today_classes": proximas_aulas,
                    "total_alunos": DashboardService.get_total_alunos(),
                    "total_aulas": total_turmas,
                    "total_turmas": total_turmas,
                    "total_alunos_com_falta": DashboardService.get_total_alunos_com_falta(),
                }
            }
        except Exception as e:
            raise Exception(f"Erro ao obter dados do dashboard: {str(e)}")

    @staticmethod
    def get_proximas_aulas():
        hoje = datetime.now(obter_fuso_sao_paulo()).date()
        agenda_turmas = TurmasAlunoModel.resolver_agenda_por_data(hoje) or []
        return [
            {
                "id": t.get("id"),
                "turma_id": t.get("id"),
                "title": t.get("nome", "Turma"),
                "teacher": f"Professor #{t.get('usuario_id', '')}",
                "time": f"{t.get('horario_inicio', '')} - {t.get('horario_fim', '')}",
                "date": str(t.get("data", hoje)),
                "students": f"{t.get('vagas_ocupadas', 0)}/{t.get('capacidade_maxima', 5)} alunos",
                "vagas_ocupadas": t.get("vagas_ocupadas", 0),
                "vagas_disponiveis": t.get("vagas_disponiveis", 5),
                "status": "lotada" if t.get("lotada") else "ativa",
            }
            for t in agenda_turmas[:5]
        ]

    @staticmethod
    def get_media_frequencias():
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT AVG(CASE WHEN presente = TRUE THEN 1 ELSE 0 END) FROM frequencias")
                row = cursor.fetchone()
                media = list(row.values())[0] if row else None
                return round(float(media) * 100) if media else 0
        except Exception:
            return 0
        finally:
            connection.close()

    @staticmethod
    def get_semana_frequencias():
        dias = ['Seg', 'Ter', 'Qua', 'Qui', 'Sex', 'Sáb', 'Dom']
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                hoje = datetime.now(obter_fuso_sao_paulo()).date()
                inicio_semana = hoje - timedelta(days=hoje.weekday())
                fim_semana = inicio_semana + timedelta(days=7)
                cursor.execute("""
                    SELECT ((EXTRACT(DOW FROM data_presenca)::int + 6) % 7) + 1 as dia,
                           COUNT(*) as total
                    FROM frequencias
                    WHERE presente = TRUE
                      AND data_presenca >= %s
                      AND data_presenca < %s
                    GROUP BY EXTRACT(DOW FROM data_presenca)::int
                """, (inicio_semana, fim_semana))
                contagem = {i: 0 for i in range(1, 8)}
                for row in cursor.fetchall():
                    contagem[row.get('dia', 0)] = row.get('total', 0)

                max_valor = max(contagem.values()) or 1
                return [
                    {"day": nome, "value": (contagem.get(i, 0) / max_valor) * 80 + 20}
                    for i, nome in enumerate(dias, start=1)
                ]
        except Exception:
            return [{"day": d, "value": 20.0} for d in dias]
        finally:
            connection.close()

    @staticmethod
    def get_total_alunos():
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT COUNT(*) as total FROM alunos")
                row = cursor.fetchone()
                return row.get('total', 0) if row else 0
        finally:
            connection.close()

    @staticmethod
    def get_total_aulas():
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT COUNT(*) as total FROM public.turmas WHERE ativo = TRUE")
                row = cursor.fetchone()
                return row.get('total', 0) if row else 0
        finally:
            connection.close()

    @staticmethod
    def get_total_alunos_com_falta():
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT COUNT(*) as total FROM frequencias WHERE presente = FALSE")
                row = cursor.fetchone()
                return row.get('total', 0) if row else 0
        finally:
            connection.close()
