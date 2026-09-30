from datetime import date, datetime, time

from flask.json.provider import DefaultJSONProvider


class FluireJSONProvider(DefaultJSONProvider):
    """Representa datas e horarios do PostgreSQL em formatos aceitos pelo frontend."""

    @staticmethod
    def default(value):
        if isinstance(value, (datetime, date, time)):
            return value.isoformat()
        return DefaultJSONProvider.default(value)
