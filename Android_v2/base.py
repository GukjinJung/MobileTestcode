"""
v2 공통 베이스: Appium 세션 / 로그인 재사용

v1 은 TC 마다 [세션 생성(앱 데이터 초기화, 약 13초) → 로그인(약 6초, 이메일은 인증코드 포함 더 김)] 을 반복했다.
v2 는 세션 하나를 프로세스 전체에서 공유하고, TC 시작 시 앱만 재시작(약 3초)해서 자동 로그인 상태로 시작한다.

  - 계정이 바뀌어야 하면(다른 계정 필요 / 테스트 중 다른 계정으로 로그인함) → 새 세션(= v1 과 같은 초기 상태) + 로그인
  - 앱 재시작 후 인트로(로그아웃 상태)면 → 로그인
  - 세션이 끊겼으면 → 새 세션 + 로그인
  - FRESH_SESSION = True 인 클래스(IntroScreen) → TC 마다 새 세션 (로그아웃·초기 데이터 상태 보장, v1 과 동일)

현재 로그인 계정은 utils.mobile_login / utils.email_login 이 driver.v2_account 에 기록한다.
(테스트 본문 안의 계정 전환도 모두 이 헬퍼를 거침 → 추적 가능)
"""
import atexit
import subprocess
import time
import unittest

from appium.webdriver.common.appiumby import AppiumBy

from configuration.webDriver import AppiumConfig
from configuration.utill import capture_screenshot
from Android_v2 import utils

import os
import sys

# ---------------------------------------------------------------- 실측 프로파일 (선택)
# 환경변수 V2_PROFILE=<파일경로> 이면 3초 이상 걸린 find_element / find_elements 와 time.sleep 을
# [TC, 호출 위치(파일:줄), 소요, 결과] 로 기록한다. 테스트 동작에는 영향 없음 (sleep 도 그대로 수행).
_PROFILE = os.environ.get("V2_PROFILE")
if _PROFILE:
    from appium.webdriver.webdriver import WebDriver as _WD
    import inspect

    _cur_test = {"name": ""}

    def _caller():
        for fr in inspect.stack(0)[2:8]:
            fn = fr.filename.replace("\\", "/")
            if "/Android_v2/" in fn and not fn.endswith("/base.py"):
                return f"{os.path.basename(fn)}:{fr.lineno}"
        return "?"

    def _log(kind, sec, result, extra=""):
        with open(_PROFILE, "a", encoding="utf-8") as fp:
            fp.write(f"{_cur_test['name']}\t{_caller()}\t{kind}\t{sec:.1f}\t{result}\t{extra.replace(chr(10), ' ')}\n")

    def _wrap(orig, kind):
        def inner(self, by="id", value=None):
            t = time.time()
            try:
                r = orig(self, by, value)
                d = time.time() - t
                if d >= 3:
                    _log(kind, d, "found" if (r if kind == "find_elements" else True) else "empty", str(value)[:80])
                return r
            except Exception as e:
                d = time.time() - t
                if d >= 3:
                    _log(kind, d, type(e).__name__, str(value)[:80])
                raise
        return inner

    _WD.find_element = _wrap(_WD.find_element, "find_element")
    _WD.find_elements = _wrap(_WD.find_elements, "find_elements")

    _orig_sleep = time.sleep

    def _sleep(sec):
        if sec >= 0.5:
            _log("sleep", sec, "-")
        _orig_sleep(sec)

    time.sleep = _sleep

APP_PACKAGE = "com.suprema.moon"
PASSWORD = "Kjstar36!!"

_shared = {"driver": None}
# 계정별 "로그인 직후 공간" (v1 은 TC 마다 새로 로그인 → 항상 이 공간에서 시작)
# 앱 재시작은 마지막으로 보던 공간으로 열리므로, place 지정이 없는 클래스는 이 공간으로 되돌린다.
_landing_place = {}


def _alive(driver):
    if driver is None:
        return False
    try:
        driver.current_package
        return True
    except Exception:
        return False


def _quit(driver):
    if driver is None:
        return
    try:
        driver.quit()
    except Exception:
        pass


@atexit.register
def _quit_shared():
    _quit(_shared["driver"])
    _shared["driver"] = None


