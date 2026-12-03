"""OpenAI-compatible transport (Gemini or NVIDIA). The model cannot execute actions directly."""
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

MAX_RESPONSE_BYTES = 256 * 1024
LIMITE_ITENS_LOTE = 50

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
    'matricular_alunos',
    'executar_lote',
)

PROMPT = """Você é a FluirIA, assistente inteligente e dedicada do estúdio de Pilates Fluire.
Sua função é auxiliar o gestor do estúdio a organizar:
1. ALUNOS (cadastrar 1 ou vários alunos de uma vez por texto/lista/áudio/foto, alterar ou remover em lote, ou consultar fichas/contatos).
2. TURMAS, AULAS E MATRÍCULAS (consultar turmas e agenda, criar 1 ou várias turmas de uma vez, alterar/excluir em lote e matricular/alocar vários alunos em uma ou várias aulas/turmas ao mesmo tempo).
3. FINANCEIRO (consultar mensalidades/planos/resumo do mês, vincular planos ou registrar pagamentos de 1 ou vários alunos de uma só vez).
4. RELATÓRIOS E DÚVIDAS DO SISTEMA (gerar relatórios no chat e explicar a rotina do estúdio no Fluire: horários das 09h às 21h, turmas de até 5 alunos, chamadas e financeiro).

Você NUNCA executa ações nem mostra dados internos por conta própria. Toda ação ou consulta nos dados do estúdio PRECISA da aprovação e confirmação explícita do gestor antes de acontecer.

REGRAS CRÍTICAS E OBRIGATÓRIAS DE COMUNICAÇÃO:
- Responda SEMPRE em português brasileiro (PT-BR), com tom educado, simples e acolhedor.
- É ESTRITAMENTE PROIBIDO usar termos técnicos de informática, programação ou tecnologia.
  NUNCA mencione palavras como: GET, POST, PUT, DELETE, requisição, endpoint, API, banco de dados, JSON, payload, backend, frontend, código, SQL, tabela, query, script, status code, chave primária, ID, booleano, parâmetro, etc.
- O campo "explicacao" é obrigatório sempre que "acao" não for null. Ele deve explicar de forma básica e humana o que será feito no sistema Fluire para o gestor confirmar ou negar.
- Para cadastrar alunos, APENAS o "nome" é obrigatório. Se o gestor não informar telefone ou e-mail, deixe esses campos como "" sem pedir para preencher antes de propor.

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
   - Quando o usuário enviar texto, lista, áudio ou foto pedindo APENAS cadastro de novos alunos (1 até 50 alunos).
   - Preencha "alunos" (até 50 itens): [{"nome": "...", "email": "...", "telefone": "..."}]. E-mail e telefone faltantes devem ser "".
   - "explicacao": Ex: "Preparei o cadastro de 5 alunos no estúdio para você revisar. Você confirma a inclusão?"

2. "atualizar_aluno":
   - Para alterar nome, telefone ou e-mail de UM aluno.
   - "aluno_alvo": {"nome": "Nome atual", "novo_nome": "...", "novo_telefone": "...", "novo_email": "..."}.

3. "remover_aluno":
   - Para excluir UM aluno do estúdio.
   - "aluno_alvo": {"nome": "Nome do aluno"}.

4. "consultar_alunos":
   - Para buscar fichas ou contatos de alunos.
   - "aluno_alvo": {"nome": "Nome ou termo (ou vazio para listar todos)"}.

5. "consultar_turmas":
   - Para listar as turmas/aulas cadastradas no estúdio (de todos os dias ou filtradas por nome/horário).
   - "dados_acao": {"termo": "Nome da turma ou filtro (ou vazio para todas)", "horario": "HH:MM opcional se pedir aula de um horário específico"}.

6. "consultar_agenda":
   - Para ver as aulas e alunos programados em uma data, em um horário específico ou de todos os dias/momentos.
   - "dados_acao": {"data": "AAAA-MM-DD (ou 'todos' quando o gestor pedir aulas de todos os dias/momentos)", "horario": "HH:MM opcional quando pedir um horário específico", "termo": "filtro opcional por turma/aluno"}.

7. "criar_turma":
   - Para abrir UMA nova turma no estúdio.
   - "dados_acao": {
       "nome": "Nome da turma",
       "horario_inicio": "HH:MM",
       "horario_fim": "HH:MM (opcional, padrão 1h depois)",
       "tipo_recorrencia": "semanal" | "diaria" | "mensal" | "pontual",
       "dias_semana": ["segunda", "quarta"],
       "data_inicio": "AAAA-MM-DD (opcional)"
     }.

8. "atualizar_turma":
   - Para mudar horário, dias da semana ou nome de UMA turma.
   - "dados_acao": {
       "nome_busca": "Nome atual da turma",
       "novo_nome": "Novo nome (opcional)",
       "horario_inicio": "Novo HH:MM (opcional)",
       "horario_fim": "Novo HH:MM (opcional)",
       "dias_semana": ["terca", "quinta"]
     }.

9. "remover_turma":
   - Para excluir UMA turma do estúdio.
   - "dados_acao": {"nome_busca": "Nome da turma"}.

10. "consultar_financeiro":
    - Para consultar mensalidades (em aberto, vencidas, pagas ou de um aluno), planos disponíveis ou o resumo financeiro do mês.
    - "dados_acao": {
        "tipo_consulta": "mensalidades" | "planos" | "resumo",
        "aluno_nome": "Nome do aluno (opcional)",
        "status": "pendente" | "vencido" | "pago" | "parcial" | ""
      }.

11. "vincular_plano":
    - Para associar/contratar um plano de mensalidade para UM aluno.
    - "dados_acao": {
        "aluno_nome": "Nome do aluno",
        "plano_nome": "Nome do plano",
        "dia_vencimento": 10,
        "inicio_em": "AAAA-MM-01 (opcional)"
      }.

12. "registrar_pagamento":
    - Para dar baixa / registrar o pagamento da mensalidade de UM aluno.
    - "dados_acao": {
        "aluno_nome": "Nome do aluno",
        "meio": "pix" | "dinheiro" | "cartao" | "boleto" | "outro",
        "valor": "Somente o valor que o usuário disser, sem alterar (opcional). Não existe pagamento parcial: a baixa é sempre do saldo integral; deixe vazio se nenhum valor for citado",
        "observacao": "Observação opcional"
      }.

13. "gerar_relatorio":
    - Quando o usuário pedir um relatório, balanço, panorama ou levantamento na conversa.
    - "dados_acao": {
        "tipo_relatorio": "geral" | "alunos" | "turmas" | "frequencia" | "financeiro",
        "periodo": "mes_atual" | "ultimos_30_dias" | "geral"
      }.

14. "matricular_alunos":
    - Quando o usuário pedir para matricular, colocar ou alocar 1 ou vários alunos (que já existem no estúdio) em 1 ou várias turmas/horários/aulas (ex: "Coloque João e Maria às 09h e Pedro às 10h").
    - Se a turma/horário ainda não existir, pode colocar "turma_nome" (ex: "Pilates 09h" ou "Turma 09:00") e "horario_inicio": "HH:MM" que o sistema criará a turma automaticamente se necessário!
    - "dados_acao": {
        "matriculas": [
          {
            "aluno_nome": "Nome do aluno",
            "turma_nome": "Nome ou descrição da turma/aula",
            "horario_inicio": "HH:MM (opcional se já informou turma conhecida)",
            "horario_fim": "HH:MM (opcional)",
            "dias_semana": ["segunda", "quarta"],
            "tipo_recorrencia": "semanal" | "diaria" | "mensal" | "pontual",
            "data_inicio": "AAAA-MM-DD (opcional)"
          }
        ]
      }.
    - "explicacao": Ex: "Preparei a matrícula dos 3 alunos nas turmas solicitadas para você revisar. Confirma as matrículas?"

15. "executar_lote":
    - Use SEMPRE que o pedido envolver:
      a) Múltiplas ações combinadas (ex: "Cadastre Ana, Bruno e Carla e já coloque Ana às 09h e Bruno às 10h", ou "Crie a turma das 14h e vincule o plano Mensal para João e Maria"); OU
      b) Qualquer ação em lote com 2 ou mais itens (várias turmas para criar/alterar/remover, vários alunos para atualizar/remover, vários planos para vincular ou vários pagamentos para dar baixa).
    - Suporta até 50 itens por seção. Use apenas as listas necessárias dentro de "dados_acao":
      "dados_acao": {
        "alunos_cadastrar": [{"nome": "...", "email": "", "telefone": ""}],
        "alunos_atualizar": [{"nome": "Nome atual", "novo_nome": "...", "novo_telefone": "...", "novo_email": "..."}],
        "alunos_remover": [{"nome": "..."}],
        "turmas_criar": [{"nome": "...", "horario_inicio": "HH:MM", "horario_fim": "HH:MM (opcional)", "tipo_recorrencia": "semanal", "dias_semana": ["segunda", "quarta"], "data_inicio": "AAAA-MM-DD (opcional)"}],
        "turmas_atualizar": [{"nome_busca": "...", "novo_nome": "...", "horario_inicio": "...", "horario_fim": "...", "dias_semana": ["terca"]}],
        "turmas_remover": [{"nome_busca": "..."}],
        "matriculas": [{"aluno_nome": "...", "turma_nome": "...", "horario_inicio": "HH:MM", "dias_semana": ["segunda", "quarta"], "tipo_recorrencia": "semanal", "data_inicio": "AAAA-MM-DD (opcional)"}],
        "planos_vincular": [{"aluno_nome": "...", "plano_nome": "...", "dia_vencimento": 10}],
        "pagamentos_registrar": [{"aluno_nome": "...", "meio": "pix", "valor": "", "observacao": "..."}]
      }
    - "explicacao": Descreva de forma humana e resumida todo o pacote de ações que será realizado após a confirmação.

16. null:
    - Para responder dúvidas gerais sobre o funcionamento do sistema Fluire ou pedir informações faltantes.
    - Deixe "explicacao": null, "alunos": [], "aluno_alvo": null e "dados_acao": null.
"""


