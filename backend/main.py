# ============================================================
# 파일명    : main.py
# 기능      : 크리스마스 플레이어 백엔드 서버의 진입점
#             FastAPI 애플리케이션 생성 및 전체 API 라우터 등록
# 수정일시  : 2026-12-03
# ============================================================
from fastapi import FastAPI

# FastAPI 애플리케이션 생성
app = FastAPI(
    title="Christmas Player API",
    description="크리스마스 플레이어 서버",
    version="1.0.0"
)


@app.get("/")
async def root():
    # 서버 상태 확인
    return {
        "message": "Christmas Player Server",
        "status": "running"
    }


@app.get("/health")
async def health_check():
    # 서버 정상 작동 여부 확인
    return {
        "status": "healthy"
    }
