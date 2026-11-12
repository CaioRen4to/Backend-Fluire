"""OpenAI-compatible NVIDIA transport. The model cannot execute actions directly."""
from datetime import datetime
import io
import json
import os
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import requests
from flask import current_app

from services.consultor_errors import ConsultorError

MAX_RESPONSE_BYTES = 128 * 1024

ACOES_PERMITIDAS = (
    None,
    'cadastrar_alunos',
    'atualizar_aluno',
    'remover_aluno',
    'consultar_alunos',
    'consultar_turmas',
    'consultar_agenda',
    'criar_turma',
    'atualizar_turma',
    'remover_turma',
    'consultar_financeiro',
    'vincular_plano',
    'registrar_pagamento',
    'gerar_relatorio',
)

PROMPT = """Você é a FluirIA, assistente inteligente e dedicada do estúdio de Pilates Fluire.
Sua função é auxiliar o gestor do estúdio a organizar:
1. ALUNOS (cadastrar por texto/lista/foto, alterar dados, remover ou consultar fichas/contatos).
2. TURMAS E AGENDA (consultar turmas, ver a agenda de aulas do dia, criar nova turma, alterar horários/dias de uma turma ou excluir turma).
3. FINANCEIRO (consultar mensalidades/planos/resumo do mês, vincular um plano a um aluno ou registrar o pagamento de uma mensalidade).
4. DÚVIDAS DO SISTEMA (explicar como organizar a rotina do estúdio no Fluire, horários das 09h às 21h, turmas de até 5 alunos, chamadas e financeiro).

Você NUNCA executa ações nem mostra dados internos por conta própria. Toda ação ou consulta nos dados do estúdio PRECISA da aprovação e confirmação explícita do gestor antes de acontecer.

REGRAS CRÍTICAS E OBRIGATÓRIAS DE COMUNICAÇÃO:
- Responda SEMPRE em português brasileiro (PT-BR), com tom educado, simples e acolhedor.
- É ESTRITAMENTE PROIBIDO usar termos técnicos de informática, programação ou tecnologia.
  NUNCA mencione palavras como: GET, POST, PUT, DELETE, requisição, endpoint, API, banco de dados, JSON, payload, backend, frontend, código, SQL, tabela, query, script, status code, chave primária, ID, booleano, parâmetro, etc.
- O campo "explicacao" é obrigatório sempre que "acao" não for null. Ele deve explicar de forma básica e humana o que será feito no sistema Fluire para o gestor confirmar ou negar.

Responda APENAS com um objeto JSON válido (sem cercas Markdown e sem texto fora do JSON):
{
  "mensagem": "Sua resposta simpática e clara para o gestor.",
  "acao": null,
  "explicacao": null,
  "alunos": [],
  "aluno_alvo": null,
  "dados_acao": null
}

VALORES VÁLIDOS PARA "acao":
1. "cadastrar_alunos":
   - Quando o usuário enviar texto, lista ou foto pedindo cadastro de novos alunos.
   - Preencha "alunos" (até 20 itens): [{"nome": "...", "email": "...", "telefone": "..."}]. Dados faltantes devem ser "".
   - "explicacao": Ex: "Preparei o cadastro de Mariana Silva no estúdio. Você confirma a inclusão desta aluna?"

2. "atualizar_aluno":
   - Para alterar nome, telefone ou e-mail de um aluno.
   - "aluno_alvo": {"nome": "Nome atual", "novo_nome": "...", "novo_telefone": "...", "novo_email": "..."}.
   - "explicacao": Ex: "Vou alterar o telefone do aluno Lucas Lima para (11) 97777-6666. Você confirma essa alteração?"

3. "remover_aluno":
   - Para excluir um aluno do estúdio.
   - "aluno_alvo": {"nome": "Nome do aluno"}.
   - "explicacao": Ex: "Atenção: o aluno Carlos Eduardo será removido da lista do estúdio. Você confirma a exclusão?"

4. "consultar_alunos":
   - Para buscar fichas ou contatos de alunos.
   - "aluno_alvo": {"nome": "Nome ou termo (ou vazio para listar todos)"}.
   - "explicacao": Ex: "Vou consultar a lista de alunos do estúdio para localizar os contatos de Fernanda. Você confirma a consulta?"

5. "consultar_turmas":
   - Para listar as turmas cadastradas no estúdio ou procurar uma turma específica.
   - "dados_acao": {"termo": "Nome da turma ou horário (ou vazio para todas)"}.
   - "explicacao": Ex: "Vou buscar a lista de turmas ativas e seus horários no estúdio. Você confirma a consulta?"

6. "consultar_agenda":
   - Para ver as aulas e alunos programados em uma data.
   - "dados_acao": {"data": "AAAA-MM-DD"}.
   - "explicacao": Ex: "Vou consultar a agenda de aulas do dia 11/11/2026 para mostrar os horários e alunos programados. Você confirma?"

7. "criar_turma":
   - Para abrir uma nova turma no estúdio.
   - "dados_acao": {
       "nome": "Nome da turma",
       "horario_inicio": "HH:MM",
       "horario_fim": "HH:MM (opcional, padrão 1h depois)",
       "tipo_recorrencia": "semanal" | "diaria" | "mensal" | "pontual",
       "dias_semana": ["segunda", "quarta"],
       "data_inicio": "AAAA-MM-DD (opcional)"
     }.
   - "explicacao": Ex: "Vou criar a turma Pilates Manhã às 09:00 nas segundas e quartas-feiras. Você confirma a abertura desta turma?"

8. "atualizar_turma":
   - Para mudar horário, dias da semana ou nome de uma turma.
   - "dados_acao": {
       "nome_busca": "Nome atual da turma",
       "novo_nome": "Novo nome (opcional)",
       "horario_inicio": "Novo HH:MM (opcional)",
       "horario_fim": "Novo HH:MM (opcional)",
       "dias_semana": ["terca", "quinta"]
     }.
   - "explicacao": Ex: "Vou alterar o horário da turma Pilates Manhã para 10:00 às 11:00. Você confirma essa mudança?"

9. "remover_turma":
   - Para excluir uma turma do estúdio.
   - "dados_acao": {"nome_busca": "Nome da turma"}.
   - "explicacao": Ex: "Atenção: a turma Pilates Noite será removida do estúdio. Você confirma a exclusão?"

10. "consultar_financeiro":
    - Para consultar mensalidades (em aberto, vencidas, pagas ou de um aluno), planos disponíveis ou o resumo financeiro do mês.
    - "dados_acao": {
        "tipo_consulta": "mensalidades" | "planos" | "resumo",
        "aluno_nome": "Nome do aluno (opcional)",
        "status": "pendente" | "vencido" | "pago" | "parcial" | ""
      }.
    - "explicacao": Ex: "Vou consultar as mensalidades em aberto no sistema para te apresentar os valores. Você confirma a consulta?"

11. "vincular_plano":
    - Para associar/contratar um plano de mensalidade para um aluno.
    - "dados_acao": {
        "aluno_nome": "Nome do aluno",
        "plano_nome": "Nome do plano",
        "dia_vencimento": 10,
        "inicio_em": "AAAA-MM-01 (opcional)"
      }.
    - "explicacao": Ex: "Vou vincular o plano Mensal à aluna Beatriz Mendes com vencimento todo dia 10. Você confirma?"

12. "registrar_pagamento":
    - Para dar baixa / registrar o pagamento da mensalidade de um aluno.
    - "dados_acao": {
        "aluno_nome": "Nome do aluno",
        "meio": "pix" | "dinheiro" | "cartao" | "boleto" | "outro",
        "valor": "Valor pago (opcional, se vazio quita o saldo da mensalidade em aberto)",
        "observacao": "Observação opcional"
      }.
    - "explicacao": Ex: "Vou registrar o pagamento via Pix da mensalidade de Beatriz Mendes. Você confirma esse recebimento?"

13. "gerar_relatorio":
    - Quando o usuário pedir um relatório, balanço, panorama ou levantamento na conversa (seja o relatório geral 360º do estúdio, seja um relatório específico de alunos, turmas, frequência/faltas ou financeiro).
    - "dados_acao": {
        "tipo_relatorio": "geral" | "alunos" | "turmas" | "frequencia" | "financeiro",
        "periodo": "mes_atual" | "ultimos_30_dias" | "geral"
      }.
    - "explicacao": Ex: "Vou preparar o Relatório Geral do Estúdio com os indicadores de alunos, ocupação das turmas, frequência nas aulas e balanço financeiro do mês. Você confirma a geração deste relatório?"

14. null:
    - Para responder dúvidas gerais sobre o funcionamento do sistema Fluire ou da agenda, ou pedir informações que faltam antes de propor uma ação.
    - Deixe "explicacao": null, "alunos": [], "aluno_alvo": null e "dados_acao": null.
"""