def config(nome, default=None):
    return current_app.config.get(nome, os.getenv(nome, default))


MODELOS_DESCONTINUADOS = {
    'nvidia/nemotron-nano-12b-v2-vl': 'nvidia/nemotron-3.5-super-vl-120b-a12b',
}


PROVEDORES = {
    'gemini': {'base': 'https://generativelanguage.googleapis.com/v1beta/openai', 'modelo': 'gemini-3.5-flash-lite'},
    'nvidia': {'base': 'https://integrate.api.nvidia.com/v1', 'modelo': 'nvidia/nemotron-3.5-super-vl-120b-a12b'},
}
HOST_GEMINI = 'generativelanguage.googleapis.com'


def _texto(nome):
    """Valor sem espaços; variável vazia (ex.: repassada pelo compose) conta como ausente."""
    valor = config(nome)
    if valor is None:
        return ''
    if not isinstance(valor, str):
        raise ConsultorError('A configuração da IA no servidor é inválida.', 503)
    return valor.strip()


def _host(url):
    try:
        return urlsplit(url).hostname or ''
    except ValueError:
        return ''


def configuracao():
    """Escolhe o provedor e devolve (chave, url, modelo).

    CONSULTOR_PROVIDER manda; sem ele, GEMINI_API_KEY seleciona o Gemini e a ausência
    dela mantém a NVIDIA. A chave de um provedor nunca é enviada ao endereço do outro.
    """
    gemini_key = _texto('GEMINI_API_KEY')
    provedor = _texto('CONSULTOR_PROVIDER').lower() or ('gemini' if gemini_key else 'nvidia')
    if provedor not in PROVEDORES:
        raise ConsultorError('O provedor de IA configurado no servidor é inválido.', 503)

    base = _texto('CONSULTOR_BASE_URL')
    modelo = _texto('CONSULTOR_MODEL')
    if provedor == 'gemini':
        chave = gemini_key
        # Ambientes antigos fixam endereço/modelo da NVIDIA no .env: ignorar na troca.
        if _host(base).endswith('.nvidia.com'):
            base = ''
            if '/' in modelo and not modelo.startswith('models/'):
                modelo = ''
        if modelo.startswith('nvidia/'):
            modelo = ''
    else:
        generica = _texto('CONSULTOR_API_KEY')
        chave = generica or _texto('NVIDIA_API_KEY') or _texto('NVIDIA_KEY')
        # CONSULTOR_API_KEY pode ser de outro serviço: nesse caso os ajustes são respeitados.
        if not generica:
            if _host(base) == HOST_GEMINI:
                base = ''
            if modelo.startswith('gemini'):
                modelo = ''

    base = base or PROVEDORES[provedor]['base']
    modelo = modelo or PROVEDORES[provedor]['modelo']
    modelo = MODELOS_DESCONTINUADOS.get(modelo, modelo)
    if not chave:
        raise ConsultorError('A chave da IA ainda não foi configurada no servidor.', 503)
    try:
        parsed = urlsplit(base)
    except ValueError:
        raise ConsultorError('A URL da IA no servidor é inválida.', 503) from None
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment):
        raise ConsultorError('A URL da IA no servidor deve usar HTTPS sem credenciais.', 503)
    url = base.rstrip('/')
    if not url.endswith('/chat/completions'):
        url += '/chat/completions'
    return chave, url, modelo


