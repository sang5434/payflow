from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import text

from app.db import engine, init_db
from app.routers import credits, mock_pg, payments


@asynccontextmanager
async def 서버_생명주기(_: FastAPI):
    await init_db()
    yield
    await engine.dispose()


app = FastAPI(
    title="PayFlow — AI SaaS 크레딧 결제·원장 API (Phase 1)",
    version="0.1.0",
    lifespan=서버_생명주기,
)

app.include_router(payments.router)
app.include_router(credits.router)
app.include_router(mock_pg.router)


@app.get("/health", tags=["시스템"], summary="서버 및 DB 연결 상태 확인")
async def 헬스체크() -> dict:
    async with engine.connect() as 연결:
        await 연결.execute(text("SELECT 1"))
    return {"status": "ok", "db": "connected"}
