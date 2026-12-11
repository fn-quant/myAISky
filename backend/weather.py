"""기상청(KMA) 초단기실황 API 연동. 데이터 출처: Korea Meteorological Administration (KMA)."""
import os
import time
from datetime import datetime, timedelta
from typing import Optional, Tuple
from urllib.parse import unquote

import requests

CITY_NAME = "서울"
KMA_NX, KMA_NY = 55, 127  # 기상청 동네예보 격자 좌표 (요청값)
KMA_BASE_URL = "http://apis.data.go.kr/1360000/VilageFcstInfoService_2.0"

# 인증키는 코드에 두지 않고 환경변수 KMA_SERVICE_KEY 에서만 읽는다.
# 공공데이터포털은 "인코딩된 키"(%2B 등)를 주기도 한다. requests 가 다시 인코딩하면
# 이중 인코딩되어 403/인증 오류가 나므로, 한 번 풀어서 원래 키 형태로 맞춘다.
KMA_SERVICE_KEY = unquote(os.environ.get("KMA_SERVICE_KEY", "").strip())
CACHE_SECONDS = 600   # 외부 API 호출 간격 제한 (10분)
REQUEST_TIMEOUT = 5   # 초

# 기상청 resultCode 중 인증/권한/키 문제 코드 (20: 접근거부, 30: 미등록 키, 31: 기간 만료, 32: 미등록 IP, 33: 서명 오류)
KMA_AUTH_CODES = {"20", "30", "31", "32", "33"}

# 기상청 강수형태(PTY) 코드 -> 한글 상태 (초단기실황)
KMA_PTY_CODES = {
    "1": "비", "2": "비/눈", "3": "눈",
    "5": "빗방울", "6": "빗방울/눈날림", "7": "눈날림",
}

# 기상청 하늘상태(SKY) 코드 -> 한글 상태 (초단기예보)
KMA_SKY_CODES = {"1": "맑음", "3": "구름많음", "4": "흐림"}

_cache = {"data": None, "ts": 0.0}


class KmaError(RuntimeError):
    """기상청 API 호출 실패. kind: "config" | "auth" | "http" | "api" | "format".

    메시지에는 키나 요청 URL 을 넣지 않는다 (URL 에 serviceKey 가 포함되기 때문).
    """

    def __init__(self, kind: str, detail: str):
        super().__init__(detail)
        self.kind = kind


def _kma_get(operation: str, extra_params: dict) -> list:
    """기상청 VilageFcstInfoService_2.0 호출 후 item 목록을 반환한다.

    실패 원인을 KmaError 로 구분해 발생시킨다 (403, resultCode 오류, 응답 형식 오류 등).
    """
    params = {
        "serviceKey": KMA_SERVICE_KEY,
        "pageNo": 1,
        "numOfRows": 60,
        "dataType": "JSON",
        "nx": KMA_NX,
        "ny": KMA_NY,
        **extra_params,
    }
    resp = requests.get(f"{KMA_BASE_URL}/{operation}", params=params, timeout=REQUEST_TIMEOUT)
    if resp.status_code == 403:
        raise KmaError("auth", f"{operation} HTTP 403: 키 누락/만료/미승인 또는 권한 문제 (KMA_SERVICE_KEY 확인)")
    if resp.status_code >= 400:
        raise KmaError("http", f"{operation} HTTP {resp.status_code}")
    try:
        body = resp.json()["response"]
        header = body["header"]
        code = str(header["resultCode"])
    except (ValueError, KeyError, TypeError):
        # 인증 오류는 JSON 이 아니라 XML 로 올 수 있다
        raise KmaError("format", f"{operation} 응답이 예상 JSON 형식이 아님 (인증 오류 XML 가능)")
    if code != "00":
        kind = "auth" if code in KMA_AUTH_CODES else "api"
        raise KmaError(kind, f"{operation} resultCode {code}: {header.get('resultMsg')}")
    try:
        items = body["body"]["items"]["item"]
    except (KeyError, TypeError):
        raise KmaError("format", f"{operation} items 없음 (NO_DATA 가능)")
    return items


