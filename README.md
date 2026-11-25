# Backend-Fluire

Backend Flask da Fluire e automação de cobranças por WhatsApp com n8n e Evolution API.

## Desenvolvimento local

Requisitos: Git, Python 3.13 e acesso a um PostgreSQL **de desenvolvimento**.

1. Crie e ative o ambiente virtual:

   ```powershell
   python -m venv venv
   .\venv\Scripts\Activate.ps1      # Windows (PowerShell)
   # source venv/bin/activate       # Linux/macOS
   ```

2. Instale as dependências (aplicação e testes):

   ```bash
   pip install -r requirements-dev.txt
   ```

3. Copie o exemplo de configuração (não sobrescreva um `.env` já preenchido):

   ```powershell
   Copy-Item .env.example .env      # Windows (PowerShell)
   # cp -n .env.example .env        # Linux/macOS
   ```

   Preencha `DATABASE_URL`, `JSECRET_KEY` e `REAGENDAMENTO_SECRET_KEY`. As demais
   variáveis só são necessárias para as integrações correspondentes.

4. Inicie a API com `python app.py` e confira `GET http://127.0.0.1:5000/health`
   (resposta `{"status":"ok"}`). Esta rota não testa a conexão com o banco.

   `python app.py` escuta em todas as interfaces (`0.0.0.0`). O modo debug só liga com
   `FLASK_DEBUG=1`. Use apenas em rede confiável e nunca em produção.

5. Rode os testes, na raiz do repositório:

   ```bash
   python -m pytest tests
   ```

O frontend Vite roda em `http://localhost:5173` e encaminha as chamadas `/api`
para o backend, evitando que a aplicação precise conhecer duas origens no navegador.

O workflow exportado do n8n está em `artifacts/Fluire-cobranca-diaria-n8n.json`.

## Banco de dados e migrações

- As migrações em `migrations/` são arquivos SQL aplicados manualmente, em ordem de
  nome. A aplicação não as executa sozinha.
- Elas **não criam o banco do zero**: tabelas base (como `alunos`, `usuarios` e
  `planos`) não estão no repositório. Peça à equipe um banco de desenvolvimento com
  o esquema base e dados fictícios.
- Leia cada arquivo antes de aplicar; há migrações que removem estruturas antigas.
- **Nunca** aponte o `.env` local para o banco de produção, nem rode testes
  destrutivos ou migrações experimentais nele.

## Preparação para Oracle Cloud

Os arquivos `Dockerfile`, `compose.oracle.yml`, `.env.oracle.example` e
`deployment/Caddyfile` descrevem a implantação. O Compose não deve ser iniciado
sem preencher um `.env.oracle` privado, configurar DNS/HTTPS do backend e combinar com a equipe
um corte sem envios duplicados.
