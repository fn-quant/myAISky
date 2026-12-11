"""weather.py 장애 대응(폴백/캐시/예외 처리) 단위 테스트.

외부 네트워크 없이 requests.get 을 모킹한다. DB(weather_logs.db)는 건드리지 않는다.
실행 (프로젝트 루트에서)
    python -m unittest discover -s tests -v
"""
import contextlib
import importlib
import io
import os
import sys
import unittest
from datetime import datetime
from unittest import mock

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import requests  # noqa: E402

from backend import weather  # noqa: E402

FAKE_KEY = "TESTKEY-0123456789"


class FakeResponse:
    """requests.Response 의 필요한 부분만 흉내 낸다."""

    def __init__(self, status_code=200, body=None, json_error=False):
        self.status_code = status_code
        self._body = body
        self._json_error = json_error

    def json(self):
        if self._json_error:
            raise ValueError("Expecting value: line 1 column 1 (char 0)")
        return self._body


def ok_body(temperature="21.5", pty="0", result_code="00"):
    return {
        "response": {
            "header": {"resultCode": result_code, "resultMsg": "NORMAL_SERVICE"},
            "body": {"items": {"item": [
                {"category": "T1H", "obsrValue": temperature},
                {"category": "PTY", "obsrValue": pty},
            ]}},
        }
    }


def sky_body():
    # 먼 미래 시각의 SKY 예보 하나 -> 항상 현재 시각 이후로 매칭된다
    return {
        "response": {
            "header": {"resultCode": "00", "resultMsg": "NORMAL_SERVICE"},
            "body": {"items": {"item": [
                {"category": "SKY", "fcstDate": "29991231", "fcstTime": "0000", "fcstValue": "3"},
            ]}},
        }
    }


def router(ncst=None, fcst=None):
    """operation 이름에 따라 다른 응답을 돌려주는 requests.get 대역."""
    def _get(url, params=None, timeout=None):
        if url.endswith("getUltraSrtNcst"):
            result = ncst
        else:
            result = fcst
        if isinstance(result, Exception):
            raise result
        return result
    return _get