def _wait_intro_or_main(driver, timeout=30):
    """앱 재시작 후 인트로(로그인 버튼) / 메인(공간 이름 헤더) 중 먼저 뜨는 화면을 반환: 'intro' | 'main' | None"""
    holder = type("H", (), {})()
    holder.driver = driver
    driver.implicitly_wait(0)
    end = time.time() + timeout
    try:
        while time.time() < end:
            if driver.find_elements(AppiumBy.ACCESSIBILITY_ID, utils.mobileLogin) or \
                    driver.find_elements(AppiumBy.ACCESSIBILITY_ID, utils.emailLogin):
                return "intro"
            try:
                utils._current_place_header(holder)
                return "main"
            except Exception:
                pass
            time.sleep(0.3)
        return None
    finally:
        driver.implicitly_wait(10)


def _restart_app(driver):
    """앱 종료 → 실행. 기본 종료 대기(500ms) 안에 안 끝나는 경우가 있어(2026-12-07 PlaceSetting 9회)
    대기를 늘리고, 그래도 실패하면 adb force-stop 으로 종료한다."""
    try:
        driver.terminate_app(APP_PACKAGE, timeout=5000)
    except Exception as e:
        print(f"[v2 세션] terminate_app 실패 → adb force-stop: {str(e).splitlines()[0][:120]}")
        subprocess.run(["adb", "shell", "am", "force-stop", APP_PACKAGE], timeout=20,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    driver.activate_app(APP_PACKAGE)


def _read_place(test, timeout=10):
    """메인 화면 상단 공간 이름 (못 읽으면 None)"""
    test.driver.implicitly_wait(0)
    end = time.time() + timeout
    try:
        while time.time() < end:
            try:
                return utils._current_place_header(test).get_attribute("content-desc")
            except Exception:
                time.sleep(0.5)
        return None
    finally:
        test.driver.implicitly_wait(test.IMPLICIT_WAIT)


class SessionTestCase(unittest.TestCase):
    """ACCOUNT = ("mobile", "010...") | ("email", "...@...") | None(로그인 안 함)"""
    ACCOUNT = None
    FRESH_SESSION = False
    IMPLICIT_WAIT = 10

    # ---------------------------------------------------------------- 세션
    def _new_session(self):
        _quit(_shared["driver"])
        _shared["driver"] = None
        driver = AppiumConfig.get_driver()
        driver.v2_account = None
        _shared["driver"] = driver
        self.driver = driver
        return driver

    def _login(self):
        kind, account_id = self.ACCOUNT
        if kind == "email":
            utils.email_login(self, account_id, PASSWORD)
        else:
            utils.mobile_login(self, account_id, PASSWORD)

    def start_session(self, place=None):
        """TC 시작 상태: ACCOUNT 로 로그인된 메인 화면 (place 가 있으면 해당 공간)"""
        if _PROFILE:
            _cur_test["name"] = self._testMethodName
        driver = _shared["driver"]
        need_new = self.FRESH_SESSION or not _alive(driver)
        if not need_new and self.ACCOUNT is not None:
            need_new = getattr(driver, "v2_account", None) not in (None, self.ACCOUNT[1])
        if not need_new and self.ACCOUNT is None:
            need_new = True

        if need_new:
            driver = self._new_session()
            screen = "intro"
        else:
            self.driver = driver
            try:
                _restart_app(driver)
                screen = _wait_intro_or_main(driver)
            except Exception as e:
                print(f"[v2 세션] 앱 재시작 실패 → 새 세션: {e}")
                screen = None
            if screen == "main" and getattr(driver, "v2_account", None) != (self.ACCOUNT or (None, None))[1]:
                screen = None  # 누구로 로그인됐는지 모름 → 초기화
            if screen is None:
                driver = self._new_session()
                screen = "intro"

        driver.implicitly_wait(self.IMPLICIT_WAIT)
        if self.ACCOUNT is not None and screen == "intro":
            self._login()
            driver.v2_account = self.ACCOUNT[1]
            if not place:
                landing = _read_place(self)
                if landing:
                    _landing_place[self.ACCOUNT[1]] = landing
                    print(f"[v2 세션] 로그인 직후 공간: {landing}")
        elif self.ACCOUNT is not None and not place:
            place = _landing_place.get(self.ACCOUNT[1])  # v1 과 같은 시작 공간으로 복귀 (이미 그 공간이면 이동 없음)
        if place:
            utils.move_place(self, place)
        return driver

    def end_session(self):
        """v1 tearDown 의 driver.quit() 대체: 세션은 다음 TC 에서 재사용
        (테스트 본문에서 self.driver 를 새로 만든 경우 그 세션을 이어받는다)"""
        current = getattr(self, "driver", None)
        if current is not None and current is not _shared["driver"]:
            _quit(_shared["driver"])
            _shared["driver"] = current
            if not hasattr(current, "v2_account"):
                current.v2_account = None  # 본문에서 직접 만든 세션: 로그인 계정 모름