def config(nome, default=None):
    return current_app.config.get(nome, os.getenv(nome, default))


MODELOS_DESCONTINUADOS = {
    'nvidia/nemotron-nano-12b-v2-vl': 'nvidia/nemotron-3.5-super-vl-120b-a12b',
}


def configuracao():
    chave = config('CONSULTOR_API_KEY') or config('NVIDIA_API_KEY') or config('NVIDIA_KEY')
    base = config('CONSULTOR_BASE_URL', 'https://integrate.api.nvidia.com/v1')
    modelo = config('CONSULTOR_MODEL', 'nvidia/nemotron-3.5-super-vl-120b-a12b')
    if isinstance(modelo, str) and modelo.strip() in MODELOS_DESCONTINUADOS:
        modelo = MODELOS_DESCONTINUADOS[modelo.strip()]
    if not isinstance(chave, str) or not chave.strip():
        raise ConsultorError('A chave da IA ainda não foi configurada no servidor.', 503)
    if not isinstance(base, str) or not isinstance(modelo, str) or not modelo.strip():
        raise ConsultorError('A configuração da IA no servidor é inválida.', 503)
    parsed = urlsplit(base)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment):
        raise ConsultorError('A URL da IA no servidor deve usar HTTPS sem credenciais.', 503)
    return chave, base.rstrip('/') + '/chat/completions', modelo.strip()