def _kma_sky_condition(now: datetime) -> str:
    """초단기예보(getUltraSrtFcst)에서 현재 정시의 하늘상태(SKY)를 찾는다.

    초단기예보는 매시 30분 발표, 약 45분 뒤부터 조회 가능하다.
    """
    base = now - timedelta(hours=1) if now.minute < 45 else now
    items = _kma_get("getUltraSrtFcst", {
        "base_date": base.strftime("%Y%m%d"),
        "base_time": base.strftime("%H30"),
    })
    # 초단기예보는 대개 '다음 정시'부터 시작하므로, 현재 시각 이후 가장 가까운 SKY 예보를 쓴다
    now_key = now.strftime("%Y%m%d%H00")
    sky_items = sorted(
        (item for item in items if item["category"] == "SKY"),
        key=lambda item: item["fcstDate"] + item["fcstTime"],
    )
    for item in sky_items:
        if item["fcstDate"] + item["fcstTime"] >= now_key:
            return KMA_SKY_CODES.get(item["fcstValue"], "알 수 없음")
    return "알 수 없음"  # 예보 항목이 없으면 하늘상태를 단정하지 않음


def fetch_kma() -> dict:
    """기상청 초단기실황(getUltraSrtNcst)으로 기온(T1H)과 강수형태(PTY)를 가져오고,
    강수가 없으면 초단기예보(getUltraSrtFcst)의 하늘상태(SKY)로 날씨 상태를 정한다.

    초단기실황은 매시 정시 기준이며 약 40분 뒤부터 조회 가능하므로,
    40분 이전에는 직전 정시 데이터를 요청한다.
    """
    if not KMA_SERVICE_KEY:
        raise KmaError("config", "KMA_SERVICE_KEY 환경변수가 설정되지 않았습니다.")

    now = datetime.now()
    obs = now - timedelta(hours=1) if now.minute < 40 else now
    items = _kma_get("getUltraSrtNcst", {
        "base_date": obs.strftime("%Y%m%d"),
        "base_time": obs.strftime("%H00"),
    })
    values = {item["category"]: item["obsrValue"] for item in items}
    pty = str(values.get("PTY", "0"))
    if pty in KMA_PTY_CODES:
        condition = KMA_PTY_CODES[pty]
    else:
        # 하늘상태 조회가 실패해도 기온은 살린다 (부분 실패로 전체를 버리지 않음)
        try:
            condition = _kma_sky_condition(now)
        except Exception as exc:
            print("[weather] 하늘상태 조회 실패, 기온만 사용:", describe_error(exc))
            condition = "알 수 없음"

    return {
        "temperature": float(values["T1H"]),
        "condition": condition,
        "source": "kma",
    }


def describe_error(exc: Exception) -> str:
    """로그용 원인 설명. 키와 요청 URL 을 포함하지 않도록 예외 객체의 str() 을 쓰지 않는다."""
    if isinstance(exc, KmaError):
        return f"[{exc.kind}] {exc}"
    if isinstance(exc, requests.Timeout):
        return f"[network] 시간 초과 (timeout={REQUEST_TIMEOUT}s)"
    if isinstance(exc, requests.ConnectionError):
        return "[network] 연결 실패"
    if isinstance(exc, requests.RequestException):
        return f"[network] 요청 실패 ({type(exc).__name__})"
    if isinstance(exc, (KeyError, IndexError, TypeError, ValueError)):
        return f"[format] 응답 데이터 파싱 실패 ({type(exc).__name__})"
    return f"[unknown] {type(exc).__name__}"


def get_current_weather(force: bool = False) -> Tuple[dict, bool]:
    """현재 날씨와 '새로 조회했는지' 여부를 반환한다.

    - 성공한 응답(source="kma")만 캐시하고, 캐시 유효 기간(10분) 안이면 외부 호출 없이 반환한다.
    - 외부 호출이 실패하면 마지막으로 성공한 데이터가 있을 때 그 데이터를
      source="cache" 로 반환한다 (updated_at 은 원래 조회 시각 그대로 둠).
    - 성공한 데이터가 한 번도 없으면 폴백 응답(temperature=None, source="fallback")을 반환한다.
    - 캐시/폴백 응답은 fresh=False 로 돌려주므로 DB 에 저장되지 않는다.
    """
    now_ts = time.time()
    if not force and _cache["data"] and now_ts - _cache["ts"] < CACHE_SECONDS:
        return dict(_cache["data"]), False

    try:
        raw = fetch_kma()
    except Exception as exc:  # 인증/네트워크/응답 형식 등 모든 외부 오류
        print("[weather] 외부 API 호출 실패:", describe_error(exc))
        if _cache["data"]:
            print("[weather] 마지막 성공 데이터를 캐시 폴백으로 반환합니다.")
            return dict(_cache["data"], source="cache"), False
        raw = {"temperature": None, "condition": "데이터 수신 실패", "source": "fallback"}

    data = {
        "city": CITY_NAME,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        **raw,
    }
    if data["source"] == "kma":
        _cache.update(data=data, ts=now_ts)
    return dict(data), True
