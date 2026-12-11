"""
myAISky - AI Weather & Agent Monitoring Dashboard (1교시 백엔드)

실행 명령어
    pip install -r requirements.txt
    python app.py                                   # 로컬 실행 (127.0.0.1:8000)
    uvicorn app:app --reload --host 127.0.0.1 --port 8000   # 로컬 개발
    uvicorn app:app --host 0.0.0.0 --port 8000              # 샌드박스/외부 접속
"""
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import requests
import uvicorn
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent
IMAGES_DIR = BASE_DIR / "images"

# 기본 위치: 서울
CITY_NAME = "서울"
LAT, LON = 37.5665, 126.9780
KMA_NX, KMA_NY = 60, 127  # 기상청 동네예보 격자 좌표 (서울)

# 기상청(data.go.kr) 인증키. 설정하면 기상청 API를, 없으면 키가 필요 없는 Open-Meteo를 사용
KMA_SERVICE_KEY = os.environ.get("KMA_SERVICE_KEY", "")
CACHE_SECONDS = 600   # 외부 API 호출 간격 제한 (10분)
REQUEST_TIMEOUT = 5   # 초

# Open-Meteo WMO 날씨 코드 -> 한글 상태
WMO_CODES = {
    0: "맑음", 1: "대체로 맑음", 2: "구름 조금", 3: "흐림",
    45: "안개", 48: "짙은 안개",
    51: "약한 이슬비", 53: "이슬비", 55: "강한 이슬비",
    61: "약한 비", 63: "비", 65: "강한 비",
    71: "약한 눈", 73: "눈", 75: "강한 눈",
    80: "소나기", 81: "소나기", 82: "강한 소나기",
    95: "뇌우", 96: "우박 동반 뇌우", 99: "우박 동반 뇌우",
}

# 기상청 초단기실황 강수형태(PTY) 코드 -> 한글 상태
KMA_PTY_CODES = {
    "0": "강수 없음", "1": "비", "2": "비/눈", "3": "눈",
    "5": "빗방울", "6": "빗방울/눈날림", "7": "눈날림",
}


class WeatherResponse(BaseModel):
    city: str
    temperature: Optional[float]  # 수신 실패 시 None
    condition: str
    source: str                   # "open-meteo" | "kma" | "fallback"
    updated_at: str


_cache = {"data": None, "ts": 0.0}