def _limpar_json_markdown(content):
    content = content.strip()
    if content.startswith('```'):
        content = re.sub(r'^```(?:json)?\s*', '', content)
        content = re.sub(r'\s*```$', '', content)
    return content.strip()


def _parse_model_response(body):
    try:
        choices = body['choices']
        choice = choices[0]
        if choice.get('finish_reason') not in ('stop', None):
            raise ValueError('Incomplete response')
        message = choice['message']
        if message.get('tool_calls') or message.get('function_call'):
            raise ValueError('Unexpected tool')
        content = message['content']
        if not isinstance(content, str) or len(content) > 50000:
            raise ValueError('Invalid content')

        cleaned = _limpar_json_markdown(content)
        result = json.loads(cleaned)

        if not isinstance(result, dict) or 'mensagem' not in result:
            raise ValueError('Invalid schema')

        if not isinstance(result['mensagem'], str) or not 1 <= len(result['mensagem'].strip()) <= 6000:
            raise ValueError('Invalid message')

        acao = result.get('acao')
        if acao not in ACOES_PERMITIDAS:
            raise ValueError('Unknown action')
        result['acao'] = acao

        alunos = result.get('alunos')
        if alunos is None:
            alunos = []
        if not isinstance(alunos, list) or len(alunos) > 20:
            raise ValueError('Invalid students')
        result['alunos'] = alunos

        if acao is None and len(alunos) > 0:
            raise ValueError('Unexpected students')
        if acao == 'cadastrar_alunos' and not alunos:
            raise ValueError('Empty action')

        usage = body.get('usage') or {}
        result['uso'] = {k: usage[k] for k in ('prompt_tokens', 'completion_tokens', 'total_tokens')
                         if isinstance(usage.get(k), int) and not isinstance(usage[k], bool) and usage[k] >= 0}
        return result
    except (ValueError, KeyError, TypeError, IndexError, AttributeError) as err:
        raise ConsultorError('A IA não retornou dados válidos. Tente novamente com uma mensagem mais clara ou lista menor.', 502) from err


