"""myAISky FastAPI 메인 앱.

실행 (프로젝트 루트에서)
    run.bat                                              # 권장
    python -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
"""
import sys
from pathlib import Path
from typing import List, Optional

# `python backend/main.py` 로 직접 실행해도 `backend` 패키지를 찾도록 프로젝트 루트를 경로에 추가
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import uvicorn  # noqa: E402
from fastapi import FastAPI, Query  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from backend.database import fetch_logs, init_db, insert_log  # noqa: E402
from backend.weather import get_current_weather  # noqa: E402

FRONTEND_DIR = ROOT_DIR / "frontend"

app = FastAPI(title="myAISky", version="0.2.0")

# 이미지는 frontend/images 에서 /images/... 경로로 제공 (index.html 의 배경 경로와 일치)
app.mount("/images", StaticFiles(directory=str(FRONTEND_DIR / "images")), name="images")


class WeatherResponse(BaseModel):
    city: str
    temperature: Optional[float]  # 수신 실패 시 None
    condition: str
    source: str                   # "kma" | "cache"(마지막 성공 데이터) | "fallback"(수신 실패, 데이터 없음)
    updated_at: str
    log_id: Optional[int] = None  # DB에 저장된 경우 해당 id


class WeatherLog(BaseModel):
    id: int
    temperature: float
    condition: str
    timestamp: str


@app.on_event("startup")
def on_startup() -> None:
    init_db()  # backend/weather_logs.db 가 없으면 자동 생성


@app.get("/", include_in_schema=False)
def dashboard() -> FileResponse:
    """대시보드 페이지 (frontend/index.html)."""
    return FileResponse(str(FRONTEND_DIR / "index.html"))


@app.get("/api/weather", response_model=WeatherResponse)
def api_weather(refresh: bool = False) -> WeatherResponse:
    """현재 날씨를 조회해 반환한다. 새로 조회한 정상 데이터는 DB에 저장한다.

    refresh=true 이면 캐시를 무시하고 외부 API를 다시 호출한다.
    """
    data, fresh = get_current_weather(force=refresh)
    log_id = None
    if fresh and data["temperature"] is not None:
        try:
            log_id = insert_log(data["temperature"], data["condition"], data["updated_at"])
        except Exception as exc:  # DB 오류(잠금 등)가 대시보드 응답을 막지 않도록 한다
            print("[db] 날씨 기록 저장 실패:", type(exc).__name__, exc)
    return WeatherResponse(**data, log_id=log_id)


@app.get("/api/weather/logs", response_model=List[WeatherLog])
def api_weather_logs(limit: int = Query(50, ge=1, le=500)) -> List[dict]:
    """DB에 저장된 날씨 기록을 최신순으로 조회한다 (limit: 1~500)."""
    return fetch_logs(limit)


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
