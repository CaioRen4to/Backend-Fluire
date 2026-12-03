import atexit
import logging
import os
import psycopg2
import psycopg2.extensions
import psycopg2.extras
import psycopg2.pool
import threading
import time
from pathlib import Path
from typing import Any
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / '.env')


logger = logging.getLogger(__name__)

# Conexão parada há mais que isso é testada antes de ser reaproveitada: o Supabase
# (ou a rede) pode derrubá-la sem o cliente perceber.
SEGUNDOS_OCIOSA_ANTES_DE_TESTAR = 30

_pool = None
_trava_pool = threading.Lock()
_devolvida_em: dict = {}


def _parametros_conexao() -> dict:
    return {
        "dsn": os.getenv('DATABASE_URL'),
        "cursor_factory": psycopg2.extras.RealDictCursor,
        "connect_timeout": 10,
        "options": '-c statement_timeout=25000 -c lock_timeout=10000',
        "keepalives": 1,
        "keepalives_idle": 30,
        "keepalives_interval": 10,
        "keepalives_count": 3,
    }


def _inteiro_env(nome: str, padrao: int) -> int:
    try:
        return max(0, int(os.getenv(nome, padrao)))
    except ValueError:
        logger.warning("%s inválido; usando %s", nome, padrao)
        return padrao


def _obter_pool():
    """Um pool por processo, criado no primeiro uso. DB_POOL_MAX=0 desliga o pool."""
    global _pool
    with _trava_pool:
        if _pool is None:
            maximo = _inteiro_env('DB_POOL_MAX', 5)
            if not maximo:
                return None
            minimo = min(_inteiro_env('DB_POOL_MIN', 1), maximo)
            pool = psycopg2.pool.ThreadedConnectionPool(minimo, maximo, **_parametros_conexao())
            # O psycopg2 só guarda ociosas até `minconn` e fecha o resto; depois de
            # abrir as iniciais, manter até o máximo para haver reuso de fato.
            pool.minconn = maximo
            _pool = pool
        return _pool


def fechar_pool() -> None:
    """Fecha todas as conexões do pool (fim do processo e testes)."""
    global _pool
    with _trava_pool:
        pool, _pool = _pool, None
        _devolvida_em.clear()
    if pool is not None:
        pool.closeall()


atexit.register(fechar_pool)


def _responde(conexao) -> bool:
    try:
        with conexao.cursor() as cursor:
            cursor.execute("SELECT 1")
        conexao.rollback()
        return True
    except psycopg2.Error:
        return False


def _devolver(pool, conexao) -> None:
    """Devolve ao pool sem transação pendente; descarta a conexão que não se recupera."""
    descartar = bool(conexao.closed)
    if not descartar:
        try:
            ociosa = psycopg2.extensions.TRANSACTION_STATUS_IDLE
            if conexao.get_transaction_status() != ociosa:
                conexao.rollback()
                descartar = conexao.get_transaction_status() != ociosa
        except psycopg2.Error:
            descartar = True
    with _trava_pool:
        if descartar:
            _devolvida_em.pop(id(conexao), None)
        else:
            _devolvida_em[id(conexao)] = time.monotonic()
    try:
        pool.putconn(conexao, close=descartar)
    except psycopg2.pool.PoolError:  # pool já fechado
        conexao.close()


class ConexaoDoPool:
    """Conexão do pool com a interface do psycopg2: `close()` devolve em vez de fechar."""

    def __init__(self, pool, conexao):
        object.__setattr__(self, '_pool', pool)
        object.__setattr__(self, '_conexao', conexao)

    def _ativa(self):
        if self._conexao is None:
            raise psycopg2.InterfaceError("connection already closed")
        return self._conexao

    def __getattr__(self, nome):
        return getattr(self._ativa(), nome)

    def __setattr__(self, nome, valor):
        setattr(self._ativa(), nome, valor)

    @property
    def closed(self):
        return 1 if self._conexao is None else self._conexao.closed

    def __enter__(self):
        self._ativa().__enter__()
        return self

    def __exit__(self, *erro):
        # Igual ao psycopg2: o `with` encerra a transação, não a conexão.
        return self._ativa().__exit__(*erro)

    def close(self):
        conexao = self._conexao
        if conexao is None:
            return
        object.__setattr__(self, '_conexao', None)
        _devolver(self._pool, conexao)


def get_connection() -> Any:
    pool = _obter_pool()
    if pool is not None:
        try:
            # Limitado: no pior caso descarta todas as ociosas e abre uma nova.
            for _ in range(pool.maxconn + 1):
                conexao = pool.getconn()
                with _trava_pool:
                    devolvida = _devolvida_em.pop(id(conexao), None)
                recente = devolvida is None or time.monotonic() - devolvida < SEGUNDOS_OCIOSA_ANTES_DE_TESTAR
                if not conexao.closed and (recente or _responde(conexao)):
                    return ConexaoDoPool(pool, conexao)
                pool.putconn(conexao, close=True)
        except psycopg2.pool.PoolError:
            # Pool cheio (ou conexões aninhadas): conexão avulsa, como era antes,
            # em vez de falhar a requisição.
            logger.warning("Pool de conexões esgotado; abrindo conexão avulsa")
    return psycopg2.connect(**_parametros_conexao())
