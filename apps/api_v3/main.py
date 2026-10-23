"""v3 API 入口；当前只提供健康检查，业务路由在后续阶段实现。"""

from fastapi import FastAPI

app = FastAPI(title="Decision Hub v3 API", version="0.1.0")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


def run() -> None:
    import uvicorn

    uvicorn.run("apps.api_v3.main:app", host="127.0.0.1", port=8050)
