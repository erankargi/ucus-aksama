"""Oracle bağlantısı. Bilgiler ortam değişkenlerinden gelir, koda yazılmaz."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import oracledb

oracledb.defaults.fetch_decimals = False


def ayarlar() -> dict[str, Any]:
    return {
        "user": os.environ["APP_USER"],
        "password": os.environ["APP_USER_PASSWORD"],
        "dsn": os.environ.get("ORACLE_DSN", "localhost:1521/FREEPDB1"),
    }


def havuz_ac() -> oracledb.ConnectionPool:
    return oracledb.create_pool(
        **ayarlar(), min=1, max=10, increment=1, getmode=oracledb.POOL_GETMODE_TIMEDWAIT, wait_timeout=15_000
    )


@contextmanager
def islem(havuz: oracledb.ConnectionPool) -> Iterator[oracledb.Connection]:
    """Hepsi ya da hiçbiri: hata olursa yapılan her değişiklik geri alınır."""
    with havuz.acquire() as b:
        try:
            yield b
            b.commit()
        except BaseException:
            b.rollback()
            raise


def satirlar(b: oracledb.Connection, sorgu: str, /, **deger: Any) -> list[dict[str, Any]]:
    with b.cursor() as c:
        c.execute(sorgu, deger)
        adlar = [s[0].lower() for s in c.description or []]
        return [dict(zip(adlar, map(_cevir, satir), strict=True)) for satir in c]


def _cevir(deger: Any) -> Any:
    # Veritabanındaki bütün zamanlar UTC
    return deger.replace(tzinfo=UTC) if isinstance(deger, datetime) else deger


def utc(zaman: datetime) -> datetime:
    """Oracle DATE için: UTC'ye çevrilmiş, saat dilimi bilgisi olmayan zaman."""
    return zaman.astimezone(UTC).replace(tzinfo=None, microsecond=0)
