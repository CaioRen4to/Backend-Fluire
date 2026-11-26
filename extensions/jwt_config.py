from flask_jwt_extended import JWTManager

jwt = JWTManager()


def init_jwt(app):
    from extensions.perfis import registrar_verificacao_de_conta

    jwt.init_app(app)
    registrar_verificacao_de_conta(jwt)
