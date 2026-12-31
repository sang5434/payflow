import httpx
import pytest_asyncio
from sqlalchemy import text

from app.db import engine, init_db
from app.main import app


@pytest_asyncio.fixture(scope="session", autouse=True)
async def setup_database():
    await init_db()
    yield
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def clean_tables():
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "TRUNCATE TABLE webhook_events, ledger_entries, credit_holds, payments, wallets "
                "RESTART IDENTITY CASCADE"
            )
        )
    yield


@pytest_asyncio.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

