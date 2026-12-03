from flask import Flask, g, request
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix
from dotenv import load_dotenv
from flask_mail import Mail
from extensions.jwt_config import init_jwt
from extensions.limiter_config import init_limiter
from config.settings import Config
from config.json_provider import FluireJSONProvider
from routes.financeiro_routes import financeiros_bp
from routes.alunos_routes import *
from routes.frequencias_routes import frequencias_bp
from routes.usuarios_routes import usuarios_bp
from routes.dashboard_routes import dashboard_bp
from routes.auditoria_routes import auditoria_bp
from routes.turmas_routes import turmas_bp
from routes.turmas_aluno_routes import turmas_aluno_bp
from routes.avaliacoes_routes import avaliacoes_bp
from routes.consultor_routes import consultor_bp
from pathlib import Path
from routes.reagendamento_routes import reagendamento_bp
import os
from time import perf_counter


load_dotenv(dotenv_path=Path(__file__).resolve().parent / ".env", override=True)
app = Flask(__name__)
# Um único proxy na frente (Caddy na Oracle ou a borda da Vercel): o IP real do cliente
# vem do último X-Forwarded-For. Sem isso, o limite de tentativas agrupa todos no IP do proxy.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
app.url_map.strict_slashes = False
app.json = FluireJSONProvider(app)
app.logger.setLevel("INFO")
# CORS_ORIGINS: lista separada por vírgula. Produção deve definir o domínio do frontend.
CORS_ORIGINS = [
    origem.strip()
    for origem in os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
    if origem.strip()
]
CORS(app, origins=CORS_ORIGINS, expose_headers=["Idempotent-Replayed"])


@app.before_request
def registrar_inicio_requisicao():
    g.inicio_requisicao = perf_counter()
    app.logger.info("HTTP início %s %s", request.method, request.url_rule.rule if request.url_rule else "<sem rota>")


@app.after_request
def registrar_fim_requisicao(response):
    inicio = getattr(g, "inicio_requisicao", None)
    duracao_ms = round((perf_counter() - inicio) * 1000) if inicio is not None else None
    app.logger.info(
        "HTTP fim %s %s status=%s duração_ms=%s",
        request.method,
        request.url_rule.rule if request.url_rule else "<sem rota>",
        response.status_code,
        duracao_ms,
    )
    return response

# configurações do JWT
app.config.from_object(Config)

# inicializa JWT
init_jwt(app)

# inicializa Rate Limiter
init_limiter(app)

# flask-mail
app.config['MAIL_SERVER'] = 'smtp.gmail.com'
app.config['MAIL_PORT'] = 587
app.config['MAIL_USE_TLS'] = True
app.config['MAIL_USERNAME'] = os.getenv('MAIL_USERNAME')
app.config['MAIL_PASSWORD'] = os.getenv('MAIL_PASSWORD')
app.config['MAIL_DEFAULT_SENDER'] = os.getenv('MAIL_USERNAME')

Pmail = Mail(app)


@app.get("/")
def index():
    return {"service": "backend-fluire", "status": "ok"}


@app.get("/health")
def health():
    return {"status": "ok"}


app.register_blueprint(alunos_bp)
app.register_blueprint(turmas_bp)
app.register_blueprint(turmas_aluno_bp)
app.register_blueprint(avaliacoes_bp)
app.register_blueprint(reagendamento_bp)
app.register_blueprint(usuarios_bp)
app.register_blueprint(frequencias_bp)
app.register_blueprint(financeiros_bp)
app.register_blueprint(dashboard_bp)
app.register_blueprint(auditoria_bp)
app.register_blueprint(consultor_bp)

@app.errorhandler(429)
def ratelimit_exceeded(e):
    return {"erro": "Muitas requisições. Tente novamente em instantes."}, 429



if __name__ == '__main__':
    app.run(debug=os.getenv("FLASK_DEBUG") == "1", host='0.0.0.0', port=5000)
