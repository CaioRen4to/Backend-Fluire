from datetime import timedelta
import os
from dotenv import load_dotenv

load_dotenv()


class Config:
    JWT_SECRET_KEY = os.getenv('JSECRET_KEY')
    JWT_ACCESS_TOKEN_EXPIRES = timedelta(days=1)
    REAGENDAMENTO_SECRET_KEY = os.getenv('REAGENDAMENTO_SECRET_KEY')
    REAGENDAMENTO_FRONTEND_URL = os.getenv('REAGENDAMENTO_FRONTEND_URL', 'http://localhost:5173')


REAGENDAMENTO_SECRET_KEY = Config.REAGENDAMENTO_SECRET_KEY