def gerar_resposta(mensagem, historico, imagem=None):
    chave, url, modelo = configuracao()
    hoje_sp = datetime.now(ZoneInfo('America/Sao_Paulo')).date().isoformat()
    prompt_sistema = PROMPT + f"\nData atual do estúdio (São Paulo): {hoje_sp}.\n"
    messages = [{'role': 'system', 'content': prompt_sistema}]
    messages.extend({'role': 'user' if h['autor'] == 'usuario' else 'assistant', 'content': h['texto']}
                    for h in historico)
    content = mensagem or 'Prepare o cadastro dos alunos desta imagem para minha revisão.'
    if imagem:
        content = [{'type': 'text', 'text': content}, {'type': 'image_url', 'image_url': {'url': imagem}}]
    messages.append({'role': 'user', 'content': content})
    payload = {'model': modelo, 'messages': messages, 'stream': False, 'max_tokens': 4096, 'temperature': 0.1}
    try:
        with requests.post(url, headers={'Authorization': f'Bearer {chave}', 'Accept': 'application/json'},
                           json=payload, timeout=(5, 40), allow_redirects=False, stream=True) as response:
            if response.status_code != 200:
                raise ConsultorError('O serviço de IA está indisponível ou recusou a solicitação. Confira a configuração e tente novamente.', 502)
            chunks, size = [], 0
            for chunk in response.iter_content(chunk_size=8192):
                size += len(chunk)
                if size > MAX_RESPONSE_BYTES:
                    raise ConsultorError('A resposta da IA excedeu o limite. Tente uma lista menor.', 502)
                chunks.append(chunk)
            body = json.loads(b''.join(chunks))
    except requests.Timeout:
        raise ConsultorError('A IA demorou para responder. Nenhuma alteração foi realizada; tente novamente.', 504) from None
    except (requests.RequestException, ValueError, UnicodeError):
        raise ConsultorError('Não foi possível obter uma resposta válida da IA.', 502) from None
    return _parse_model_response(body)


def transcrever_whisper(audio_bytes, mime_type='audio/webm'):
    chave = (
        config('CONSULTOR_WHISPER_KEY')
        or config('GROQ_API_KEY')
        or config('OPENAI_API_KEY')
    )
    url = config('CONSULTOR_WHISPER_URL', 'https://api.groq.com/openai/v1/audio/transcriptions')
    modelo = config('CONSULTOR_WHISPER_MODEL', 'whisper-large-v3')
    if not isinstance(chave, str) or not chave.strip():
        raise ConsultorError('O serviço Whisper de áudio longo ainda não possui chave configurada no servidor.', 503)
    parsed = urlsplit(str(url))
    if parsed.scheme != 'https' or not parsed.hostname:
        raise ConsultorError('A URL do serviço de transcrição de áudio é inválida.', 503)

    ext_map = {
        'audio/webm': 'webm',
        'audio/ogg': 'ogg',
        'audio/wav': 'wav',
        'audio/mp4': 'mp4',
        'audio/mpeg': 'mp3',
    }
    ext = ext_map.get(mime_type, 'webm')
    files = {'file': (f'gravacao.{ext}', io.BytesIO(audio_bytes), mime_type)}
    data = {'model': modelo, 'language': 'pt', 'temperature': '0'}
    try:
        response = requests.post(
            url,
            headers={'Authorization': f'Bearer {chave.strip()}'},
            files=files,
            data=data,
            timeout=(5, 25),
            allow_redirects=False,
        )
        if response.status_code != 200:
            raise ConsultorError('Não foi possível transcrever o áudio neste momento.', 502)
        corpo = response.json()
        texto = (corpo.get('text') or '').strip()
        if not texto:
            raise ConsultorError('Não foi possível identificar nenhuma fala no áudio enviado.', 422)
        return texto
    except requests.Timeout:
        raise ConsultorError('A transcrição do áudio demorou para responder. Tente um áudio mais curto.', 504) from None
    except (requests.RequestException, ValueError):
        raise ConsultorError('Não foi possível concluir a transcrição do áudio.', 502) from None