def fetch_open_meteo() -> dict:
    """키 없이 사용할 수 있는 Open-Meteo 현재 날씨 조회."""
    resp = requests.get(
        "https://api.open-meteo.com/v1/forecast",
        params={
            "latitude": LAT,
            "longitude": LON,
            "current_weather": "true",
            "timezone": "Asia/Seoul",
        },
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    cw = resp.json()["current_weather"]
    return {
        "temperature": float(cw["temperature"]),
        "condition": WMO_CODES.get(int(cw["weathercode"]), "알 수 없음"),
        "source": "open-meteo",
    }


def fetch_kma() -> dict:
    """기상청 초단기실황조회 (공공데이터포털). KMA_SERVICE_KEY 환경변수 필요.

    TODO: 키 발급 후 실제 응답 구조(response.body.items.item)와 에러 코드를 검증할 것.
          발급받은 키가 이미 URL 인코딩된 형태라면 requests가 한 번 더 인코딩하므로
          인코딩 여부에 맞게 params 처리를 조정할 것.
    초단기실황은 매시 정시 기준이며 약 40분 뒤부터 조회 가능하므로,
    40분 이전에는 직전 정시 데이터를 요청한다.
    """
    now = datetime.now()
    base = now - timedelta(hours=1) if now.minute < 40 else now
    url = "http://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getUltraSrtNcst"
    params = {
        "serviceKey": KMA_SERVICE_KEY,
        "pageNo": 1,
        "numOfRows": 10,
        "dataType": "JSON",
        "base_date": base.strftime("%Y%m%d"),
        "base_time": base.strftime("%H00"),
        "nx": KMA_NX,
        "ny": KMA_NY,
    }
    resp = requests.get(url, params=params, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    items = resp.json()["response"]["body"]["items"]["item"]
    values = {item["category"]: item["obsrValue"] for item in items}
    return {
        "temperature": float(values["T1H"]),  # 기온
        "condition": KMA_PTY_CODES.get(values.get("PTY", "0"), "알 수 없음"),
        "source": "kma",
    }


def get_current_weather(force: bool = False) -> WeatherResponse:
    """현재 날씨를 반환. 성공 응답만 캐시하고, 실패 시 대시보드가 멈추지 않도록 폴백 응답을 반환."""
    now_ts = time.time()
    if not force and _cache["data"] and now_ts - _cache["ts"] < CACHE_SECONDS:
        return _cache["data"]

    try:
        raw = fetch_kma() if KMA_SERVICE_KEY else fetch_open_meteo()
    except Exception as exc:  # 네트워크/응답 오류
        print("[weather] 외부 API 호출 실패:", exc)
        raw = {"temperature": None, "condition": "데이터 수신 실패", "source": "fallback"}

    result = WeatherResponse(
        city=CITY_NAME,
        updated_at=datetime.now().isoformat(timespec="seconds"),
        **raw,
    )
    if result.source != "fallback":
        _cache.update(data=result, ts=now_ts)
    return result


app = FastAPI(title="myAISky", version="0.1.0")

# /images/sky.jpg 로 정적 파일 제공 (CSS 배경 경로가 깨지지 않도록 절대 경로 기준으로 마운트)
app.mount("/images", StaticFiles(directory=str(IMAGES_DIR)), name="images")


@app.get("/api/weather", response_model=WeatherResponse)
def api_weather(refresh: bool = False):
    """현재 기상 데이터를 JSON으로 반환. refresh=true 이면 캐시를 무시하고 다시 조회."""
    return get_current_weather(force=refresh)


DASHBOARD_HTML = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>myAISky</title>
<style>
  :root {
    --cream: #F8F5EE;
    --cream-glass: rgba(248, 245, 238, 0.92);
    --card: rgba(255, 255, 255, 0.72);
    --charcoal: #23262B;
    --ink: #2B2A28;
    --muted: #7A766D;
    --accent: #C98B4B;
    --ok: #4F9A74;
    --warn: #C98B4B;
    --err: #C0564B;
    --line: rgba(43, 42, 40, 0.10);
    --shadow-lg: 0 24px 60px rgba(20, 25, 35, 0.28), 0 4px 12px rgba(20, 25, 35, 0.14);
    --shadow-sm: 0 6px 18px rgba(20, 25, 35, 0.10);
  }

  * { box-sizing: border-box; }

  html, body { min-height: 100%; }

  body {
    margin: 0;
    font-family: "Pretendard", "Malgun Gothic", "Segoe UI", system-ui, sans-serif;
    color: var(--ink);
    background-color: #6F8FB0;
    background-image: url('/images/sky.jpg');
    background-size: cover;
    background-position: center;
    background-repeat: no-repeat;
    background-attachment: fixed;
    min-height: 100vh;
  }

  .page { max-width: 1200px; margin: 0 auto; padding: 32px 16px 56px; }

  /* 대시보드 컨테이너: 크림색 반투명 박스 */
  .dashboard {
    background: var(--cream-glass);
    border-radius: 24px;
    box-shadow: var(--shadow-lg);
    padding: 28px;
    backdrop-filter: blur(6px);
    -webkit-backdrop-filter: blur(6px);
  }

  /* 헤더 */
  header.top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    flex-wrap: wrap;
    padding-bottom: 20px;
    border-bottom: 1px solid var(--line);
    margin-bottom: 24px;
  }
  .brand h1 {
    margin: 0;
    font-size: 34px;
    font-weight: 800;
    letter-spacing: -0.5px;
    color: var(--charcoal);
  }
  .brand h1 span { color: var(--accent); }
  .brand p {
    margin: 4px 0 0;
    font-size: 14px;
    color: var(--muted);
    letter-spacing: 0.2px;
  }
  .badge {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    padding: 8px 14px;
    border-radius: 999px;
    background: #fff;
    border: 1px solid var(--line);
    box-shadow: var(--shadow-sm);
    font-size: 13px;
    font-weight: 600;
    color: var(--ok);
    white-space: nowrap;
  }
  .badge .dot {
    width: 9px; height: 9px; border-radius: 50%;
    background: var(--ok);
    box-shadow: 0 0 0 0 rgba(79, 154, 116, 0.6);
    animation: pulse 2s infinite;
  }
  @keyframes pulse {
    0%   { box-shadow: 0 0 0 0 rgba(79, 154, 116, 0.6); }
    70%  { box-shadow: 0 0 0 8px rgba(79, 154, 116, 0); }
    100% { box-shadow: 0 0 0 0 rgba(79, 154, 116, 0); }
  }

  /* 상단 통계 카드 */
  .stats {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 14px;
    margin-bottom: 20px;
  }
  .stat {
    background: #fff;
    border-radius: 16px;
    padding: 16px 18px;
    box-shadow: var(--shadow-sm);
    border: 1px solid var(--line);
  }
  .stat .label { font-size: 12px; color: var(--muted); letter-spacing: 0.3px; }
  .stat .value {
    margin-top: 6px;
    font-size: 22px;
    font-weight: 700;
    color: var(--charcoal);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  /* 2분할 레이아웃 */
  .grid {
    display: grid;
    grid-template-columns: 1.1fr 0.9fr;
    gap: 20px;
    margin-bottom: 20px;
  }
  .card {
    background: var(--card);
    border-radius: 20px;
    padding: 22px;
    border: 1px solid var(--line);
    box-shadow: var(--shadow-sm);
  }
  .card-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    margin-bottom: 14px;
  }
  .card-head h2 { margin: 0; font-size: 17px; color: var(--charcoal); }
  .card-head .sub { font-size: 12px; color: var(--muted); margin-top: 3px; }
  .tag {
    font-size: 11px;
    padding: 4px 10px;
    border-radius: 999px;
    background: rgba(201, 139, 75, 0.14);
    color: #8A5A26;
    white-space: nowrap;
  }

  .current { display: flex; align-items: baseline; gap: 16px; flex-wrap: wrap; }
  .temp { font-size: 64px; font-weight: 800; color: var(--charcoal); letter-spacing: -2px; line-height: 1; }
  .cond { font-size: 20px; font-weight: 600; color: var(--ink); }

  .trend-title { margin: 22px 0 10px; font-size: 13px; color: var(--muted); font-weight: 600; }
  .trend {
    height: 150px;
    display: flex;
    align-items: flex-end;
    gap: 8px;
    padding: 10px 6px 0;
    border-bottom: 1px dashed rgba(43, 42, 40, 0.2);
  }
  .bar-wrap {
    flex: 1;
    height: 100%;
    display: flex;
    flex-direction: column;
    justify-content: flex-end;
    align-items: center;
    gap: 6px;
  }
  .bar {
    width: 100%;
    max-width: 38px;
    border-radius: 10px 10px 4px 4px;
    background: linear-gradient(180deg, #E7B27A, var(--accent));
    transition: height 0.4s ease;
  }
  .bar-val { font-size: 11px; color: var(--muted); }
  .trend-empty { color: var(--muted); font-size: 13px; padding: 40px 0; text-align: center; }

  /* 다크 차콜 에이전트 로그 패널 */
  .log-panel {
    background: var(--charcoal);
    color: #E9E6DF;
    border-radius: 20px;
    padding: 22px;
    box-shadow: var(--shadow-sm);
    display: flex;
    flex-direction: column;
  }
  .log-panel .card-head h2 { color: #F4F1EA; }
  .log-panel .sub { color: #9C9890; }
  .live {
    display: inline-flex; align-items: center; gap: 6px;
    font-size: 11px; color: #8FD3B0;
  }
  .live::before {
    content: ""; width: 7px; height: 7px; border-radius: 50%; background: #8FD3B0;
  }
  .logs {
    flex: 1;
    min-height: 260px;
    max-height: 340px;
    overflow-y: auto;
    background: var(--charcoal-2, #2E3238);
    border-radius: 12px;
    padding: 12px 14px;
    font-family: Consolas, "D2Coding", monospace;
    font-size: 12.5px;
    line-height: 1.7;
  }
  .log-line { white-space: pre-wrap; word-break: break-all; }
  .log-time { color: #7D8590; }
  .log-level { display: inline-block; min-width: 56px; font-weight: 700; }
  .log-info .log-level { color: #8FD3B0; }
  .log-warn .log-level { color: #E7B27A; }
  .log-error .log-level { color: #E98F84; }
  .log-system .log-level { color: #9CB4D9; }
  .log-report .log-level { color: #D9B3E8; }

  /* 하단 Manual Control Panel */
  .control { margin-top: 0; }
  .control-row { display: flex; gap: 12px; flex-wrap: wrap; align-items: center; }
  .btn {
    appearance: none;
    border: 0;
    cursor: pointer;
    padding: 12px 20px;
    border-radius: 12px;
    font-size: 14px;
    font-weight: 700;
    font-family: inherit;
    transition: transform 0.12s ease, box-shadow 0.12s ease, opacity 0.2s;
  }
  .btn:hover { transform: translateY(-1px); }
  .btn:disabled { opacity: 0.55; cursor: wait; transform: none; }
  .btn-primary { background: var(--charcoal); color: #F8F5EE; box-shadow: var(--shadow-sm); }
  .btn-accent { background: var(--accent); color: #fff; box-shadow: var(--shadow-sm); }
  .btn-ghost { background: #fff; color: var(--ink); border: 1px solid var(--line); }
  .status-msg { font-size: 13px; color: var(--muted); }
  .report {
    display: none;
    margin-top: 16px;
    background: #fff;
    border: 1px solid var(--line);
    border-radius: 14px;
    padding: 16px 18px;
    font-size: 13.5px;
    line-height: 1.7;
    white-space: pre-wrap;
    color: var(--ink);
  }
  .report.show { display: block; }

  footer {
    text-align: center;
    margin-top: 18px;
    font-size: 12px;
    color: rgba(255, 255, 255, 0.85);
    text-shadow: 0 1px 3px rgba(0, 0, 0, 0.35);
  }

  /* 반응형 */
  @media (max-width: 900px) {
    .grid { grid-template-columns: 1fr; }
  }
  @media (max-width: 640px) {
    .page { padding: 16px 12px 40px; }
    .dashboard { padding: 18px; border-radius: 18px; }
    .brand h1 { font-size: 28px; }
    .stats { grid-template-columns: repeat(2, 1fr); }
    .temp { font-size: 52px; }
  }
</style>
</head>
<body>
<div class="page">
  <main class="dashboard">

    <header class="top">
      <div class="brand">
        <h1>my<span>AI</span>Sky</h1>
        <p>AI Weather &amp; Agent Monitoring Dashboard</p>
      </div>
      <div class="badge"><span class="dot"></span>24/7 Sandbox Active</div>
    </header>

    <section class="stats">
      <div class="stat"><div class="label">현재 기온</div><div class="value" id="statTemp">--</div></div>
      <div class="stat"><div class="label">날씨 상태</div><div class="value" id="statCond">--</div></div>
      <div class="stat"><div class="label">에이전트 로그</div><div class="value" id="statLogs">0</div></div>
      <div class="stat"><div class="label">마지막 동기화</div><div class="value" id="statSync">--:--:--</div></div>
    </section>

    <section class="grid">
      <!-- 좌: 실시간 기상 데이터 분석 + 온도 트렌드 -->
      <div class="card">
        <div class="card-head">
          <div>
            <h2>실시간 기상 데이터 분석</h2>
            <div class="sub" id="cityName">서울 · 현재 관측</div>
          </div>
          <span class="tag" id="srcTag">source: -</span>
        </div>
        <div class="current">
          <div class="temp" id="curTemp">--</div>
          <div class="cond" id="curCond">데이터를 불러오는 중…</div>
        </div>
        <div class="trend-title">온도 트렌드 (동기화 기록)</div>
        <div class="trend" id="trend"></div>
        <div class="trend-empty" id="trendEmpty">동기화할 때마다 온도 기록이 쌓여 추세로 표시됩니다.</div>
      </div>

      <!-- 우: 다크 차콜 AI 에이전트 실시간 로그 -->
      <div class="log-panel">
        <div class="card-head">
          <div>
            <h2>AI 에이전트 실시간 로그</h2>
            <div class="sub">Weather Agent · Sync Agent · Report Agent</div>
          </div>
          <span class="live">LIVE</span>
        </div>
        <div class="logs" id="logBox"></div>
      </div>
    </section>

    <!-- 하단: Manual Control Panel -->
    <section class="card control">
      <div class="card-head">
        <div>
          <h2>Manual Control Panel</h2>
          <div class="sub">데이터 동기화 및 리포트 생성을 수동으로 실행합니다.</div>
        </div>
      </div>
      <div class="control-row">
        <button class="btn btn-primary" id="btnSync">데이터 동기화</button>
        <button class="btn btn-accent" id="btnReport">리포트 생성</button>
        <span class="status-msg" id="ctrlMsg"></span>
      </div>
      <div class="report" id="reportBox"></div>
    </section>

  </main>
  <footer>myAISky · FastAPI backend · /api/weather</footer>
</div>

<script>
  const MAX_TREND = 12;
  const AUTO_REFRESH_MS = 5 * 60 * 1000;   // 5분마다 자동 조회 (백엔드 캐시로 외부 호출은 10분에 1회)
  const state = { logs: 0, history: [], last: null };
  const $ = (id) => document.getElementById(id);

  function nowStr() {
    return new Date().toLocaleTimeString('ko-KR', { hour12: false });
  }

  function addLog(level, msg) {
    const line = document.createElement('div');
    line.className = 'log-line log-' + level;
    const time = document.createElement('span');
    time.className = 'log-time';
    time.textContent = nowStr();
    const lv = document.createElement('span');
    lv.className = 'log-level';
    lv.textContent = '[' + level.toUpperCase() + ']';
    line.appendChild(time);
    line.appendChild(document.createTextNode(' '));
    line.appendChild(lv);
    line.appendChild(document.createTextNode(' ' + msg));
    const box = $('logBox');
    box.appendChild(line);
    box.scrollTop = box.scrollHeight;
    state.logs += 1;
    $('statLogs').textContent = state.logs;
  }

  function renderTrend() {
    const trend = $('trend');
    trend.innerHTML = '';
    const data = state.history;
    $('trendEmpty').style.display = data.length ? 'none' : 'block';
    if (!data.length) return;
    const temps = data.map(d => d.v);
    const min = Math.min.apply(null, temps);
    const max = Math.max.apply(null, temps);
    const range = Math.max(max - min, 1);
    data.forEach(d => {
      const wrap = document.createElement('div');
      wrap.className = 'bar-wrap';
      const val = document.createElement('div');
      val.className = 'bar-val';
      val.textContent = d.v.toFixed(1);
      const bar = document.createElement('div');
      bar.className = 'bar';
      bar.style.height = (30 + ((d.v - min) / range) * 70) + '%';
      bar.title = d.t + ' · ' + d.v.toFixed(1) + '°C';
      wrap.appendChild(val);
      wrap.appendChild(bar);
      trend.appendChild(wrap);
    });
  }

  function renderWeather(data) {
    const hasTemp = data.temperature !== null && data.temperature !== undefined;
    const tempText = hasTemp ? data.temperature.toFixed(1) + '°C' : '--';
    $('curTemp').textContent = hasTemp ? data.temperature.toFixed(1) : '--';
    $('curCond').textContent = data.condition;
    $('statTemp').textContent = tempText;
    $('statCond').textContent = data.condition;
    $('srcTag').textContent = 'source: ' + data.source;
    $('cityName').textContent = data.city + ' · 현재 관측';
    $('statSync').textContent = nowStr();
    if (hasTemp) {
      state.history.push({ t: nowStr(), v: data.temperature });
      if (state.history.length > MAX_TREND) state.history.shift();
      renderTrend();
    }
    state.last = data;
  }

  async function loadWeather(refresh) {
    const btn = $('btnSync');
    btn.disabled = true;
    try {
      const res = await fetch('/api/weather' + (refresh ? '?refresh=true' : ''));
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const data = await res.json();
      renderWeather(data);
      if (data.source === 'fallback') {
        addLog('warn', '외부 날씨 API 응답 실패 - 기온 정보 없음');
      } else {
        addLog('info', data.city + ' 기온 ' + data.temperature.toFixed(1) + '°C · ' + data.condition + ' (' + data.source + ')');
      }
      return true;
    } catch (e) {
      addLog('error', '동기화 실패: ' + e.message);
      return false;
    } finally {
      btn.disabled = false;
    }
  }

  $('btnSync').addEventListener('click', async () => {
    $('ctrlMsg').textContent = '데이터 동기화 중…';
    addLog('system', 'Sync Agent: 수동 동기화 시작');
    const ok = await loadWeather(true);
    $('ctrlMsg').textContent = ok ? '동기화 완료' : '동기화 실패 (로그 확인)';
  });

  $('btnReport').addEventListener('click', () => {
    const d = state.last;
    const box = $('reportBox');
    if (!d) {
      $('ctrlMsg').textContent = '먼저 데이터를 동기화하세요.';
      return;
    }
    const temps = state.history.map(h => h.v);
    const lines = [
      '[myAISky 리포트] ' + nowStr(),
      '- 지역: ' + d.city,
      '- 현재 기온: ' + (d.temperature === null ? '정보 없음' : d.temperature.toFixed(1) + '°C'),
      '- 날씨 상태: ' + d.condition,
      '- 데이터 출처: ' + d.source + ' (업데이트 ' + d.updated_at + ')',
      '- 기록된 온도 샘플: ' + temps.length + '건' +
        (temps.length ? ' (최저 ' + Math.min.apply(null, temps).toFixed(1) + '°C / 최고 ' + Math.max.apply(null, temps).toFixed(1) + '°C)' : ''),
      '- 에이전트 로그 누적: ' + state.logs + '건'
    ];
    box.textContent = lines.join('\n');
    box.classList.add('show');
    addLog('report', 'Report Agent: 리포트 생성 완료');
    $('ctrlMsg').textContent = '리포트를 생성했습니다.';
  });

  // 초기 상태 메시지 후 첫 조회 및 주기적 자동 조회
  addLog('system', 'Weather Agent: 대기 중');
  addLog('system', 'Sync Agent: 스케줄러 준비 (5분 주기)');
  loadWeather(false);
  setInterval(() => loadWeather(false), AUTO_REFRESH_MS);
</script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def dashboard():
    """메인 대시보드 HTML 반환."""
    return DASHBOARD_HTML


def print_run_guide() -> None:
    print("=" * 60)
    print(" myAISky 서버 실행 안내")
    print("=" * 60)
    print(" 1) 의존성 설치")
    print("    pip install -r requirements.txt")
    print()
    print(" 2) 로컬 실행 (개발 모드, 코드 변경 자동 반영)")
    print("    uvicorn app:app --reload --host 127.0.0.1 --port 8000")
    print()
    print(" 3) 샌드박스/외부 접속 실행")
    print("    uvicorn app:app --host 0.0.0.0 --port 8000")
    print()
    print(" 접속 주소: http://127.0.0.1:8000/   (API: /api/weather)")
    print(" 기상청 API 사용 시: 환경변수 KMA_SERVICE_KEY 설정")
    print("=" * 60)


if __name__ == "__main__":
    print_run_guide()
    uvicorn.run(app, host="127.0.0.1", port=8000)