class WeatherFallbackTest(unittest.TestCase):

    def setUp(self):
        # 테스트마다 캐시 초기화 + 테스트용 키 주입 (실제 환경변수 값에 의존하지 않음)
        weather._cache.update(data=None, ts=0.0)
        self._key_patch = mock.patch.object(weather, "KMA_SERVICE_KEY", FAKE_KEY)
        self._key_patch.start()

    def tearDown(self):
        self._key_patch.stop()
        weather._cache.update(data=None, ts=0.0)

    def _call(self, force=False, get_side_effect=None, get_return=None):
        """get_current_weather 를 호출하고 (data, fresh, stdout, mock) 을 반환한다."""
        buf = io.StringIO()
        with mock.patch("backend.weather.requests.get") as get_mock:
            if get_side_effect is not None:
                get_mock.side_effect = get_side_effect
            elif get_return is not None:
                get_mock.side_effect = get_return
            with contextlib.redirect_stdout(buf):
                data, fresh = weather.get_current_weather(force=force)
        return data, fresh, buf.getvalue(), get_mock

    # 1. 정상 응답 -> kma
    def test_normal_response_returns_kma(self):
        get_side = router(
            ncst=FakeResponse(200, ok_body("21.5", "0")),
            fcst=FakeResponse(200, sky_body()),
        )
        data, fresh, _, _ = self._call(get_side_effect=get_side)
        self.assertEqual(data["source"], "kma")
        self.assertEqual(data["temperature"], 21.5)
        self.assertEqual(data["condition"], "구름많음")  # SKY "3"
        self.assertTrue(fresh)
        self.assertEqual(data["city"], weather.CITY_NAME)

    # 2. 403 응답 (캐시 없음) -> fallback, 키 노출 없음
    def test_403_without_cache_returns_fallback(self):
        data, fresh, out, _ = self._call(get_return=router(
            ncst=FakeResponse(403), fcst=FakeResponse(403)))
        self.assertEqual(data["source"], "fallback")
        self.assertIsNone(data["temperature"])
        self.assertEqual(data["condition"], "데이터 수신 실패")
        self.assertIn("403", out)
        self.assertNotIn(FAKE_KEY, out)
        self.assertNotIn("serviceKey", out)

    # 3. 403 응답 + 이전 성공 데이터 있음 -> cache (원래 updated_at 유지)
    def test_403_with_previous_success_returns_cache(self):
        ok = router(ncst=FakeResponse(200, ok_body("18.0", "0")), fcst=FakeResponse(200, sky_body()))
        first, _, _, _ = self._call(force=True, get_side_effect=ok)
        bad = router(ncst=FakeResponse(403), fcst=FakeResponse(403))
        data, fresh, out, _ = self._call(force=True, get_side_effect=bad)
        self.assertEqual(data["source"], "cache")
        self.assertEqual(data["temperature"], 18.0)
        self.assertEqual(data["condition"], first["condition"])
        self.assertEqual(data["updated_at"], first["updated_at"])
        self.assertFalse(fresh)  # 캐시 응답은 DB 저장 대상이 아님
        self.assertNotIn(FAKE_KEY, out)

    # 4. 캐시 TTL 이 지난 뒤 실패 -> 여전히 cache 로 응답
    def test_expired_cache_still_used_on_failure(self):
        ok = router(ncst=FakeResponse(200, ok_body("19.0", "0")), fcst=FakeResponse(200, sky_body()))
        self._call(force=True, get_side_effect=ok)
        weather._cache["ts"] -= weather.CACHE_SECONDS + 60  # 만료 처리
        bad = router(ncst=requests.ConnectionError("net down"), fcst=requests.ConnectionError("net down"))
        data, fresh, _, _ = self._call(get_side_effect=bad)
        self.assertEqual(data["source"], "cache")
        self.assertEqual(data["temperature"], 19.0)
        self.assertFalse(fresh)

    # 5. 키 미설정 -> 예외 없이 fallback, 외부 호출 없음
    def test_missing_key_is_handled(self):
        with mock.patch.object(weather, "KMA_SERVICE_KEY", ""):
            data, fresh, out, get_mock = self._call()
        self.assertEqual(data["source"], "fallback")
        self.assertIsNone(data["temperature"])
        self.assertEqual(get_mock.call_count, 0)
        self.assertIn("config", out)

    # 6. 네트워크 예외 (ConnectionError / Timeout) -> fallback, URL(키 포함) 로그 금지
    def test_connection_error_is_handled_without_leaking_url(self):
        leaky = requests.ConnectionError(
            "Max retries exceeded with url: /1360000/VilageFcstInfoService_2.0/x?serviceKey=" + FAKE_KEY)
        data, fresh, out, _ = self._call(get_return=router(ncst=leaky, fcst=leaky))
        self.assertEqual(data["source"], "fallback")
        self.assertIn("network", out)
        self.assertNotIn(FAKE_KEY, out)

    def test_timeout_is_handled(self):
        slow = requests.Timeout("read timed out")
        data, fresh, out, _ = self._call(get_return=router(ncst=slow, fcst=slow))
        self.assertEqual(data["source"], "fallback")
        self.assertIn("시간 초과", out)

    # 7. 캐시 유효 기간 내 재호출 -> 외부 호출 없이 캐시 반환
    def test_fresh_cache_skips_external_call(self):
        ok = router(ncst=FakeResponse(200, ok_body("22.0", "0")), fcst=FakeResponse(200, sky_body()))
        first, _, _, _ = self._call(force=True, get_side_effect=ok)
        data, fresh, _, get_mock = self._call(get_side_effect=ok)
        self.assertEqual(get_mock.call_count, 0)
        self.assertEqual(data["source"], "kma")  # 유효 캐시는 기존대로 kma 유지
        self.assertEqual(data["temperature"], first["temperature"])
        self.assertFalse(fresh)

    # 8. resultCode 30 (미등록 키) -> auth 로 분류
    def test_result_code_30_is_classified_as_auth(self):
        data, _, out, _ = self._call(get_return=router(
            ncst=FakeResponse(200, ok_body(result_code="30")), fcst=FakeResponse(200, sky_body())))
        self.assertEqual(data["source"], "fallback")
        self.assertIn("[auth]", out)
        self.assertNotIn(FAKE_KEY, out)

    # 9. 인증 오류 XML 등 JSON 이 아닌 본문 -> format 으로 처리
    def test_non_json_body_is_handled(self):
        data, _, out, _ = self._call(get_return=router(
            ncst=FakeResponse(200, json_error=True), fcst=FakeResponse(200, sky_body())))
        self.assertEqual(data["source"], "fallback")
        self.assertIn("format", out)

    # 10. 빈 items (NO_DATA) -> format 처리
    def test_empty_items_is_handled(self):
        body = {"response": {"header": {"resultCode": "00"}, "body": {"items": ""}}}
        data, _, _, _ = self._call(get_return=router(ncst=FakeResponse(200, body), fcst=FakeResponse(200, sky_body())))
        self.assertEqual(data["source"], "fallback")

    # 11. 하늘상태 조회만 실패 -> 기온은 살리고 condition 은 "알 수 없음"
    def test_sky_failure_keeps_temperature(self):
        data, fresh, _, _ = self._call(get_return=router(
            ncst=FakeResponse(200, ok_body("17.0", "0")), fcst=requests.Timeout("slow")))
        self.assertEqual(data["source"], "kma")
        self.assertEqual(data["temperature"], 17.0)
        self.assertEqual(data["condition"], "알 수 없음")
        self.assertTrue(fresh)

    # 12. 실패 응답은 캐시에 들어가지 않는다 (fallback 이 캐시를 덮어쓰면 안 됨)
    def test_failure_does_not_overwrite_cache(self):
        ok = router(ncst=FakeResponse(200, ok_body("20.0", "0")), fcst=FakeResponse(200, sky_body()))
        self._call(force=True, get_side_effect=ok)
        bad = router(ncst=FakeResponse(403), fcst=FakeResponse(403))
        self._call(force=True, get_side_effect=bad)
        self.assertEqual(weather._cache["data"]["source"], "kma")
        self.assertEqual(weather._cache["data"]["temperature"], 20.0)


class KeyNormalizationTest(unittest.TestCase):

    def tearDown(self):
        os.environ.pop("KMA_SERVICE_KEY", None)
        importlib.reload(weather)

    # 13. 인코딩된 키(%2B)는 한 번 풀어서 이중 인코딩을 막는다
    def test_encoded_key_is_unquoted_once(self):
        os.environ["KMA_SERVICE_KEY"] = "  ab%2Bcd%3D%3D  "
        importlib.reload(weather)
        self.assertEqual(weather.KMA_SERVICE_KEY, "ab+cd==")

    def test_plain_key_is_unchanged(self):
        os.environ["KMA_SERVICE_KEY"] = "plainKEY123"
        importlib.reload(weather)
        self.assertEqual(weather.KMA_SERVICE_KEY, "plainKEY123")


if __name__ == "__main__":
    unittest.main()
