# Backend-Fluire

Backend Flask da Fluire e automação de cobranças por WhatsApp com n8n e Evolution API.

## Desenvolvimento local

- Backend: `python app.py`
- Saúde: `GET /health`
- Workflow exportado: `artifacts/Fluire-cobranca-diaria-n8n.json`

Durante o desenvolvimento, o backend Flask escuta em `http://127.0.0.1:5000`.
O frontend Vite escuta em `http://localhost:5173` e encaminha as chamadas `/api`
para o backend, evitando que a aplicação precise conhecer duas origens no navegador.

## Preparação para Oracle Cloud

Os arquivos `Dockerfile`, `compose.oracle.yml`, `.env.oracle.example` e
`deployment/ORACLE_CLOUD.md` descrevem a implantação. O Compose não deve ser iniciado
sem preencher um `.env.oracle` privado, configurar DNS/HTTPS e executar o procedimento
de corte sem duplicidade documentado.