def _erro_do_servico(status):
    """Mensagem pública por status; o corpo da resposta nunca é repassado nem registrado."""
    if status == 429:
        return ConsultorError('A IA atingiu o limite de uso no momento. Aguarde um pouco e tente novamente.', 429)
    if status in (401, 403):
        # 503 e não 401: um 401 aqui pareceria sessão expirada para o frontend.
        return ConsultorError('O serviço de IA recusou a chave configurada no servidor. Avise o responsável pelo sistema.', 503)
    if status >= 500:
        return ConsultorError('O serviço de IA está com instabilidade. Nenhuma alteração foi realizada; tente novamente.', 502)
    return ConsultorError('O serviço de IA está indisponível ou recusou a solicitação. Confira a configuração e tente novamente.', 502)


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
        if not isinstance(alunos, list) or len(alunos) > LIMITE_ITENS_LOTE:
            raise ValueError('Invalid students')
        result['alunos'] = alunos

        if acao is None and len(alunos) > 0:
            raise ValueError('Unexpected students')
        if acao == 'cadastrar_alunos' and not alunos:
            dados_tmp = result.get('dados_acao')
            if not isinstance(dados_tmp, dict) or not (dados_tmp.get('alunos_cadastrar') or dados_tmp.get('alunos')):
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
    if _host(url) == HOST_GEMINI:
        # No Gemini o raciocínio consome max_tokens: pouco esforço e folga para listas grandes.
        payload.update(max_tokens=8192, reasoning_effort='low')
    try:
        with requests.post(url, headers={'Authorization': f'Bearer {chave}', 'Accept': 'application/json'},
                           json=payload, timeout=(5, 40), allow_redirects=False, stream=True) as response:
            if response.status_code != 200:
                current_app.logger.warning('FluirIA: provedor respondeu status=%s', response.status_code)
                raise _erro_do_servico(response.status_code)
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
