import re
import xml.etree.ElementTree as ET  # 시간 구역 화면 page_source 파싱
import random
import html
import time
import datetime
import requests
import unittest
from appium import webdriver
from appium.webdriver.common.appiumby import AppiumBy
from appium.options.android import UiAutomator2Options
import os

#from setuptools.command.build_ext import if_dl

from configuration.webDriver import AppiumConfig
from configuration.utill import capture_screenshot
from selenium.common import NoSuchElementException, StaleElementReferenceException
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
import sys
sys.path.append('../Android_v2')
from selenium.common.exceptions import NoSuchElementException
from selenium.webdriver.common.actions.action_builder import ActionBuilder
from selenium.webdriver.common.actions.pointer_input import PointerInput


" XPath "
# 2.2.0 구조: View('휴대폰 번호') → ImageView('+82') → EditText / View('비밀번호') → EditText
phoneNumberInputBox = "//android.view.View[@content-desc='휴대폰 번호']/following-sibling::android.widget.EditText[1]"
passwordInputBox = "//android.view.View[@content-desc='비밀번호']/following-sibling::android.widget.EditText[1]"
emailInputBox = "//android.view.View[@content-desc='이메일 주소']/following-sibling::*[1][self::android.widget.EditText]"
emailPasswordInputBox = "//android.view.View[@content-desc='비밀번호']/following-sibling::*[1][self::android.widget.EditText]"
lead = "//android.widget.FrameLayout[@resource-id=\"android:id/content\"]/android.widget.FrameLayout/android.view.View/android.view.View/android.view.View/android.view.View[1]/android.widget.ImageView"

" AccessBilityID "
login = "로그인"
logout = "로그아웃"
confirm = "확인"
cancel = "취소"
allAgree = "약관 전체 동의"
next = "다음"
authRequest = "인증요청"
authComplete = "인증완료"
mobileLogin = "모바일로 로그인"
emailLogin = "이메일로 로그인"

" ClassName "
signUpInput = "android.widget.EditText"
widgetImage = "android.widget.ImageView"

OUTLOOK_PKG = "com.microsoft.office.outlook"
OUTLOOK_ID = OUTLOOK_PKG + ":id/"
_last_outlook_code = None  # 직전에 읽은 인증번호 (같은 번호를 다시 읽으면 이전 메일로 판단)


def _find_auth_code_in_source(self):
    """화면 XML(page_source)을 한 번만 받아 메일 본문의 6자리 인증번호를 찾는다.
    (요소마다 get_attribute를 호출하던 방식보다 훨씬 빠름)"""
    found = re.findall(r'<android\.view\.View\b[^>]*\btext="(\d{6})"', self.driver.page_source)
    return found[0] if found else None


def _parse_outlook_time(text, today):
    """메일 헤더의 수신 시각('오후 1:20', '오전 11:25')을 오늘 날짜의 datetime으로 변환.
    날짜가 붙은 표시('11월 17일', '어제' 등)는 오늘 메일이 아니므로 None."""
    m = re.search(r"(오전|오후)\s*(\d{1,2}):(\d{2})", text or "")
    if not m:
        return None
    hour = int(m.group(2)) % 12 + (12 if m.group(1) == "오후" else 0)
    return today.replace(hour=hour, minute=int(m.group(3)), second=0, microsecond=0)


def _tap_latest_mail(self):
    """메일 목록 첫 번째 메일 열기. 목록이 Compose라 행이 요소로 잡히지 않아
    목록 영역(conversation_list)의 위치를 기준으로 첫 행을 탭한다. (기존 고정 좌표 497,358과 동일 위치)"""
    lst = self.driver.find_elements(AppiumBy.ID, OUTLOOK_ID + "conversation_list")
    if lst:
        r = lst[0].rect
        self.driver.tap([(r["x"] + r["width"] // 2, r["y"] + 98)])
    else:
        self.driver.tap([(497, 358)])


def _outlook_to_list(self, max_back=4, wait=10):
    """Outlook 메일 목록 화면(account_button 보임)으로 이동한다.

    이전 실행에서 메일 상세 화면이 열린 채 남아 있으면 account_button이 없어 대기 시간 초과가 났음
    → 보이지 않으면 뒤로가기로 목록까지 돌아온다. 뒤로가기로 앱을 벗어나면 Outlook을 다시 띄운다."""
    self.driver.implicitly_wait(0)
    try:
        for _ in range(max_back + 1):
            if "outlook" not in self.driver.current_package:
                self.driver.activate_app(OUTLOOK_PKG)
                time.sleep(2)
            if self.driver.find_elements(AppiumBy.ID, OUTLOOK_ID + "account_button"):
                return
            self.driver.press_keycode(4)  # 메일 상세 등 → 한 단계 뒤로
            time.sleep(1)
    finally:
        self.driver.implicitly_wait(10)
    WebDriverWait(self.driver, wait).until(lambda d: d.find_elements(AppiumBy.ID, OUTLOOK_ID + "account_button"))


def _outlook_leave_list(self):
    """다음 호출을 위해 Outlook을 메일 목록 화면으로 정리한다. 실패해도 테스트 흐름에는 영향 없음"""
    try:
        _outlook_to_list(self, wait=3)
    except Exception as e:
        print(f"[Outlook 정리] 메일 목록 복귀 실패 (무시): {str(e).splitlines()[0][:100] if str(e) else type(e).__name__}")


def get_outlook_auth_code(self, expected_to=None, max_attempts=5):
    """Outlook Clue 폴더의 최신 메일에서 6자리 인증번호를 읽어 반환한다.

    새 메일 판단 (메일 헤더는 재실행 없이 바로 읽힘 → 오래된 메일이면 재실행 없이 바로 새로고침):
      1) 수신 시각이 이 함수 호출 시각(기기 시계, 분 단위) - 1분 이후일 것
      2) expected_to가 주어지면 받는 사람 주소가 일치할 것
      3) 읽은 인증번호가 직전에 읽은 번호와 다를 것
    메일 본문(인증번호)은 Outlook을 홈으로 보냈다가 다시 실행해야 읽을 수 있어 재실행 단계를 유지한다.
    끝까지 못 찾으면 예외를 발생시킨다.
    반환 시 화면: Outlook (메일 닫기 완료)"""
    global _last_outlook_code
    started = time.time()
    device_now = datetime.datetime.strptime(self.driver.get_device_time("YYYY-MM-DD HH:mm"), "%Y-%m-%d %H:%M")
    not_before = device_now - datetime.timedelta(minutes=1)

    self.driver.press_keycode(3)  # 홈화면
    time.sleep(1)
    if "outlook" not in self.driver.current_package:
        self.driver.activate_app(OUTLOOK_PKG)

    _outlook_to_list(self)  # 메일 상세 화면이 남아 있어도 목록으로 복귀
    self.driver.find_element(AppiumBy.ID, OUTLOOK_ID + "account_button").click()
    clueBtn = self.driver.find_element(AppiumBy.XPATH, "(//*[@resource-id='com.microsoft.office.outlook:id/drawer_folder_composable']//android.widget.TextView[@text='Clue'])[1]")
    clueBtn.click()
    time.sleep(2)

    reason = ""
    for attempt in range(1, max_attempts + 1):
        self.driver.swipe(573, 291, 573, 1320)  # 새로고침
        time.sleep(2)
        _tap_latest_mail(self)

        # 메일이 열릴 때까지 대기 (제목 요소)
        try:
            WebDriverWait(self.driver, 8).until(lambda d: d.find_elements(AppiumBy.ID, OUTLOOK_ID + "conversation_subject"))
        except Exception:
            reason = "메일이 열리지 않음"
            print(f"{reason} - 다시 시도 ({attempt}/{max_attempts})")
            continue

        # 1), 2) 헤더로 새 메일 여부 확인 (재실행 전에 판단)
        mail_time_text = self.driver.find_element(AppiumBy.ID, OUTLOOK_ID + "short_date").text
        to_text = self.driver.find_element(AppiumBy.ID, OUTLOOK_ID + "from").text
        mail_time = _parse_outlook_time(mail_time_text, device_now)
        if mail_time is None or mail_time < not_before:
            reason = f"이전 메일(수신 {mail_time_text})"
        elif expected_to and expected_to.lower() not in to_text.lower():
            reason = f"다른 수신자 메일({to_text.splitlines()[-1]})"
        else:
            reason = ""

        if reason:
            print(f"{reason} - 새 메일 대기 후 다시 시도 ({attempt}/{max_attempts})")
            self.driver.press_keycode(4)  # 메일 닫고 목록으로
            time.sleep(1)
            continue

        # 홈 -> Outlook 재실행 (재실행해야 메일 본문의 인증번호가 화면 구조에 나타남)
        self.driver.press_keycode(3)
        time.sleep(1)
        self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "Outlook").click()

        code = None
        end = time.time() + 6
        while time.time() < end:
            code = _find_auth_code_in_source(self)
            if code:
                break
            time.sleep(1)

        # 3) 직전 번호와 비교
        if code and code != _last_outlook_code:
            _last_outlook_code = code
            print(f"최종 인증번호: {code} (수신 {mail_time_text}, 시도 {attempt}회, {time.time() - started:.1f}초)")
            for officeBack in self.driver.find_elements(AppiumBy.ACCESSIBILITY_ID, "닫기")[:1]:
                officeBack.click()
                time.sleep(1)
            _outlook_leave_list(self)  # 메일이 열린 채 끝나지 않도록 목록으로 정리
            return code

        reason = f"직전과 같은 인증번호({code})" if code else "본문에서 인증번호를 찾지 못함"
        print(f"{reason} - 다시 시도 ({attempt}/{max_attempts})")
        self.driver.press_keycode(4)  # 메일 닫고 목록으로
        time.sleep(1)

    _outlook_leave_list(self)
    raise Exception(f"Outlook에서 새 인증번호를 찾지 못했습니다. 마지막 사유: {reason} ({max_attempts}회 시도)")


def authCode(self, expected_to=None):
    auth_code = get_outlook_auth_code(self, expected_to)

    self.driver.press_keycode(3)
    # 홈화면
    time.sleep(1)

    clue_button = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "Suprema CLUe")
    clue_button.click()
    time.sleep(0.5)

    auth_input_box = self.driver.find_element(AppiumBy.CLASS_NAME, signUpInput)
    auth_input_box.click()
    auth_input_box.send_keys(auth_code)


_seen_teams_codes = set()  # 이미 읽은 휴대폰 인증번호 (가입/재설정/재전송 카드가 같은 분에 섞여도 이전 번호를 다시 읽지 않도록)


def _parse_teams_cards(page_source):
    """Teams 채널 화면 XML에서 인증 카드 목록을 위→아래(오래된→최신) 순서로 추출.
    Workflows 카드는 WebView 안의 TextView 'text'에만 내용이 있고 content-desc는 비어 있으므로
    content-desc가 아닌 text 속성을 순서대로 읽는다. (예전 webhook 카드도 text에 내용이 있음)
    반환: [{"time": '오후 8:47', "target": '01039512139', "code": '086007'}, ...]"""
    cards, cur_time, cur_target = [], None, None
    for m in re.finditer(r'<[^>]*?\btext="([^"]*)"[^>]*>', page_source):
        node, text = m.group(0), html.unescape(m.group(1))
        if "message_status" in node or re.fullmatch(r"(\d{4}년 \d{1,2}월 \d{1,2}일 |\d{1,2}월 \d{1,2}일 )?(오전|오후) \d{1,2}:\d{2}", text):  # 카드 헤더의 수신 시각
            cur_time, cur_target = text, None
            continue
        t = re.search(r"대상\((\d+)\)", text)  # '가입 인증코드 대상(010...)' / '패스워드 찾기 대상(010...)'
        if t:
            cur_target = t.group(1)
        c = re.search(r"\[(\d{6})\]", text)    # '... 인증번호는 [123456] 입니다.'
        if c:
            cards.append({"time": cur_time, "target": cur_target, "code": c.group(1)})
    return cards


def get_teams_auth_code(self, phone_number=None, timeout=25):
    """Teams 'CLUe 인증 코드 수신채널'에서 최신 휴대폰 인증번호를 읽어 반환한다.
    새 카드 판단:
      1) 카드 수신 시각이 이 함수 호출 시각(기기 시계, 분 단위) - 1분 ~ 현재 사이일 것
      2) phone_number가 주어지면 카드의 '대상(번호)'가 일치할 것
      3) 이번 실행에서 이미 읽은 번호가 아닐 것
    Workflows 카드는 WebView라 채널 진입 후 몇 초 뒤에 내용이 나타나므로 timeout까지 반복 확인한다.
    반환 시 화면: Teams 채널 화면"""
    started = time.time()
    device_now = datetime.datetime.strptime(self.driver.get_device_time("YYYY-MM-DD HH:mm"), "%Y-%m-%d %H:%M")
    not_before = device_now - datetime.timedelta(minutes=1)
    target = re.sub(r"\D", "", phone_number) if phone_number else None

    self.driver.press_keycode(3)  # 홈화면
    time.sleep(1)
    self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "Teams").click()

    # Teams UI 변경: 하단 '채널' 탭 제거 → '채팅' 탭의 '팀 및 채널' 섹션에서 채널 선택
    # 직전 실행이 채널 화면에서 끝났으면 Teams 가 채널 화면으로 바로 열려 하단 탭이 없음 → 탭이 보일 때까지 뒤로가기
    chat_tab = "//android.widget.TextView[@resource-id='com.microsoft.teams:id/bb_bottom_bar_title' and @text='채팅']"
    self.driver.implicitly_wait(5)
    try:
        for _ in range(3):
            if self.driver.find_elements(AppiumBy.XPATH, chat_tab):
                break
            self.driver.back()
            time.sleep(1)
    finally:
        self.driver.implicitly_wait(10)
    self.driver.find_element(AppiumBy.XPATH, chat_tab).click()
    # 채팅 탭 진입 직후 목록이 다시 그려지면 StaleElementReference 가 나므로 다시 찾아 클릭 (최대 3회)
    channel = "//android.widget.TextView[@resource-id='com.microsoft.teams:id/teams_channel_text' and @text='CLUe 인증 코드 수신채널']"
    for attempt in range(3):
        try:
            self.driver.find_element(AppiumBy.XPATH, channel).click()
            break
        except StaleElementReferenceException:
            if attempt == 2:
                raise
            time.sleep(1)

    reason, polls = "채널 카드 없음", 0
    while time.time() - started < timeout:
        time.sleep(1)
        polls += 1
        if polls % 6 == 0:  # 6초마다 맨 아래(최신)로 스크롤
            self.driver.swipe(540, 1700, 540, 700, 300)

        cards = _parse_teams_cards(self.driver.page_source)
        if target:
            cards = [c for c in cards if c["target"] == target]
        if not cards:
            reason = f"대상({target}) 카드 없음" if target else "채널 카드 없음"
            continue

        latest = cards[-1]
        # 오늘 카드는 '오후 8:47'처럼 시각만 표시됨. '6월 16일 오후 6:24'처럼 날짜가 붙으면 이전 카드
        is_today = bool(re.fullmatch(r"(오전|오후) \d{1,2}:\d{2}", latest["time"] or ""))
        card_time = _parse_outlook_time(latest["time"], device_now) if is_today else None
        if card_time is None or not (not_before <= card_time <= device_now + datetime.timedelta(minutes=1)):
            reason = f"이전 카드(수신 {latest['time']}, 대상 {latest['target']}, {latest['code']})"
            continue
        if latest["code"] in _seen_teams_codes:
            reason = f"이미 읽은 인증번호({latest['code']})"
            continue

        _seen_teams_codes.add(latest["code"])
        print(f"Teams 인증번호: {latest['code']} (대상 {latest['target']}, 수신 {latest['time']}, {time.time() - started:.1f}초)")
        return latest["code"]

    raise Exception(f"Teams 인증 코드 수신채널에서 새 인증번호를 찾지 못했습니다. 마지막 사유: {reason} ({timeout}초)")


def _return_to_clue(self):
    """Teams 등 다른 앱에서 홈 화면을 거쳐 CLUe 앱으로 돌아온다 (실패해도 무시)"""
    try:
        self.driver.press_keycode(3)
        time.sleep(1)
        self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "Suprema CLUe").click()
        time.sleep(0.5)
    except Exception as e:
        print(f"[정리] CLUe 앱 복귀 실패 (무시): {str(e)[:100]}")


def get_mobile_code_and_return(self, phone_number=None, timeout=25):
    """Teams 에서 휴대폰 인증번호를 읽고 CLUe 앱으로 돌아온다. (입력은 하지 않음) 반환: 인증번호
    인증번호를 못 찾아 예외가 나도 CLUe 앱으로는 돌아온 뒤 예외를 다시 던진다.
    (Teams 화면에 남아 있으면 다음 서브 TC 의 go_main 까지 연쇄 실패함)"""
    try:
        num_value = get_teams_auth_code(self, phone_number, timeout=timeout)
    except Exception:
        _return_to_clue(self)
        raise

    teamsBack = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "뒤로")
    teamsBack.click()
    time.sleep(0.3)

    self.driver.press_keycode(3)
    #홈화면
    time.sleep(1)

    clue_button = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "Suprema CLUe")
    clue_button.click()
    time.sleep(0.5)
    return num_value


def authCode_mobile(self, phone_number=None):
    """Teams 에서 휴대폰 인증번호를 읽어 CLUe 인증번호 입력창에 입력한다. 반환: 입력한 인증번호"""
    num_value = get_mobile_code_and_return(self, phone_number)

    auth_input_box = self.driver.find_element(AppiumBy.CLASS_NAME, signUpInput)
    auth_input_box.click()
    auth_input_box.send_keys(num_value)
    return num_value


def placeInviteEmail(self, placeId, emailAddress, role):
    url1 = "https://api.moon.supremainc.com/stage/v1/accounts/login/email"
    headers1 = {
        "Content-Type": "application/json"
    }
    body1 = {
        "email": "kjjung+pga@suprema.co.kr",
        "password": "Kjstar36!!",
        "authDeviceType": "WEB_BROWSER"
    }
    response1 = requests.post(url1, headers=headers1, json=body1)
    print("Status Code:", response1.status_code)
    try:
        print("Response JSON:", response1.json())
    except Exception:
        print("Response Text:", response1.text)

    auth_code2 = get_outlook_auth_code(self, "kjjung+pga@suprema.co.kr")

    url2 = "https://api.moon.supremainc.com/stage/v1/accounts/login/two-factor"
    headers2 = {
        "Content-Type": "application/json"
    }
    body2 = {
        "email": "kjjung+pga@suprema.co.kr",
        "twoFactor": auth_code2,
        "authDeviceType": "WEB_BROWSER"
    }
    time.sleep(1)
    response2 = requests.post(url2, headers=headers2, json=body2)
    if response2.status_code == 200:
        data = response2.json().get("data", {})
        access_token = data.get("accessToken")
        refresh_token = data.get("refreshToken")
        print("Access Token:", access_token)
        print("Refresh Token:", refresh_token)
    else:
        print("토큰 발급 실패:", response2.text)
        return  # 또는 raise Exception("토큰 발급 실패")

    url = f"https://api.moon.supremainc.com/stage/v1/places/{placeId}/invite-email"
    # 현재 공간 그룹에서 발급된 API Key로 동작이 안되어 SO계정 로그인 후 해당 토큰으로 임시로 넣어둠, 테스트 할때 마다 토근 입력해야 됨
    #token = "eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9.eyJ0dGMiOiJhYyIsImR0YyI6IndiIiwiZXhwIjoxNzUzNDE3Mjk3LCJyaWMiOjE3OCwiaWF0IjoxNzUzNDEzNjk3fQ.ALhZ53j8gSvmKPFLeL5oS4d3WuIAM7bBIZgo_4DaZfA"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json"
    }
    body = {
        "invitees": [
            {
                "email": emailAddress,
                "role": role
            }
        ]
    }
    response = requests.post(url, headers=headers, json=body)
    print("Status Code:", response.status_code)
    try:
        print("Response JSON:", response.json())
    except Exception:
        print("Response Text:", response.text)

    self.driver.press_keycode(3)
    # 홈화면
    time.sleep(0.5)

    clue_button = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "Suprema CLUe")
    clue_button.click()
    time.sleep(0.5)

def placeInvitePhone(self, placeId,countryCode, phoneNumber, role):
    url1 = "https://api.moon.supremainc.com/stage/v1/accounts/login/email"
    headers1 = {
        "Content-Type": "application/json"
    }
    body1 = {
        "email": "kjjung+pga@suprema.co.kr",
        "password": "Kjstar36!!",
        "authDeviceType": "WEB_BROWSER"
    }
    response1 = requests.post(url1, headers=headers1, json=body1)
    print("Status Code:", response1.status_code)
    try:
        print("Response JSON:", response1.json())
    except Exception:
        print("Response Text:", response1.text)

    if response1.status_code == 200:
        print("로그인 성공")
    else:
        print("로그인 실패")

    auth_code = get_outlook_auth_code(self, "kjjung+pga@suprema.co.kr")

    while True:
        url2 = "https://api.moon.supremainc.com/stage/v1/accounts/login/two-factor"
        headers2 = {
            "Content-Type": "application/json"
        }
        body2 = {
            "email": "kjjung+pga@suprema.co.kr",
            "twoFactor": auth_code,
            "authDeviceType": "WEB_BROWSER"
        }
        time.sleep(1)
        response2 = requests.post(url2, headers=headers2, json=body2)
        time.sleep(2)
        if response2.status_code == 200:
            data = response2.json().get("data", {})
            access_token = data.get("accessToken")
            refresh_token = data.get("refreshToken")
            print("Access Token:", access_token)
            print("Refresh Token:", refresh_token)
            break
        else:
            print("토큰 발급 실패:", response2.text)
            time.sleep(2)
            return  # 또는 raise Exception("토큰 발급 실패")

    url = f"https://api.moon.supremainc.com/stage/v1/places/{placeId}/invite-phone"
    # 현재 공간 그룹에서 발급된 API Key로 동작이 안되어 SO계정 로그인 후 해당 토큰으로 임시로 넣어둠, 테스트 할때 마다 토근 입력해야 됨
    #token = "eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9.eyJ0dGMiOiJhYyIsImR0YyI6IndiIiwiZXhwIjoxNzUzNDE3Mjk3LCJyaWMiOjE3OCwiaWF0IjoxNzUzNDEzNjk3fQ.ALhZ53j8gSvmKPFLeL5oS4d3WuIAM7bBIZgo_4DaZfA"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json"
    }
    body = {
        "invitees": [
             {
                "countryCode": countryCode,
                "phone": phoneNumber,
                "role": role
            }
        ]
    }
    response = requests.post(url, headers=headers, json=body)
    print("Status Code:", response.status_code)
    try:
        print("Response JSON:", response.json())
    except Exception:
        print("Response Text:", response.text)

    self.driver.press_keycode(3)
    # 홈화면
    time.sleep(0.5)

    clue_button = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "Suprema CLUe")
    clue_button.click()
    time.sleep(0.5)

    self.driver.press_keycode(3)
    # 홈화면
    time.sleep(0.5)

    clue_button = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "Suprema CLUe")
    clue_button.click()
    time.sleep(0.5)

def signUpEmail(self, emailAddress): #랜덤 이메일 회원가입
    signUp = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "회원가입")
    signUp.click()

    agree = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, allAgree)
    agree.click()

    nextBtn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, next)
    nextBtn.click()
    time.sleep(0.5)

    emailInput = self.driver.find_element(AppiumBy.CLASS_NAME, signUpInput)
    emailInput.click()
    emailInput.send_keys(emailAddress)

    #self.driver.hide_keyboard()

    authBtn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, authRequest)
    authBtn.click()
    time.sleep(2)

    authCode(self, emailAddress)

    authComBtn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, authComplete)
    authComBtn.click()

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "이메일 주소").is_displayed()
    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, emailAddress).is_displayed()

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "이름").is_displayed()
    nameInput = self.driver.find_element(AppiumBy.XPATH, "//android.widget.ScrollView/android.widget.EditText[1]")
    nameInput.click()
    nameInput.send_keys("Test singUP")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "비밀번호").is_displayed()
    passwordInput = self.driver.find_element(AppiumBy.XPATH, "//android.widget.ScrollView/android.widget.EditText[2]")
    passwordInput.click()
    passwordInput.send_keys("Kjstar36!!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "비밀번호 재입력").is_displayed()
    rePasswordInput = self.driver.find_element(AppiumBy.XPATH, "//android.widget.ScrollView/android.widget.EditText[3]")
    rePasswordInput.click()
    rePasswordInput.send_keys("Kjstar36!!")

    self.driver.hide_keyboard()

    startBtn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "시작하기")
    startBtn.click()

def signUpMobile(self, mobileNumber): #랜덤 폰번호 회원가입
    signUp = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "회원가입")
    signUp.click()

    agree = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "약관 전체 동의")
    agree.click()

    nextBtn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "다음")
    nextBtn.click()

    mobileSel = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "모바일")
    mobileSel.click()
    time.sleep(1)

    mobileInput = self.driver.find_element(AppiumBy.CLASS_NAME, "android.widget.EditText")
    mobileInput.click()
    mobileInput.send_keys(mobileNumber)

    authRequest = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "인증요청")
    authRequest.click()
    time.sleep(0.5)

    authCode_mobile(self, mobileNumber)

    #self.driver.hide_keyboard()

    authApply = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "인증완료")
    authApply.click()

    time.sleep(0.1)

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "휴대폰 번호").is_displayed()

    phoneNumber1 = re.sub(r"(\d{3})(\d{4})(\d{4})", r"\1 \2 \3", mobileNumber)
    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, phoneNumber1)

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "이름").is_displayed()
    nameInput = self.driver.find_element(AppiumBy.XPATH, "//android.widget.ScrollView/android.widget.EditText[1]")
    nameInput.click()
    nameInput.send_keys("Test SingUP")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "비밀번호").is_displayed()
    passwordInput = self.driver.find_element(AppiumBy.XPATH, "//android.widget.ScrollView/android.widget.EditText[2]")
    passwordInput.click()
    passwordInput.send_keys("Kjstar36!!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "비밀번호 재입력").is_displayed()
    rePasswordInput = self.driver.find_element(AppiumBy.XPATH, "//android.widget.ScrollView/android.widget.EditText[3]")
    rePasswordInput.click()
    rePasswordInput.send_keys("Kjstar36!!")

    self.driver.hide_keyboard()

    startBtn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "시작하기")
    startBtn.click()

def mobilePlaceSetting(self, mobileNumber):
    login_button = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, mobileLogin)
    login_button.click()

    phone_input_box = self.driver.find_element(AppiumBy.XPATH, phoneNumberInputBox)
    phone_input_box.click()
    phone_input_box.send_keys("01020905304")

    password_input_box = self.driver.find_element(AppiumBy.XPATH, passwordInputBox)
    password_input_box.click()
    password_input_box.send_keys("Kjstar36!!")

    login_button = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, login)
    login_button.click()

    placeMove = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "지문 카드 테스트")
    placeMove.click()
    time.sleep(0.5)

    placeInput = self.driver.find_element(AppiumBy.CLASS_NAME, signUpInput)
    placeInput.click()
    placeInput.send_keys("비디오 공간")

    placeSeachBtn = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='비디오 공간']/following-sibling::*[1][self::android.widget.ImageView]")
    placeSeachBtn.click()

    placeSel = self.driver.find_element(AppiumBy.XPATH, "//android.widget.FrameLayout[@resource-id='android:id/content']/android.widget.FrameLayout/android.view.View/android.view.View/android.view.View/android.view.View/android.view.View[2]/android.widget.ImageView")
    placeSel.click()
    time.sleep(0.3)

    open_place_setting(self)

    adminInvite = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "관리자 초대")
    adminInvite.click()

    mobileInvite = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "직접 입력")
    mobileInvite.click()

    mobileInputBox = self.driver.find_element(AppiumBy.CLASS_NAME, signUpInput)
    mobileInputBox.click()
    mobileInputBox.clear()
    mobileInputBox.send_keys(mobileNumber)

    inviteBtn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "초대하기")
    inviteBtn.click()
    time.sleep(1)

    for _ in range(3):
        self.driver.press_keycode(4)
        time.sleep(1)

    logoutBtn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, logout)
    logoutBtn.click()

    confirmBtn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, confirm)
    confirmBtn.click()

def emailPlaceSetting(self, emailAdress):
    login_button = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, emailLogin)
    login_button.click()

    email_input_box = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='이메일 주소']/following-sibling::*[1][self::android.widget.EditText]")
    email_input_box.click()
    email_input_box.send_keys("kjjung+p1@suprema.co.kr")

    password_input_box = self.driver.find_element(AppiumBy.XPATH, emailPasswordInputBox)
    password_input_box.click()
    password_input_box.send_keys("Kjstar36!!")

    login_button = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, login)
    login_button.click()

    authCode(self, emailAdress)

    self.driver.hide_keyboard()

    authApply = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, authComplete)
    authApply.click()

    placeMove = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "지문 카드 테스트")
    placeMove.click()
    time.sleep(0.5)

    placeInput = self.driver.find_element(AppiumBy.CLASS_NAME, signUpInput)
    placeInput.click()
    placeInput.send_keys("비디오 공간")

    placeSeachBtn = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='비디오 공간']/following-sibling::*[1][self::android.widget.ImageView]")
    placeSeachBtn.click()

    placeSel = self.driver.find_element(AppiumBy.XPATH, "//android.widget.FrameLayout[@resource-id='android:id/content']/android.widget.FrameLayout/android.view.View/android.view.View/android.view.View/android.view.View/android.view.View[2]/android.widget.ImageView")
    placeSel.click()
    time.sleep(0.3)

    open_place_setting(self)

    adminInvite = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "관리자 초대")
    adminInvite.click()

    emailInvite = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "이메일")
    emailInvite.click()

    emailInputBox = self.driver.find_element(AppiumBy.CLASS_NAME, signUpInput)
    emailInputBox.click()
    emailInputBox.send_keys(emailAdress)

    inviteBtn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "초대하기")
    inviteBtn.click()
    time.sleep(1)

    for _ in range(3):
        self.driver.press_keycode(4)

    logoutBtn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, logout)
    logoutBtn.click()

    confirmBtn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, confirm)
    confirmBtn.click()

def passwordValidtion(self):
    input = "//android.widget.ScrollView/android.widget.EditText[2]"
    passInput1 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput1.click()
    passInput1.send_keys("Suprem!")

    lookBtn = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='•••••••']/following-sibling::*[1][self::android.widget.ImageView]")
    lookBtn.click()
    pass1 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprem!']")
    text1 = pass1.get_attribute('text')
    print(f"추출한 text 값 : {text1}")
    self.assertEqual(text1, "Suprem!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.").is_displayed()
    errorText1 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.']")
    contentDesc1 = errorText1.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc1}")
    self.assertEqual(contentDesc1, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.")

    passInput1.clear()
    print("--------------- 비밀번호 Suprem! 완료")

    passInput2 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput2.click()
    passInput2.send_keys("Suprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!")

    pass2 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!']")
    text2 = pass2.get_attribute('text')
    print(f"추출한 text 값 : {text2}")
    self.assertEqual(text2, "Suprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.").is_displayed()
    errorText2 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.']")
    contentDesc2 = errorText2.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc2}")
    self.assertEqual(contentDesc2, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.")

    passInput2.clear()
    print("--------------- 비밀번호 Suprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100! 완료")

    passInput3 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput3.click()
    passInput3.send_keys("suprema-100!")

    pass3 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='suprema-100!']")
    text3 = pass3.get_attribute('text')
    print(f"추출한 text 값 : {text3}")
    self.assertEqual(text3, "suprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.").is_displayed()
    errorText3 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.']")
    contentDesc3 = errorText3.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc3}")
    self.assertEqual(contentDesc3, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.")

    passInput3.clear()
    print("---------------  비밀번호 suprema-100! 완료")

    passInput4 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput4.click()
    passInput4.send_keys("SUPREMA-100!")

    pass4 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='SUPREMA-100!']")
    text4 = pass4.get_attribute('text')
    print(f"추출한 text 값 : {text4}")
    self.assertEqual(text4, "SUPREMA-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.").is_displayed()
    errorText4 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.']")
    contentDesc4 = errorText4.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc4}")
    self.assertEqual(contentDesc4, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.")

    passInput4.clear()
    print("--------------- 비밀번호 SUPREMA-100! 완료")

    passInput5 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput5.click()
    passInput5.send_keys("Suprema!")

    pass5 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprema!']")
    text5 = pass5.get_attribute('text')
    print(f"추출한 text 값 : {text5}")
    self.assertEqual(text5, "Suprema!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.").is_displayed()
    errorText5 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.']")
    contentDesc5 = errorText5.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc5}")
    self.assertEqual(contentDesc5, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.")

    passInput5.clear()
    print("--------------- 비밀번호 Suprema! 완료")

    passInput6 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput6.click()
    passInput6.send_keys("Suprema100")

    pass6 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprema100']")
    text6 = pass6.get_attribute('text')
    print(f"추출한 text 값 : {text6}")
    self.assertEqual(text6, "Suprema100")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.").is_displayed()
    errorText6 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.']")
    contentDesc6 = errorText6.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc6}")
    self.assertEqual(contentDesc6, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.")

    passInput6.clear()
    print("--------------- 비밀번호 Suprema100 완료")

    passInput7 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput7.click()
    passInput7.send_keys("Suprema-123!")

    pass7 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprema-123!']")
    text7 = pass7.get_attribute('text')
    print(f"추출한 text 값 : {text7}")
    self.assertEqual(text7, "Suprema-123!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)").is_displayed()
    errorText7 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)']")
    contentDesc7 = errorText7.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc7}")
    self.assertEqual(contentDesc7, "연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)")

    passInput7.clear()
    print("--------------- 비밀번호 Suprema-123! 완료")

    passInput8 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput8.click()
    passInput8.send_keys("ABCSuprema-100!")

    pass8 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='ABCSuprema-100!']")
    text8 = pass8.get_attribute('text')
    print(f"추출한 text 값 : {text8}")
    self.assertEqual(text8, "ABCSuprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)").is_displayed()
    errorText8 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)']")
    contentDesc8 = errorText8.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc8}")
    self.assertEqual(contentDesc8, "연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)")

    passInput8.clear()
    print("--------------- 비밀번호 ABCSuprema-100! 완료")

    passInput9 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput9.click()
    passInput9.send_keys("abcSuprema-100!")

    pass9 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='abcSuprema-100!']")
    text9 = pass9.get_attribute('text')
    print(f"추출한 text 값 : {text9}")
    self.assertEqual(text9, "abcSuprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)").is_displayed()
    errorText9 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)']")
    contentDesc9 = errorText9.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc9}")
    self.assertEqual(contentDesc9, "연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)")

    passInput9.clear()
    print("--------------- 비밀번호 abcSuprema-100! 완료")

    passInput10 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput10.click()
    passInput10.send_keys("SSSuprema-100!")

    pass10 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='SSSuprema-100!']")
    text10 = pass10.get_attribute('text')
    print(f"추출한 text 값 : {text10}")
    self.assertEqual(text10, "SSSuprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "동일 문자 3번 이상 연속 반복할 수 없습니다.").is_displayed()
    errorText10 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='동일 문자 3번 이상 연속 반복할 수 없습니다.']")
    contentDesc10 = errorText10.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc10}")
    self.assertEqual(contentDesc10, "동일 문자 3번 이상 연속 반복할 수 없습니다.")

    passInput10.clear()
    print("--------------- 비밀번호 SSSuprema-100! 완료")

    passInput11 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput11.click()
    passInput11.send_keys("Suprema-111!")

    pass11 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprema-111!']")
    text11 = pass11.get_attribute('text')
    print(f"추출한 text 값 : {text11}")
    self.assertEqual(text11, "Suprema-111!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "동일 문자 3번 이상 연속 반복할 수 없습니다.").is_displayed()
    errorText11 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='동일 문자 3번 이상 연속 반복할 수 없습니다.']")
    contentDesc11 = errorText11.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc11}")
    self.assertEqual(contentDesc11, "동일 문자 3번 이상 연속 반복할 수 없습니다.")

    passInput11.clear()
    print("--------------- 비밀번호 Suprema-111! 완료")

    passInput12 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput12.click()
    passInput12.send_keys("sssSuprema-100!")

    pass12 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='sssSuprema-100!']")
    text12 = pass12.get_attribute('text')
    print(f"추출한 text 값 : {text12}")
    self.assertEqual(text12, "sssSuprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "동일 문자 3번 이상 연속 반복할 수 없습니다.").is_displayed()
    errorText12 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='동일 문자 3번 이상 연속 반복할 수 없습니다.']")
    contentDesc12 = errorText12.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc12}")
    self.assertEqual(contentDesc12, "동일 문자 3번 이상 연속 반복할 수 없습니다.")

    passInput12.clear()
    print("--------------- 비밀번호 sssSuprema-100! 완료")

def RePasswordValidtion(self):

    input2 = "//android.widget.ScrollView/android.widget.EditText[3]"

    passInput1 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput1.click()
    passInput1.send_keys("Suprem!")

    lookBtn = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='•••••••']/following-sibling::*[1][self::android.widget.ImageView]")
    lookBtn.click()
    pass1 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprem!']")
    text1 = pass1.get_attribute('text')
    print(f"추출한 text 값 : {text1}")
    self.assertEqual(text1, "Suprem!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.").is_displayed()
    errorText1 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.']")
    contentDesc1 = errorText1.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc1}")
    self.assertEqual(contentDesc1, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.")

    passInput1.clear()
    print("--------------- 비밀번호 Suprem! 완료")

    passInput2 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput2.click()
    passInput2.send_keys("Suprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!")

    pass2 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!']")
    text2 = pass2.get_attribute('text')
    print(f"추출한 text 값 : {text2}")
    self.assertEqual(text2, "Suprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.").is_displayed()
    errorText2 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.']")
    contentDesc2 = errorText2.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc2}")
    self.assertEqual(contentDesc2, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.")

    passInput2.clear()
    print("--------------- 비밀번호 Suprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100! 완료")

    passInput3 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput3.click()
    passInput3.send_keys("suprema-100!")

    pass3 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='suprema-100!']")
    text3 = pass3.get_attribute('text')
    print(f"추출한 text 값 : {text3}")
    self.assertEqual(text3, "suprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.").is_displayed()
    errorText3 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.']")
    contentDesc3 = errorText3.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc3}")
    self.assertEqual(contentDesc3, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.")

    passInput3.clear()
    print("---------------  비밀번호 suprema-100! 완료")

    passInput4 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput4.click()
    passInput4.send_keys("SUPREMA-100!")

    pass4 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='SUPREMA-100!']")
    text4 = pass4.get_attribute('text')
    print(f"추출한 text 값 : {text4}")
    self.assertEqual(text4, "SUPREMA-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.").is_displayed()
    errorText4 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.']")
    contentDesc4 = errorText4.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc4}")
    self.assertEqual(contentDesc4, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.")

    passInput4.clear()
    print("--------------- 비밀번호 SUPREMA-100! 완료")

    passInput5 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput5.click()
    passInput5.send_keys("Suprema!")

    pass5 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprema!']")
    text5 = pass5.get_attribute('text')
    print(f"추출한 text 값 : {text5}")
    self.assertEqual(text5, "Suprema!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.").is_displayed()
    errorText5 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.']")
    contentDesc5 = errorText5.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc5}")
    self.assertEqual(contentDesc5, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.")

    passInput5.clear()
    print("--------------- 비밀번호 Suprema! 완료")

    passInput6 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput6.click()
    passInput6.send_keys("Suprema100")

    pass6 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprema100']")
    text6 = pass6.get_attribute('text')
    print(f"추출한 text 값 : {text6}")
    self.assertEqual(text6, "Suprema100")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.").is_displayed()
    errorText6 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.']")
    contentDesc6 = errorText6.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc6}")
    self.assertEqual(contentDesc6, "8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.")

    passInput6.clear()
    print("--------------- 비밀번호 Suprema100 완료")

    passInput7 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput7.click()
    passInput7.send_keys("Suprema-123!")

    pass7 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprema-123!']")
    text7 = pass7.get_attribute('text')
    print(f"추출한 text 값 : {text7}")
    self.assertEqual(text7, "Suprema-123!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)").is_displayed()
    errorText7 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)']")
    contentDesc7 = errorText7.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc7}")
    self.assertEqual(contentDesc7, "연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)")

    passInput7.clear()
    print("--------------- 비밀번호 Suprema-123! 완료")

    passInput8 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput8.click()
    passInput8.send_keys("ABCSuprema-100!")

    pass8 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='ABCSuprema-100!']")
    text8 = pass8.get_attribute('text')
    print(f"추출한 text 값 : {text8}")
    self.assertEqual(text8, "ABCSuprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)").is_displayed()
    errorText8 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)']")
    contentDesc8 = errorText8.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc8}")
    self.assertEqual(contentDesc8, "연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)")

    passInput8.clear()
    print("--------------- 비밀번호 ABCSuprema-100! 완료")

    passInput9 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput9.click()
    passInput9.send_keys("abcSuprema-100!")

    pass9 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='abcSuprema-100!']")
    text9 = pass9.get_attribute('text')
    print(f"추출한 text 값 : {text9}")
    self.assertEqual(text9, "abcSuprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)").is_displayed()
    errorText9 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)']")
    contentDesc9 = errorText9.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc9}")
    self.assertEqual(contentDesc9, "연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)")

    passInput9.clear()
    print("--------------- 비밀번호 abcSuprema-100! 완료")

    passInput10 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput10.click()
    passInput10.send_keys("SSSuprema-100!")

    pass10 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='SSSuprema-100!']")
    text10 = pass10.get_attribute('text')
    print(f"추출한 text 값 : {text10}")
    self.assertEqual(text10, "SSSuprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "동일 문자 3번 이상 연속 반복할 수 없습니다.").is_displayed()
    errorText10 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='동일 문자 3번 이상 연속 반복할 수 없습니다.']")
    contentDesc10 = errorText10.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc10}")
    self.assertEqual(contentDesc10, "동일 문자 3번 이상 연속 반복할 수 없습니다.")

    passInput10.clear()
    print("--------------- 비밀번호 SSSuprema-100! 완료")

    passInput11 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput11.click()
    passInput11.send_keys("Suprema-111!")

    pass11 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprema-111!']")
    text11 = pass11.get_attribute('text')
    print(f"추출한 text 값 : {text11}")
    self.assertEqual(text11, "Suprema-111!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "동일 문자 3번 이상 연속 반복할 수 없습니다.").is_displayed()
    errorText11 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='동일 문자 3번 이상 연속 반복할 수 없습니다.']")
    contentDesc11 = errorText11.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc11}")
    self.assertEqual(contentDesc11, "동일 문자 3번 이상 연속 반복할 수 없습니다.")

    passInput11.clear()
    print("--------------- 비밀번호 Suprema-111! 완료")

    passInput12 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput12.click()
    passInput12.send_keys("sssSuprema-100!")

    pass12 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='sssSuprema-100!']")
    text12 = pass12.get_attribute('text')
    print(f"추출한 text 값 : {text12}")
    self.assertEqual(text12, "sssSuprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "동일 문자 3번 이상 연속 반복할 수 없습니다.").is_displayed()
    errorText12 = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='동일 문자 3번 이상 연속 반복할 수 없습니다.']")
    contentDesc12 = errorText12.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc12}")
    self.assertEqual(contentDesc12, "동일 문자 3번 이상 연속 반복할 수 없습니다.")

    passInput12.clear()
    print("--------------- 비밀번호 sssSuprema-100! 완료")

def resetPasswordValidtion(self):

    element = self.driver.find_element(AppiumBy.XPATH,  "//android.view.View[contains(@content-desc, '휴대폰 번호') and contains(@content-desc, '비밀번호')and contains(@content-desc, '비밀번호 재입력')]")

    content = element.get_attribute('contentDescription')

    match = re.search(r'휴대폰 번호\n(\d+)\n비밀번호\n비밀번호 재입력', content)
    if  match:
        phone_number = match.group(1)
        print(f"추출한 휴대폰 번호: {phone_number}")

    input = f"//android.view.View[@content-desc='휴대폰 번호\n{phone_number}\n비밀번호\n비밀번호 재입력']/android.widget.EditText[1]"

    passInput1 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput1.click()
    passInput1.send_keys("Suprem!")

    lookBtn = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='•••••••']/following-sibling::*[1][self::android.widget.ImageView]")
    lookBtn.click()
    pass1 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprem!']")
    text1 = pass1.get_attribute('text')
    print(f"추출한 text 값 : {text1}")
    self.assertEqual(text1, "Suprem!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.\n비밀번호 재입력").is_displayed()

    passInput1.clear()

    print("--------------- 비밀번호 Suprem! 완료")

    passInput2 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput2.click()
    passInput2.send_keys("Suprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!")

    pass2 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!']")
    text2 = pass2.get_attribute('text')
    print(f"추출한 text 값 : {text2}")
    self.assertEqual(text2, "Suprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.\n비밀번호 재입력").is_displayed()

    passInput2.clear()

    print("--------------- 비밀번호 Suprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100! 완료")

    passInput3 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput3.click()
    passInput3.send_keys("suprema-100!")

    pass3 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='suprema-100!']")
    text3 = pass3.get_attribute('text')
    print(f"추출한 text 값 : {text3}")
    self.assertEqual(text3, "suprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.\n비밀번호 재입력").is_displayed()

    passInput3.clear()

    print("---------------  비밀번호 suprema-100! 완료")

    passInput4 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput4.click()
    passInput4.send_keys("SUPREMA-100!")

    pass4 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='SUPREMA-100!']")
    text4 = pass4.get_attribute('text')
    print(f"추출한 text 값 : {text4}")
    self.assertEqual(text4, "SUPREMA-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.\n비밀번호 재입력").is_displayed()

    passInput4.clear()

    print("--------------- 비밀번호 SUPREMA-100! 완료")

    passInput5 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput5.click()
    passInput5.send_keys("Suprema!")

    pass5 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprema!']")
    text5 = pass5.get_attribute('text')
    print(f"추출한 text 값 : {text5}")
    self.assertEqual(text5, "Suprema!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.\n비밀번호 재입력").is_displayed()

    passInput5.clear()

    print("--------------- 비밀번호 Suprema! 완료")

    passInput6 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput6.click()
    passInput6.send_keys("Suprema100")

    pass6 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprema100']")
    text6 = pass6.get_attribute('text')
    print(f"추출한 text 값 : {text6}")
    self.assertEqual(text6, "Suprema100")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.\n비밀번호 재입력").is_displayed()

    passInput6.clear()
    print("--------------- 비밀번호 Suprema100 완료")

    passInput7 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput7.click()
    passInput7.send_keys("Suprema-123!")

    pass7 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprema-123!']")
    text7 = pass7.get_attribute('text')
    print(f"추출한 text 값 : {text7}")
    self.assertEqual(text7, "Suprema-123!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)\n비밀번호 재입력").is_displayed()

    passInput7.clear()

    print("--------------- 비밀번호 Suprema-123! 완료")

    passInput8 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput8.click()
    passInput8.send_keys("ABCSuprema-100!")

    pass8 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='ABCSuprema-100!']")
    text8 = pass8.get_attribute('text')
    print(f"추출한 text 값 : {text8}")
    self.assertEqual(text8, "ABCSuprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)\n비밀번호 재입력").is_displayed()

    passInput8.clear()

    print("--------------- 비밀번호 ABCSuprema-100! 완료")

    passInput9 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput9.click()
    passInput9.send_keys("abcSuprema-100!")

    pass9 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='abcSuprema-100!']")
    text9 = pass9.get_attribute('text')
    print(f"추출한 text 값 : {text9}")
    self.assertEqual(text9, "abcSuprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)\n비밀번호 재입력").is_displayed()

    passInput9.clear()

    print("--------------- 비밀번호 abcSuprema-100! 완료")

    passInput10 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput10.click()
    passInput10.send_keys("SSSuprema-100!")

    pass10 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='SSSuprema-100!']")
    text10 = pass10.get_attribute('text')
    print(f"추출한 text 값 : {text10}")
    self.assertEqual(text10, "SSSuprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n동일 문자 3번 이상 연속 반복할 수 없습니다.\n비밀번호 재입력").is_displayed()

    passInput10.clear()

    print("--------------- 비밀번호 SSSuprema-100! 완료")

    passInput11 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput11.click()
    passInput11.send_keys("Suprema-111!")

    pass11 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprema-111!']")
    text11 = pass11.get_attribute('text')
    print(f"추출한 text 값 : {text11}")
    self.assertEqual(text11, "Suprema-111!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n동일 문자 3번 이상 연속 반복할 수 없습니다.\n비밀번호 재입력").is_displayed()

    passInput11.clear()

    print("--------------- 비밀번호 Suprema-111! 완료")

    passInput12 = self.driver.find_element(AppiumBy.XPATH, input)
    passInput12.click()
    passInput12.send_keys("sssSuprema-100!")

    pass12 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='sssSuprema-100!']")
    text12 = pass12.get_attribute('text')
    print(f"추출한 text 값 : {text12}")
    self.assertEqual(text12, "sssSuprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n동일 문자 3번 이상 연속 반복할 수 없습니다.\n비밀번호 재입력").is_displayed()

    passInput12.clear()

    print("--------------- 비밀번호 sssSuprema-100! 완료")

def resetRePasswordValidtion(self):

    element = self.driver.find_element(AppiumBy.XPATH,  "//android.view.View[contains(@content-desc, '휴대폰 번호') and contains(@content-desc, '비밀번호')and contains(@content-desc, '비밀번호 재입력')]")

    content = element.get_attribute('contentDescription')

    match = re.search(r'휴대폰 번호\n(\d+)\n비밀번호\n비밀번호 재입력', content)
    if  match:
        phone_number = match.group(1)
        print(f"추출한 휴대폰 번호: {phone_number}")

    input2 = f"//android.view.View[@content-desc='휴대폰 번호\n{phone_number}\n비밀번호\n비밀번호 재입력']/android.widget.EditText[2]"
    passInput1 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput1.click()
    passInput1.send_keys("Suprem!")

    lookBtn = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='•••••••']/following-sibling::*[1][self::android.widget.ImageView]")
    lookBtn.click()
    pass1 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprem!']")
    text1 = pass1.get_attribute('text')
    print(f"추출한 text 값 : {text1}")
    self.assertEqual(text1, "Suprem!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n비밀번호 재입력\n8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.").is_displayed()

    passInput1.clear()

    print("--------------- 비밀번호 Suprem! 완료")

    passInput2 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput2.click()
    passInput2.send_keys("Suprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!")

    pass2 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!']")
    text2 = pass2.get_attribute('text')
    print(f"추출한 text 값 : {text2}")
    self.assertEqual(text2, "Suprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n비밀번호 재입력\n8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.").is_displayed()

    passInput2.clear()

    print("--------------- 비밀번호 Suprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100!uprema-100! 완료")

    passInput3 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput3.click()
    passInput3.send_keys("suprema-100!")

    pass3 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='suprema-100!']")
    text3 = pass3.get_attribute('text')
    print(f"추출한 text 값 : {text3}")
    self.assertEqual(text3, "suprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n비밀번호 재입력\n8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.").is_displayed()

    passInput3.clear()

    print("---------------  비밀번호 suprema-100! 완료")

    passInput4 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput4.click()
    passInput4.send_keys("SUPREMA-100!")

    pass4 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='SUPREMA-100!']")
    text4 = pass4.get_attribute('text')
    print(f"추출한 text 값 : {text4}")
    self.assertEqual(text4, "SUPREMA-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n비밀번호 재입력\n8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.").is_displayed()

    passInput4.clear()

    print("--------------- 비밀번호 SUPREMA-100! 완료")

    passInput5 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput5.click()
    passInput5.send_keys("Suprema!")

    pass5 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprema!']")
    text5 = pass5.get_attribute('text')
    print(f"추출한 text 값 : {text5}")
    self.assertEqual(text5, "Suprema!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n비밀번호 재입력\n8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.").is_displayed()

    passInput5.clear()

    print("--------------- 비밀번호 Suprema! 완료")

    passInput6 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput6.click()
    passInput6.send_keys("Suprema100")

    pass6 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprema100']")
    text6 = pass6.get_attribute('text')
    print(f"추출한 text 값 : {text6}")
    self.assertEqual(text6, "Suprema100")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n비밀번호 재입력\n8-32자, 대,소문자 영문, 숫자, 특수문자를 조합해주세요.").is_displayed()

    passInput6.clear()
    print("--------------- 비밀번호 Suprema100 완료")

    passInput7 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput7.click()
    passInput7.send_keys("Suprema-123!")

    pass7 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprema-123!']")
    text7 = pass7.get_attribute('text')
    print(f"추출한 text 값 : {text7}")
    self.assertEqual(text7, "Suprema-123!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n비밀번호 재입력\n연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)").is_displayed()

    passInput7.clear()

    print("--------------- 비밀번호 Suprema-123! 완료")

    passInput8 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput8.click()
    passInput8.send_keys("ABCSuprema-100!")

    pass8 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='ABCSuprema-100!']")
    text8 = pass8.get_attribute('text')
    print(f"추출한 text 값 : {text8}")
    self.assertEqual(text8, "ABCSuprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n비밀번호 재입력\n연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)").is_displayed()

    passInput8.clear()

    print("--------------- 비밀번호 ABCSuprema-100! 완료")

    passInput9 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput9.click()
    passInput9.send_keys("abcSuprema-100!")

    pass9 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='abcSuprema-100!']")
    text9 = pass9.get_attribute('text')
    print(f"추출한 text 값 : {text9}")
    self.assertEqual(text9, "abcSuprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n비밀번호 재입력\n연속된 문자를 사용할 수 없습니다. (예: 123, abc 등)").is_displayed()

    passInput9.clear()

    print("--------------- 비밀번호 abcSuprema-100! 완료")

    passInput10 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput10.click()
    passInput10.send_keys("SSSuprema-100!")

    pass10 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='SSSuprema-100!']")
    text10 = pass10.get_attribute('text')
    print(f"추출한 text 값 : {text10}")
    self.assertEqual(text10, "SSSuprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n비밀번호 재입력\n동일 문자 3번 이상 연속 반복할 수 없습니다.").is_displayed()

    passInput10.clear()

    print("--------------- 비밀번호 SSSuprema-100! 완료")

    passInput11 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput11.click()
    passInput11.send_keys("Suprema-111!")

    pass11 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='Suprema-111!']")
    text11 = pass11.get_attribute('text')
    print(f"추출한 text 값 : {text11}")
    self.assertEqual(text11, "Suprema-111!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n비밀번호 재입력\n동일 문자 3번 이상 연속 반복할 수 없습니다.").is_displayed()

    passInput11.clear()

    print("--------------- 비밀번호 Suprema-111! 완료")

    passInput12 = self.driver.find_element(AppiumBy.XPATH, input2)
    passInput12.click()
    passInput12.send_keys("sssSuprema-100!")

    pass12 = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText[@text='sssSuprema-100!']")
    text12 = pass12.get_attribute('text')
    print(f"추출한 text 값 : {text12}")
    self.assertEqual(text12, "sssSuprema-100!")

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"휴대폰 번호\n{phone_number}\n비밀번호\n비밀번호 재입력\n동일 문자 3번 이상 연속 반복할 수 없습니다.").is_displayed()

    passInput12.clear()

    print("--------------- 비밀번호 sssSuprema-100! 완료")


def leaveAdmin(self):

    print("------------- 테스트 시나리오 종료, 회원탈퇴 시도")

    leadbutton = self.driver.find_element(AppiumBy.XPATH, lead)
    leadbutton.click()

    csctBtn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "고객센터")
    csctBtn.click()

    leavMB = self.driver.find_element(AppiumBy.XPATH, "//android.widget.ImageView[@content-desc='안녕하세요.\n슈프리마 CLUe 서비스 고객센터 입니다.\n무엇을 도와드릴까요?\n운영시간 09:00 ~ 17:00\n(주말, 공휴일 제외)']/android.view.View[2]/android.widget.ImageView[3]")
    leavMB.click()

    assert self.driver.find_element(AppiumBy.XPATH, "(//android.view.View[@content-desc='회원탈퇴'])[1]").is_displayed()
    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "회원탈퇴하시기 전에 꼭 읽어 보세요.\n모든 개인 정보는 지정된 보유 기간 후 자동 삭제됩니다.\n계정이 삭제된 후에는 계정을 살리거나 데이터를 복구 할 수 없습니다.\n공간의 유일한 메인 관리자인 경우 다른 사람에게 이관 후 회원탈퇴가 가능합니다.").is_displayed()

    start_x = 135
    start_y = 2010

    end_x = 982
    end_y = 2010

    actions = ActionChains(self.driver)
    actions.w3c_actions.pointer_action.move_to_location(start_x, start_y)
    actions.w3c_actions.pointer_action.pointer_down()
    actions.w3c_actions.pointer_action.pause(0.1)  # 100ms 대기
    actions.w3c_actions.pointer_action.move_to_location(end_x, end_y)
    actions.w3c_actions.pointer_action.release()
    actions.perform()

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "회원탈퇴").is_displayed()
    deleteAccountMsg = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='회원탈퇴 성공하였습니다.\n로그인 페이지로 이동합니다.']")
    contentDesc = deleteAccountMsg.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc}")
    self.assertEqual(contentDesc, "회원탈퇴 성공하였습니다.\n로그인 페이지로 이동합니다.")
    confirmBtn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, confirm)
    confirmBtn.click()

    print("------------------- 임의 폰번호로 회원가입된 계정 탈퇴 성공")

def wait_intro_button(self, acc_id, timeout=30):
    """앱 시작 화면(인트로)의 로그인 버튼이 보일 때까지 기다린다.

    앱 시작 직후 서버에서 문구를 늦게 받아오면 버튼 문구가 'UnknownText'로 표시돼 바로 찾지 못하는 경우가 있음
    (2026-11-24 간헐 실패). 시간 안에 못 찾으면 화면을 저장하고 NoSuchElementException 을 그대로 발생시킨다."""
    end = time.time() + timeout
    self.driver.implicitly_wait(2)
    try:
        while time.time() < end:
            found = self.driver.find_elements(AppiumBy.ACCESSIBILITY_ID, acc_id)
            if found:
                return found[0]
            time.sleep(1)
    finally:
        self.driver.implicitly_wait(10)
    capture_screenshot(self.driver, f"intro_no_{'email' if acc_id == emailLogin else 'mobile'}_login")
    return self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, acc_id)


def email_login(self, emailInput, passwordInput):
    self.driver.v2_account = None  # [v2] 로그인 완료 전까지는 계정 미확정

    login_button = wait_intro_button(self, emailLogin)
    login_button.click()

    email_input_box = self.driver.find_element(AppiumBy.XPATH, emailInputBox)
    email_input_box.click()
    email_input_box.send_keys(emailInput)

    password_input_box = self.driver.find_element(AppiumBy.XPATH, emailPasswordInputBox)
    password_input_box.click()
    password_input_box.send_keys(passwordInput)

    login_button = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, login)
    login_button.click()
    time.sleep(2)

    authCode(self, emailInput)

    self.driver.hide_keyboard()

    authBtn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, authComplete)
    authBtn.click()
    time.sleep(3)
    self.driver.v2_account = emailInput  # [v2] 세션 재사용용 현재 로그인 계정

def mobile_login(self, mobileInput, passwordInput):
    self.driver.v2_account = None  # [v2] 로그인 완료 전까지는 계정 미확정
    login_button = wait_intro_button(self, mobileLogin)
    login_button.click()

    phone_input_box = self.driver.find_element(AppiumBy.XPATH, phoneNumberInputBox)
    phone_input_box.click()
    phone_input_box.send_keys(mobileInput)

    password_input_box = self.driver.find_element(AppiumBy.XPATH, passwordInputBox)
    password_input_box.click()
    password_input_box.send_keys(passwordInput)

    login_button = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, login)
    login_button.click()
    time.sleep(2)
    self.driver.v2_account = mobileInput  # [v2] 세션 재사용용 현재 로그인 계정

def toggle_click(self, menuXpath):

    menu = self.driver.find_element(AppiumBy.XPATH, f"{menuXpath}")

    before_status = menu.get_attribute("checked")
    print("현재 토글 상태:", before_status)

    menu.click()
    print("클릭함")
    time.sleep(2)

    after_status = menu.get_attribute("checked")
    print("토글 클릭 후 상태:", after_status)

    #상태 검증 -> 활성화 이면 비활성화 / 비활성화 이면 활성화
    if before_status == "true" and after_status == "false":
        print("토글이 활성화 -> 비활성화로 변경 되었습니다.")
    elif before_status == "false" and after_status == "true":
        print("토글이 비활성화 -> 활성화로 변경 되었습니다.")
    else:
        print("토글 상태가 예상과 다릅니다. (변경 실패)")
        assert False, f"토글 상태 변경 실패: before={before_status}, after={after_status}"



def toggle_status(self, menuXpath1, menuXpath2, menuXpath3, menuXpath4, location):
    def get_status(xpath):
        try:
            el = self.driver.find_element(AppiumBy.XPATH, xpath)
            status = el.get_attribute("checked")
            print(f"[{xpath}] 상태 :", status)
            return  status
        except NoSuchElementException:
            print(f"[{xpath}] 화면에 없음 -> 다음 수행")
            return None

    status1 = get_status(menuXpath1) if menuXpath1 else None
    status2 = get_status(menuXpath2) if menuXpath2 else None
    status3 = get_status(menuXpath3) if menuXpath3 else None
    status4 = get_status(menuXpath4) if menuXpath4 else None

    backBtn = self.driver.find_element(AppiumBy.CLASS_NAME, "android.widget.ImageView")
    backBtn.click()

    alramMenu = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, location)
    alramMenu.click()


    reStatus1 = get_status(menuXpath1) if menuXpath1 else None
    reStatus2 = get_status(menuXpath2) if menuXpath2 else None
    reStatus3 = get_status(menuXpath3) if menuXpath3 else None
    reStatus4 = get_status(menuXpath4) if menuXpath4 else None

    if status1 is not None: assert status1 == reStatus1
    if status2 is not None: assert status2 == reStatus2
    if status3 is not None: assert status3 == reStatus3
    if status4 is not None: assert status4 == reStatus4

def signUp_mobile(self, phoneNum, name, password, rePassword):

    signUpBtn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "회원가입")
    signUpBtn.click()

    agreeAll = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "약관 전체 동의")
    agreeAll.click()

    nextBtn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "다음")
    is_enabled = nextBtn.get_attribute("enabled")
    self.assertEqual(is_enabled, "true", "인증완료 버튼 활성화")
    nextBtn.click()

    #모바일 회원 가입
    mobileBtn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "모바일")
    mobileBtn.click()

    mobileInput = self.driver.find_element(AppiumBy.CLASS_NAME, "android.widget.EditText")
    mobileInput.click()
    mobileInput.send_keys(phoneNum)

    AuthReqestBtn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "인증요청")
    is_enabled = AuthReqestBtn.get_attribute("enabled")
    self.assertEqual(is_enabled, "true", "인증요청 버튼 활성화")
    AuthReqestBtn.click()
    time.sleep(1)

    authCode_mobile(self, phoneNum)
    time.sleep(0.5)

    atBtn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "인증완료")
    is_enabled = atBtn.get_attribute("enabled")
    self.assertEqual(is_enabled, "true", "인증완료 버튼 활성화")
    atBtn.click()

    nameInput = self.driver.find_element(AppiumBy.XPATH, "//android.widget.ScrollView/android.widget.EditText[1]")
    nameInput.click()
    nameInput.send_keys(name)

    passwordInput = self.driver.find_element(AppiumBy.XPATH, "//android.widget.ScrollView/android.widget.EditText[2]")
    passwordInput.click()
    passwordInput.send_keys(password)

    rePasswordInput = self.driver.find_element(AppiumBy.XPATH, "//android.widget.ScrollView/android.widget.EditText[3]")
    rePasswordInput.click()
    rePasswordInput.send_keys(rePassword)

    self.driver.back()
    start_x1 = 519
    start_y1 = 1351
    end_x1 = 519
    end_y1 = 1305
    self.driver.swipe(start_x1, start_y1, end_x1, end_y1)

    signUpCompleteBtn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "시작하기")
    is_enabled = signUpCompleteBtn.get_attribute("enabled")
    self.assertEqual(is_enabled, "true", "시작하기 버튼 활성화")
    signUpCompleteBtn.click()
    time.sleep(2)


def get_current_hour(self):
    return datetime.datetime.now().strftime('%H')

def get_current_min(self):
    return datetime.datetime.now().strftime('%M')

def backBtn(self):
    #뒤로가기 후 사용자 상세 재 진입
    self.driver.tap([(68, 174)])
    time.sleep(1)

def user_invite_phone(self, name, phone_num):

    inviteBtn = self.driver.find_element(AppiumBy.XPATH, "//android.widget.ImageView[@content-desc='초대하기']")
    inviteBtn.click()

    # 인증 수단 - 휴대폰 번호(QR)로 사용자 초대
    user_qr = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "휴대폰 번호")
    user_qr.click()

    add_user = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "추가")
    add_user.click()

    name_input = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='초대 받는 사람']/android.view.View[2]/android.widget.EditText[1]")
    name_input.click()
    name_input.send_keys(name)

    phone_input = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='초대 받는 사람']/android.view.View[2]/android.widget.EditText[2]")
    phone_input.click()
    phone_input.send_keys(phone_num)

    next_Btn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "다음")
    next_Btn.click()

    invite_Btn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "초대")
    invite_Btn.click()
    time.sleep(1)

    # 초대 결과(출입 권한) 화면의 '확인' → 사용자 목록으로 돌아올 때까지 재시도 (서버 응답 지연 대비)
    self.driver.implicitly_wait(2)
    try:
        for _ in range(5):
            if self.driver.find_elements(AppiumBy.ACCESSIBILITY_ID, "사용자 목록"):
                break
            for btn in self.driver.find_elements(AppiumBy.ACCESSIBILITY_ID, "확인"):
                if btn.is_displayed():
                    btn.click()
                    break
            time.sleep(1)
        else:
            raise NoSuchElementException("초대 후 사용자 목록 화면으로 돌아오지 못했습니다.")
    finally:
        self.driver.implicitly_wait(10)
    time.sleep(1)

def _to_user_list(self, max_back=4):
    """사용자 목록 화면('수정' 버튼 보임)으로 이동한다.

    호출하는 쪽이 고정 횟수로 뒤로가기를 하면 화면에 따라 메인 화면까지 나가는 경우가 있음(2026-11-24 T12619)
    → '수정'이 보일 때까지 뒤로가기, 메인 화면이면 사용자 버튼으로 다시 목록을 연다."""
    self.driver.implicitly_wait(2)
    try:
        for _ in range(max_back + 1):
            if self.driver.find_elements(AppiumBy.ACCESSIBILITY_ID, "수정"):
                return
            if self.driver.find_elements(AppiumBy.ACCESSIBILITY_ID, "Door"):  # 공간 메인 화면
                self.driver.tap([(967, 2084)])  # 사용자 버튼
                time.sleep(1.5)
                continue
            self.driver.back()
            time.sleep(1)
    finally:
        self.driver.implicitly_wait(10)


def user_delete(self):

    _to_user_list(self)
    user_modity = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "수정")
    user_modity.click()

    # 등록순 목록의 마지막 = 방금 초대한 테스트 사용자 (기존 [2]는 '정국진'이 첫 번째에 있다는 전제)
    user_delete = self.driver.find_element(AppiumBy.XPATH, "(//android.view.View[@content-desc='삭제'])[last()]")
    user_delete.click()

    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "사용자 제외")
    delete_pop = self.driver.find_element(AppiumBy.XPATH, "//android.view.View[@content-desc='해당 사용자를 이 공간에서 제외하시겠습니까?']")
    contentDesc = delete_pop.get_attribute('content-desc')
    print(f"추출한 content-desc 값 : {contentDesc}")
    self.assertEqual(contentDesc, "해당 사용자를 이 공간에서 제외하시겠습니까?")

    confirm_Btn = self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, confirm)
    confirm_Btn.click()
    time.sleep(1)


# ---------------------------------------------------------------------------
# 사용자 상세 - 출입문 목록
# content-desc 예: "출입문\nBS3_538200888\n...\n모든 출입문은 해당 공간에 ... 반영 합니다."
# 하위 ImageView 는 행마다 [출입문 아이콘, X 버튼] 순서 → ImageView[2] = 첫 번째 행의 X 버튼
# 출입문 이름/순서는 서버 설정에 따라 바뀌므로 하드코딩하지 않는다.
# ---------------------------------------------------------------------------

USER_DOOR_SECTION = "//android.view.View[starts-with(@content-desc, '출입문\n')]"
ALL_DOOR_NOTICE = "모든 출입문은"


def user_door_list(self):
    """사용자 상세 화면의 출입문 이름 목록을 반환한다. (출입문이 없으면 빈 리스트)"""
    sections = self.driver.find_elements(AppiumBy.XPATH, USER_DOOR_SECTION)
    if not sections:
        return []
    lines = sections[0].get_attribute("content-desc").split("\n")[1:]
    # 출입문이 모두 삭제되면 우측 '모든 출입문' 버튼 문구가 content-desc 에 남으므로 제외
    return [line for line in lines
            if line and line != "모든 출입문" and not line.startswith(ALL_DOOR_NOTICE)]


def user_door_delete_first(self):
    """첫 번째 출입문의 X 버튼을 눌러 삭제하고, 삭제한 출입문 이름을 반환한다."""
    doors = user_door_list(self)
    if not doors:
        raise NoSuchElementException("삭제할 출입문이 없습니다.")
    self.driver.find_element(AppiumBy.XPATH, f"{USER_DOOR_SECTION}/android.widget.ImageView[2]").click()
    time.sleep(0.5)
    return doors[0]


# ---------------------------------------------------------------------------
# 공간 이동
# 로그인 직후 공간은 고정이 아님 (ID가 높은 공간 또는 마지막 사용 공간) → 필요한 공간으로 직접 이동
# ---------------------------------------------------------------------------

PLACE_HEADER_MAX_Y = 500  # 메인 화면 상단 공간 이름 영역 (Visitor Place1 [56,266], 비디오 공간 [56,201])


def _current_place_header(self):
    """메인 화면 상단의 공간 이름 요소를 반환 (x=56 에서 시작하고 y < 500 인 첫 요소)."""
    for el in self.driver.find_elements(AppiumBy.XPATH, "//*[@content-desc!='' and starts-with(@bounds, '[56,')]"):
        if el.rect["y"] < PLACE_HEADER_MAX_Y and el.is_displayed():
            return el
    raise NoSuchElementException("메인 화면에서 공간 이름 영역을 찾을 수 없습니다.")



# 메인 화면 헤더의 설정 버튼 (2.2.0)
# - 비디오가 없는 공간: content-desc "공간 설정"
# - 비디오가 있는 공간: 이름 없음 → 공간명 View 의 ImageView[3] (ImageView[2]는 통계 아이콘)
PLACE_SETTING_ACC_ID = "공간 설정"


def _place_setting_xpath(place_name):
    return f"//android.view.View[@content-desc='{place_name}']/android.widget.ImageView[3]"


def find_place_setting_button(self, place_name=None, timeout=10, restore_wait=10):
    """메인 화면의 설정 버튼을 찾아 반환한다. place_name 이 없으면 헤더의 현재 공간명을 사용한다."""
    self.driver.implicitly_wait(0)
    try:
        end = time.time() + timeout
        while True:
            for el in self.driver.find_elements(AppiumBy.ACCESSIBILITY_ID, PLACE_SETTING_ACC_ID):
                if el.is_displayed():
                    return el
            name = place_name
            if not name:
                try:
                    name = _current_place_header(self).get_attribute("content-desc")
                except NoSuchElementException:
                    name = None
            if name:
                for el in self.driver.find_elements(AppiumBy.XPATH, _place_setting_xpath(name)):
                    if el.is_displayed():
                        return el
            if time.time() >= end:
                break
            time.sleep(0.5)
    finally:
        self.driver.implicitly_wait(restore_wait)
    capture_screenshot(self.driver, "no_place_setting_button")
    raise NoSuchElementException(f"메인 화면에서 설정 버튼을 찾을 수 없습니다. (공간: {place_name or '현재 공간'})")


def open_place_setting(self, place_name=None, timeout=10):
    """메인 화면의 설정 버튼을 눌러 공간 설정 화면으로 들어간다."""
    find_place_setting_button(self, place_name, timeout).click()
    time.sleep(1)


def move_place(self, place_name, restore_wait=10):
    """place_name 공간으로 이동한다. 이미 해당 공간이면 아무것도 하지 않는다.

    공간 이름 선택 → 공간 선택 화면 → 목록에 있으면 바로 선택 / 없으면 검색 후 선택
    """
    self.driver.implicitly_wait(2)
    try:
        # 로그인 직후 메인 화면 로딩이 늦을 수 있어 공간 이름 영역을 최대 약 10초 대기
        header = None
        for _ in range(5):
            try:
                header = _current_place_header(self)
                break
            except NoSuchElementException:
                time.sleep(1)
        if header is None:
            capture_screenshot(self.driver, "move_place_no_header")
            header = _current_place_header(self)
        current = header.get_attribute("content-desc")
        if current == place_name:
            print(f"현재 공간: {current} (이동 불필요)")
            return
        print(f"현재 공간: {current} → {place_name} 이동")

        header.click()
        self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "공간 선택")

        item_xpath = f"//*[starts-with(@content-desc, '{place_name}\nID')]"
        items = [el for el in self.driver.find_elements(AppiumBy.XPATH, item_xpath) if el.is_displayed()]
        if not items:
            search = self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText")
            search.click()
            search.send_keys(place_name)
            time.sleep(1)
            items = [el for el in self.driver.find_elements(AppiumBy.XPATH, item_xpath) if el.is_displayed()]
        if not items:
            raise NoSuchElementException(f"공간 목록/검색 결과에 '{place_name}' 공간이 없습니다. (계정 소속 공간 확인 필요)")

        # 이름 라벨은 눌러도 이동하지 않음 → 라벨 바로 위의 공간 이미지 선택
        r = items[0].rect
        self.driver.tap([(r["x"] + r["width"] // 2, r["y"] - 100)])

        moved = None
        for _ in range(10):  # 공간 메인 화면 로딩 대기 (최대 약 10초)
            time.sleep(1)
            try:
                moved = _current_place_header(self).get_attribute("content-desc")
            except NoSuchElementException:
                continue
            if moved == place_name:
                return
        raise AssertionError(f"공간 이동 실패: 기대={place_name}, 현재={moved}")
    finally:
        self.driver.implicitly_wait(restore_wait)



# ---------------------------------------------------------------------------
# 스와이프하며 요소 찾기 / 방해 금지 시간 휠 피커
# ---------------------------------------------------------------------------

def swipe_until_found(self, by, value, swipe, duration=200, max_swipes=10, click=False, required=True, restore_wait=10):
    """요소가 보일 때까지 swipe=(x1, y1, x2, y2) 로 스와이프한다.

    탐색 중에는 implicit wait 를 0 으로 둔다. (기존 루프는 못 찾을 때마다 implicit wait 10초를
    기다려 스와이프 1회당 10초 이상 걸렸음) 종료 시 restore_wait(setUp 값과 동일하게 10초)로 복구한다.
    ※ Appium 1.22 에서는 driver.timeouts 로 현재 값을 읽을 수 없어 복구 값을 인자로 받음
    """
    self.driver.implicitly_wait(0)
    try:
        for _ in range(max_swipes + 1):
            for el in self.driver.find_elements(by, value):
                if el.is_displayed():
                    if click:
                        el.click()
                    return el
            self.driver.swipe(*swipe, duration)
            time.sleep(0.3)
    finally:
        self.driver.implicitly_wait(restore_wait)
    if required:
        raise NoSuchElementException(f"스와이프 {max_swipes}회 후에도 찾을 수 없습니다: {value}")
    return None


# 방해 금지 시간 피커(2.2.0): SeekBar 4개 = [시작 시, 시작 분, 종료 시, 종료 분]
# content-desc 에 현재 선택값이 들어 있음 ("11 o'clock", "1 minute", "50 minutes")
# 휠 1칸 = 91px, 위로 드래그하면 값 증가
DND_WHEEL_ROW_PX = 91
DND_WHEEL_MAX_ROWS = 7  # 드래그 1회에 굴릴 최대 칸 수 (휠 영역 높이 안에서 움직이도록)


def _wheel_value(self, index):
    desc = self.driver.find_element(AppiumBy.XPATH, f"(//android.widget.SeekBar)[{index}]").get_attribute("content-desc")
    found = re.search(r"\d+", desc or "")
    if not found:
        raise Exception(f"휠 값을 읽을 수 없습니다: {desc!r}")
    return int(found.group())


def _wheel_drag(self, x, y_from, y_to):
    """관성(fling) 없이 정확한 거리만큼 굴리기: 천천히 이동 후 잠시 멈췄다가 손을 뗀다."""
    actions = ActionChains(self.driver)
    actions.w3c_actions = ActionBuilder(self.driver, mouse=PointerInput("touch", "touch"))
    pointer = actions.w3c_actions.pointer_action
    pointer.move_to_location(x, y_from)
    pointer.pointer_down()
    actions.w3c_actions.pointer_action._duration = 300
    pointer.move_to_location(x, y_to)
    pointer.pause(0.3)
    pointer.release()
    actions.perform()
    time.sleep(0.3)


def set_wheel(self, index, target, modulo, max_drags=10):
    """index 번째(1부터) SeekBar 휠을 target 값으로 맞춘다. 순환 휠이므로 가까운 방향으로 굴린다."""
    bar = self.driver.find_element(AppiumBy.XPATH, f"(//android.widget.SeekBar)[{index}]")
    rect = bar.rect
    x = rect["x"] + rect["width"] // 2
    top = rect["y"] + 60
    bottom = rect["y"] + rect["height"] - 60

    for _ in range(max_drags):
        current = _wheel_value(self, index)
        diff = (target - current) % modulo
        if diff > modulo // 2:
            diff -= modulo
        if diff == 0:
            return
        rows = max(-DND_WHEEL_MAX_ROWS, min(DND_WHEEL_MAX_ROWS, diff))
        if rows > 0:   # 값 증가 → 위로 드래그
            _wheel_drag(self, x, bottom, bottom - rows * DND_WHEEL_ROW_PX)
        else:          # 값 감소 → 아래로 드래그
            _wheel_drag(self, x, top, top - rows * DND_WHEEL_ROW_PX)

    raise Exception(f"휠 {index} 값을 {target} 로 맞추지 못했습니다. (현재 {_wheel_value(self, index)})")


def open_dnd_picker(self):
    """방해 금지 시간 화면에서 시간 피커를 연다. (행 요소 click() 으로는 열리지 않아 행 오른쪽을 탭)"""
    row = self.driver.find_element(AppiumBy.XPATH, "//*[starts-with(@content-desc,'시작 시간')]")
    r = row.rect
    self.driver.tap([(r["x"] + int(r["width"] * 0.8), r["y"] + r["height"] // 2)])
    self.driver.find_element(AppiumBy.XPATH, "(//android.widget.SeekBar)[4]")


def set_dnd_time(self, start_hour, start_min, end_hour, end_min, confirm=True):
    """방해 금지 시간 피커를 열어 시작/종료 시간(24시간제)을 맞춘다. confirm=True 면 '확인'까지 누른다."""
    open_dnd_picker(self)
    set_wheel(self, 1, start_hour, 24)
    set_wheel(self, 2, start_min, 60)
    set_wheel(self, 3, end_hour, 24)
    set_wheel(self, 4, end_min, 60)
    print(f"방해 금지 시간 설정: {start_hour:02d}:{start_min:02d} ~ {end_hour:02d}:{end_min:02d}")
    if confirm:
        self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "확인").click()
        time.sleep(0.5)



# ---------------------------------------------------------------------------
# 비밀번호 재설정(T16923~T16931)용: 신규 모바일 계정 생성 / 메인 복귀 / 하위 케이스 실행
# ---------------------------------------------------------------------------

def random_mobile_number():
    """010 + 랜덤 8자리"""
    return "010" + str(random.randint(0, 99999999)).zfill(8)


# 메인 화면에만 있는 요소: 공간이 있는 계정 / 공간이 없는 신규 계정
# (lead XPath 는 위치 기반이라 다른 화면의 뒤로가기 아이콘과도 일치하므로 단독으로 판단하면 안 됨)
MAIN_SCREEN_MARKERS = ["공간 설정", "할당된 공간이 없습니다."]


def _visible(self, by, value):
    return [e for e in self.driver.find_elements(by, value) if e.is_displayed()]


def _header_setting_visible(self):
    """비디오가 있는 공간의 헤더 설정 버튼(공간명 View/ImageView[3])이 보이는지 (implicit wait 0 상태에서 호출)"""
    try:
        name = _current_place_header(self).get_attribute("content-desc")
    except NoSuchElementException:
        return False
    return bool(name) and bool(_visible(self, AppiumBy.XPATH, _place_setting_xpath(name)))


def is_main_screen(self):
    """메인(공간) 화면이고 사이드 메뉴/팝업이 닫혀 있는 상태인지"""
    self.driver.implicitly_wait(0)
    try:
        if not _visible(self, AppiumBy.XPATH, lead):
            return False
        if not any(_visible(self, AppiumBy.ACCESSIBILITY_ID, m) for m in MAIN_SCREEN_MARKERS)                 and not _header_setting_visible(self):
            return False
        if self.driver.find_elements(AppiumBy.ACCESSIBILITY_ID, "로그아웃"):  # 사이드 메뉴 열림
            return False
        return True
    finally:
        self.driver.implicitly_wait(10)


def _close_error_popup(self):
    """'확인' 버튼 하나만 있는 오류 팝업(뒤로가기로 닫히지 않음)이 떠 있으면 '확인'으로 닫는다."""
    self.driver.implicitly_wait(0)
    try:
        ok = _visible(self, AppiumBy.ACCESSIBILITY_ID, confirm)
        if ok and not self.driver.find_elements(AppiumBy.ACCESSIBILITY_ID, "취소"):
            ok[0].click()
            time.sleep(1)
            return True
        return False
    finally:
        self.driver.implicitly_wait(10)


def go_main(self, max_steps=6):
    """오류 팝업은 '확인'으로 닫고, 나머지는 뒤로가기로 메인(공간) 화면까지 돌아간다."""
    for _ in range(max_steps):
        if is_main_screen(self):
            return
        if not _close_error_popup(self):
            self.driver.back()
            time.sleep(1)
    if not is_main_screen(self):
        raise Exception("메인 화면으로 돌아가지 못했습니다.")


def logout(self):
    self.driver.v2_account = None  # [v2]
    go_main(self)
    self.driver.find_element(AppiumBy.XPATH, lead).click()
    self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "로그아웃").click()
    self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, confirm).click()
    time.sleep(1)


def signup_new_mobile_account(self, name, password):
    """(로그인 화면에서) 010+랜덤 8자리 번호로 모바일 회원가입 후 그 계정으로 로그인한다. 반환: 휴대폰 번호"""
    phone = random_mobile_number()
    print(f"------------------- 신규 모바일 회원가입: {phone} / {name}")
    signUp_mobile(self, phone, name, password, password)
    mobile_login(self, phone, password)
    time.sleep(2)
    return phone


def open_password_reset(self, name, phone):
    """메인 → 사이드 메뉴 → 내 계정 → 수정 → 비밀번호 재설정 (인증번호 입력 페이지)
    '인증코드 요청 오류(너무 잦은 시도)' 팝업이 뜨면 예외를 발생시킨다."""
    go_main(self)
    self.driver.find_element(AppiumBy.XPATH, lead).click()
    self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, f"{name}\n#{phone}").click()
    self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "수정").click()
    self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "비밀번호 재설정").click()
    time.sleep(2)

    self.driver.implicitly_wait(0)
    try:
        error_popup = [e for e in self.driver.find_elements(AppiumBy.ACCESSIBILITY_ID, "인증코드 요청 오류") if e.is_displayed()]
    finally:
        self.driver.implicitly_wait(10)
    if error_popup:
        raise AssertionError(f"인증코드 요청 오류(너무 잦은 시도) 팝업 발생 - 신규 계정 {phone}")


def leave_account_quietly(self):
    """테스트용 계정 회원탈퇴. 실패해도 테스트 결과에는 영향을 주지 않는다."""
    self.driver.v2_account = None  # [v2]
    try:
        go_main(self)
        leaveAdmin(self)
    except Exception as e:
        print(f"[정리] 테스트 계정 회원탈퇴 실패 (테스트 결과와 무관): {e}")


def run_sub_cases(self, cases):
    """하나의 test 메서드 안에서 여러 TC 를 차례로 실행한다.
    cases = [(TC번호, 제목, 함수), ...]
    TC 하나가 실패해도 스크린샷/로그를 남기고 다음 TC 를 계속 실행한다.
    (각 TC 함수는 open_password_reset 등으로 시작 상태를 스스로 만든다)
    반환: 실패한 TC 번호 목록"""
    failed = []
    for tc_id, title, func in cases:
        print(f"------------------- {tc_id} {title}")
        try:
            func()
            print(f"{tc_id} {title} | Pass")
        except Exception as e:
            capture_screenshot(self.driver, f"{self._testMethodName}_{tc_id}")
            print(f"{tc_id} {title} | Failed")
            # 실패한 테스트 코드 라인 출력 (NoSuchElement 메시지만으로는 어떤 요소에서 걸렸는지 알 수 없음)
            import traceback
            for fs in traceback.extract_tb(e.__traceback__):
                if "Android" in fs.filename and not fs.filename.endswith("utils.py") or fs.name not in ("run_sub_cases",) and fs.filename.endswith("utils.py"):
                    print(f"  at {fs.filename.split(chr(92))[-1]}:{fs.lineno} {fs.name} | {fs.line}")
            print(str(e).split("Stacktrace:")[0].strip())
            failed.append(tc_id)
    return failed


def get_device_build_id(self):
    """앱 '내 계정 > device uid' 에 표시되는 값 = 기기의 ro.build.id (시료폰/OS 업데이트마다 다름)"""
    import subprocess
    caps = self.driver.capabilities or {}
    serial = caps.get("deviceUDID") or caps.get("udid") or caps.get("deviceName")
    cmd = ["adb"] + (["-s", serial] if serial else []) + ["shell", "getprop", "ro.build.id"]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip()


# ---------------------------------------------------------------------------
# 관리자 초대 테스트 데이터 정리
# ---------------------------------------------------------------------------

# Visitor Place1 의 기본 관리자 (이 이름의 행은 절대 삭제하지 않음)
#   kjjung            : 01020905304 (adminMenu_Mobile 로그인 계정)
#   공간 관리자 1번입니다 : kjjung+p1@suprema.co.kr (adminMenu_Email 로그인 계정)
ADMIN_KEEP_NAMES = ("kjjung", "공간 관리자 1번입니다")
ADMIN_ROW_TOLERANCE = 90  # 이름 라벨과 같은 행의 '삭제' 버튼으로 볼 세로 거리(px)


def _center_y(el):
    r = el.rect
    return r["y"] + r["height"] // 2


def _row_labels(self, btn_y, tol=ADMIN_ROW_TOLERANCE):
    """'삭제' 버튼과 같은 행에 있는 라벨(이름/계정) 목록 – 로그용"""
    labels = []
    for el in self.driver.find_elements(AppiumBy.XPATH, "//android.view.View[@content-desc!='']"):
        desc = el.get_attribute("content-desc")
        if desc in ("삭제", "권한 이관", "나가기") or "\n" in desc:
            continue
        if abs(_center_y(el) - btn_y) <= tol:
            labels.append(desc)
    return labels


def cleanup_invited_admins(self, keep_names=ADMIN_KEEP_NAMES, max_delete=20):
    """현재 공간의 관리자 리스트에서 기본 관리자(keep_names) 외의 관리자를 모두 삭제한다.

    다른 환경(iOS) 수행이나 실패한 TC 가 삭제하지 못하고 남긴 관리자 때문에
    '(삭제)[n]' 인덱스 기반 Step 이 엉뚱한 행을 지우는 문제를 막기 위해 사용한다.
    - 메인 화면(공간 설정 버튼이 보이는 상태)에서 호출, 끝나면 메인 화면으로 돌아간다.
    - 삭제 대상은 인덱스가 아니라 '이름 라벨과 같은 행에 있는지'로 판단한다.
      (keep_names 행과 가장 가까운 '삭제' 버튼은 보호)
    - keep_names 가 화면에서 하나라도 안 보이면 오삭제를 막기 위해 아무것도 지우지 않는다.
    - 정리 실패는 테스트 결과에 영향을 주지 않도록 예외를 삼키고 로그만 남긴다.
    반환: 삭제한 관리자 수
    """
    deleted = 0
    self.driver.implicitly_wait(3)
    try:
        go_main(self)
        open_place_setting(self)
        self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "관리자 초대").click()
        time.sleep(2)
        self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "수정").click()
        time.sleep(1)

        for _ in range(max_delete):
            keep_ys = []
            for name in keep_names:
                found = _visible(self, AppiumBy.ACCESSIBILITY_ID, name)
                if not found:
                    print(f"[관리자 정리] 기본 관리자 '{name}' 이(가) 보이지 않아 정리를 중단합니다. (오삭제 방지)")
                    return deleted
                keep_ys.append(_center_y(found[0]))

            buttons = _visible(self, AppiumBy.XPATH, "//android.view.View[@content-desc='삭제']")
            protected = set()
            for ky in keep_ys:
                if not buttons:
                    break
                nearest = min(range(len(buttons)), key=lambda i: abs(_center_y(buttons[i]) - ky))
                if abs(_center_y(buttons[nearest]) - ky) <= ADMIN_ROW_TOLERANCE:
                    protected.add(nearest)

            targets = [b for i, b in enumerate(buttons) if i not in protected]
            if not targets:
                break

            target = targets[-1]  # 아래쪽 행부터 삭제
            print(f"[관리자 정리] 잔여 관리자 삭제: {_row_labels(self, _center_y(target))}")
            target.click()
            time.sleep(1)
            self.driver.find_element(AppiumBy.XPATH, "//android.widget.Button[@content-desc='확인']").click()
            time.sleep(2)
            deleted += 1

        # 수정 모드 종료
        done = _visible(self, AppiumBy.ACCESSIBILITY_ID, confirm)
        if done:
            done[0].click()
            time.sleep(1)
        print(f"[관리자 정리] 완료 – 삭제 {deleted}건")
    except Exception as e:
        capture_screenshot(self.driver, f"{self._testMethodName}_admin_cleanup")
        print(f"[관리자 정리] 실패 (테스트 결과와 무관): {e}")
    finally:
        self.driver.implicitly_wait(10)
        try:
            go_main(self)
        except Exception as e:
            print(f"[관리자 정리] 메인 화면 복귀 실패: {e}")
    return deleted


def is_current_test_failed(self):
    """tearDown 에서 현재 TC 의 실패/에러 여부 확인 (pytest / unittest 공통)
    ※ _outcome.success 는 tearDown 단계에서 True 로 초기화되므로 결과 객체를 직접 확인한다."""
    outcome = getattr(self, "_outcome", None)
    if outcome is None:
        return False
    if getattr(outcome, "errors", None):  # Python 3.10 이하
        return any(exc for _, exc in outcome.errors)
    result = getattr(outcome, "result", None)
    if getattr(result, "_excinfo", None):  # pytest (TestCaseFunction)
        return True
    failures = list(getattr(result, "failures", [])) + list(getattr(result, "errors", []))
    return any(t is self for t, _ in failures)  # unittest (Python 3.11+)


# ---------------------------------------------------------------------
# I/O Relay 사전 상태 복구 (PlaceMainView.py IO 클래스)
# 테스트가 중간에 실패하면 Relay 가 Manual Off / Manual On / 스케줄 설정 상태로 남아
# 이후 TC 가 모두 'Normal Off' 를 찾지 못해 연쇄 실패함 → setUp 에서 Normal Off 로 되돌린다.
# 바텀 시트 제어 버튼: Dismiss/View/ImageView[2]=수동 잠금, [3]=일시 열림, [4]=수동 열림 (같은 버튼을 다시 누르면 해제)
# ---------------------------------------------------------------------
RELAY_STATUSES = ["Normal Off", "Manual Off", "Manual On", "Once On", "Schedule On", "Schedule Off"]
IO_EXPAND_POS = (984, 1253)    # I/O 레이아웃 펼치기
IO_COLLAPSE_POS = (1002, 412)  # I/O 레이아웃 접기(우측 상단 화살표)


def relay_xpath(relay_name):
    """Relay 목록 행 (상태 OFF/ON 과 무관하게 이름으로 찾음)"""
    return f"//*[starts-with(@content-desc, '{relay_name}\n')]"


def relay_status(self):
    """Relay 바텀 시트의 Current status 값 (implicit wait 0 으로 확인)"""
    self.driver.implicitly_wait(0)
    try:
        for s in RELAY_STATUSES:
            if _visible(self, AppiumBy.ACCESSIBILITY_ID, s):
                return s
        return None
    finally:
        self.driver.implicitly_wait(10)


def _relay_clear_schedules(self, relay_name):
    """Relay 설정 화면에서 스케줄 열림/잠금을 '없음'으로 바꾼 뒤 바텀 시트로 복귀"""
    self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, relay_name).click()
    time.sleep(1)
    for kind in ("스케줄 열림", "스케줄 잠금"):
        self.driver.implicitly_wait(0)
        try:
            items = [e for e in self.driver.find_elements(AppiumBy.XPATH, f"//*[starts-with(@content-desc, '{kind}\n')]")
                     if e.get_attribute("content-desc") != f"{kind}\nNo select"]
        finally:
            self.driver.implicitly_wait(10)
        if items:
            items[0].click()
            self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "없음").click()
            time.sleep(1)
    self.driver.tap([(67, 175)])  # 뒤로가기 버튼 좌표 (설정 → 바텀 시트)
    time.sleep(1)


def restore_relay_normal(self, relay_name="DI_24_relay 0", max_steps=4):
    """메인 화면에서 I/O 탭 → 펼치기 → Relay 바텀 시트를 열어 Normal Off 가 될 때까지 복구 후
    바텀 시트를 닫고 I/O 레이아웃을 접어 원래 화면으로 돌려 놓는다. 복구하지 못하면 예외."""
    self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "I/O").click()
    time.sleep(0.5)
    self.driver.tap([IO_EXPAND_POS])
    time.sleep(1)
    self.driver.find_element(AppiumBy.XPATH, relay_xpath(relay_name)).click()
    time.sleep(1)

    btn = "//android.view.View[@content-desc='Dismiss']/android.view.View/android.widget.ImageView[{}]"
    status = relay_status(self)
    for _ in range(max_steps):
        if status == "Normal Off":
            break
        print(f"[Relay 복구] {relay_name} 현재 상태: {status} → Normal Off 로 복구")
        if status == "Manual Off":
            self.driver.find_element(AppiumBy.XPATH, btn.format(2)).click()   # 수동 잠금 해제
            confirm_io_mode_release(self)
        elif status == "Manual On":
            self.driver.find_element(AppiumBy.XPATH, btn.format(4)).click()   # 수동 열림 해제
            confirm_io_mode_release(self)
        elif status in ("Schedule On", "Schedule Off"):
            _relay_clear_schedules(self, relay_name)
        else:  # Once On(일시 열림 3초) / 확인 불가 → 잠시 대기
            time.sleep(2)
        time.sleep(2)
        status = relay_status(self)
    if status != "Normal Off":
        raise Exception(f"[Relay 복구] {relay_name} 를 Normal Off 로 복구하지 못했습니다. (현재 상태: {status})")

    self.driver.back()  # 바텀 시트 닫기
    time.sleep(1)
    self.driver.tap([IO_COLLAPSE_POS])  # I/O 레이아웃 접기 (테스트는 접힌 상태에서 시작)
    time.sleep(1)


def confirm_io_mode_release(self, wait=1.5):
    """수동/스케줄 모드 상태에서 다른 제어 버튼을 누르면 뜨는 확인 팝업
    'I/O 제어 - 현재 모드를 해제 하시겠습니까?' 이 있으면 '확인'을 누른다. (없으면 아무 것도 하지 않음)
    반환: 팝업을 닫았으면 True"""
    time.sleep(wait)
    self.driver.implicitly_wait(0)
    try:
        if not (_visible(self, AppiumBy.ACCESSIBILITY_ID, "현재 모드를 해제 하시겠습니까?")
                or _visible(self, AppiumBy.ACCESSIBILITY_ID, "I/O 제어")):
            return False
        ok = _visible(self, AppiumBy.ACCESSIBILITY_ID, confirm)
        if not ok:
            return False
        ok[0].click()
        print("[I/O 제어] '현재 모드를 해제 하시겠습니까?' 팝업 → 확인")
        return True
    finally:
        self.driver.implicitly_wait(10)

def cancel_io_mode_release(self, wait=1.5):
    """수동/스케줄 모드 상태에서 다른 제어 버튼을 누르면 뜨는 확인 팝업
    'I/O 제어 - 현재 모드를 해제 하시겠습니까?' 이 있으면 '확인'을 누른다. (없으면 아무 것도 하지 않음)
    반환: 팝업을 닫았으면 True"""
    time.sleep(wait)
    self.driver.implicitly_wait(0)
    try:
        if not (_visible(self, AppiumBy.ACCESSIBILITY_ID, "현재 모드를 해제 하시겠습니까?")
                or _visible(self, AppiumBy.ACCESSIBILITY_ID, "I/O 제어")):
            return False
        ok = _visible(self, AppiumBy.ACCESSIBILITY_ID, cancel)
        if not ok:
            return False
        ok[0].click()
        print("[I/O 제어] '현재 모드를 해제 하시겠습니까?' 팝업 → 취소")
        return True
    finally:
        self.driver.implicitly_wait(10)


# ------------------------------------------------------------------
# 시간 구역(스케줄) 추가/수정 화면 조작 (PlaceMainView.py IO 클래스 CLUE-TC-513 ~ 518)
# 출입문(AC) / Relay(IO) 의 스케줄 열림·잠금이 같은 시간 구역 목록·추가 화면을 사용
#
# 시간 구역 추가 화면은 스케줄 행을 추가/삭제할 때마다 요일·버튼의 XPath index 가 바뀌므로
# 고정 index 대신 page_source 를 파싱해 요일 블록을 찾고 좌표로 탭한다.
#   요일 블록 = 요일명(x<100) → [복사] → 행마다 [시작 시, 시작 분, -버튼, 종료 시, 종료 분, +버튼]
#   스케줄이 없는 요일은 요일명 → +버튼(add) 만 있음
#   시/분 드롭박스는 별도 ScrollView(오버레이)로 열림
# ------------------------------------------------------------------
TZ_DAYS = ["월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일"]


def _tz_first(iterable):
    """첫 항목 (없으면 None) - utils.py 전역 변수 next('다음') 가 내장 next() 를 가리므로 별도 함수 사용"""
    for item in iterable:
        return item
    return None


def _tz_rect(bounds):
    return tuple(map(int, re.findall(r"\d+", bounds)))


def _tz_tap_node(self, node):
    x1, y1, x2, y2 = node["rect"]
    self.driver.tap([((x1 + x2) // 2, (y1 + y2) // 2)])


def _tz_scroll_views(self):
    """화면의 ScrollView 목록 [{rect, kids:[{desc, cls, enabled, rect}]}]"""
    root = ET.fromstring(self.driver.page_source.encode("utf-8"))
    svs = []
    for sv in root.iter("android.widget.ScrollView"):
        kids = [dict(desc=n.get("content-desc") or "", cls=n.get("class") or "",
                     enabled=n.get("enabled") == "true", rect=_tz_rect(n.get("bounds"))) for n in sv]
        svs.append(dict(rect=_tz_rect(sv.get("bounds")), kids=kids))
    return svs


def _tz_form(self):
    """시간 구역 추가 화면 폼(가장 큰 ScrollView)의 자식 노드"""
    svs = _tz_scroll_views(self)
    if not svs:
        raise NoSuchElementException("시간 구역 추가 화면을 찾을 수 없습니다.")
    return max(svs, key=lambda s: s["rect"][3] - s["rect"][1])["kids"]


def _tz_is_day_header(self, node):
    # 상단 그래프의 요일 라벨(x>=210)과 구분: 요일 블록 제목은 좌측(x=45)
    return node["desc"] in TZ_DAYS and node["rect"][0] < 100


def tz_hide_keyboard(self):
    """복사 팝업 등 다이얼로그가 닫히면 이름 입력란에 포커스가 돌아가 키보드가 다시 열림
    → 키보드 위에서 스와이프하면 이름에 글자가 입력되므로 스크롤 전에 닫는다."""
    try:
        if self.driver.is_keyboard_shown():
            self.driver.hide_keyboard()
            time.sleep(0.5)
    except Exception:
        pass


def tz_scroll(self, dy):
    """폼을 dy 만큼 스크롤 (양수: 아래 요일 쪽으로)"""
    tz_hide_keyboard(self)
    dy = max(-1100, min(1100, dy))
    if dy > 0:
        self.driver.swipe(1060, 1850, 1060, 1850 - dy, 800)
    else:
        self.driver.swipe(1060, 700, 1060, 700 - dy, 800)
    time.sleep(0.8)


def tz_scroll_top(self):
    tz_hide_keyboard(self)
    for _ in range(3):
        self.driver.swipe(1060, 700, 1060, 1800, 400)
    time.sleep(0.8)


def _tz_parse(self, nodes, idx):
    blk = {"copy": None, "add": None, "rows": [], "msgs": []}
    cur = None
    for n in nodes[idx + 1:]:
        if _tz_is_day_header(self, n) or n["cls"].endswith("Button"):
            break
        d = n["desc"]
        if d == "복사":
            blk["copy"] = n
        elif re.fullmatch(r"\d{2}", d):
            if cur is None or len(cur["t"]) == 4:
                cur = {"t": [], "minus": None, "plus": None}
                blk["rows"].append(cur)
            cur["t"].append(n)
        elif d == "":
            if cur is None:
                blk["add"] = n
            elif len(cur["t"]) == 2 and cur["minus"] is None:
                cur["minus"] = n
            elif len(cur["t"]) == 4 and cur["plus"] is None:
                cur["plus"] = n
        else:
            blk["msgs"].append(d)
    return blk


def tz_day(self, day):
    """요일 블록이 화면 위쪽에 오도록 스크롤한 뒤 파싱
    반환: {'copy', 'add', 'rows': [{'t': [시작 시, 시작 분, 종료 시, 종료 분], 'minus', 'plus'}], 'msgs'}"""
    prev_y = None
    direction = -1  # 요일 제목이 하나도 안 보일 때(긴 스케줄 블록 중간) 스크롤 방향 (처음엔 위로)
    tz_hide_keyboard(self)
    for _ in range(14):
        nodes = _tz_form(self)
        heads = [(i, n) for i, n in enumerate(nodes) if _tz_is_day_header(self, n)]
        hit = _tz_first((i, n) for i, n in heads if n["desc"] == day)
        if hit:
            y = hit[1]["rect"][1]
            if 280 <= y <= 720 or y == prev_y:  # 위치가 맞거나 더 이상 스크롤되지 않음
                return _tz_parse(self, nodes, hit[0])
            prev_y = y
            tz_scroll(self, y - 450)
        elif heads:
            direction = -1 if TZ_DAYS.index(heads[0][1]["desc"]) > TZ_DAYS.index(day) else 1
            tz_scroll(self, direction * 900)
        else:
            tz_scroll(self, direction * 600)
    raise NoSuchElementException(f"시간 구역 추가 화면에서 {day} 를 찾을 수 없습니다.")


def tz_times(self, day):
    return [(f"{r['t'][0]['desc']}:{r['t'][1]['desc']}", f"{r['t'][2]['desc']}:{r['t'][3]['desc']}")
            for r in tz_day(self, day)["rows"]]


def tz_pick(self, field, value):
    """시/분 드롭박스를 열어 value 선택 (드롭박스는 화면에 7개씩 보여 필요 시 스크롤)"""
    _tz_tap_node(self, field)
    time.sleep(0.8)
    for _ in range(25):
        svs = _tz_scroll_views(self)
        if len(svs) < 2:
            raise NoSuchElementException(f"시간 선택 드롭박스가 열리지 않았습니다. ({value})")
        dd = min(svs, key=lambda s: s["rect"][3] - s["rect"][1])
        x1, y1, x2, y2 = dd["rect"]
        full = [n for n in dd["kids"]
                if re.fullmatch(r"\d{2}", n["desc"]) and n["rect"][3] - n["rect"][1] >= 60]  # 일부만 보이는 항목 제외
        hit = _tz_first(n for n in full if n["desc"] == value)
        if hit:
            _tz_tap_node(self, hit)
            time.sleep(0.8)
            return
        nums = [int(n["desc"]) for n in full]
        cx, step = (x1 + x2) // 2, min(330, (y2 - y1) // 2)
        if not nums or int(value) > max(nums):
            self.driver.swipe(cx, y2 - 40, cx, y2 - 40 - step, 600)
        else:
            self.driver.swipe(cx, y1 + 40, cx, y1 + 40 + step, 600)
        time.sleep(0.5)
    raise NoSuchElementException(f"시간 선택 드롭박스에서 {value} 를 찾을 수 없습니다.")


def tz_set(self, day, row, start, end):
    """day 의 row(0부터)번째 스케줄을 start~end('HH:MM')로 설정하고 설정값 확인"""
    for pos, val in enumerate(start.split(":") + end.split(":")):
        field = tz_day(self, day)["rows"][row]["t"][pos]
        if field["desc"] != val:
            tz_pick(self, field, val)
    got = tz_times(self, day)[row]
    assert got == (start, end), f"{day} {row + 1}번째 스케줄 설정값 불일치: {got} (기대: {start}~{end})"
    print(f"{day} {row + 1}번째 스케줄 설정: {start} ~ {end}")


def tz_add_row(self, day):
    """스케줄이 없으면 요일의 +버튼, 있으면 마지막 행 종료시간 우측 +버튼 클릭 후 행 증가 확인"""
    blk = tz_day(self, day)
    before = len(blk["rows"])
    btn = blk["add"] if before == 0 else blk["rows"][-1]["plus"]
    assert btn is not None, f"{day} {before + 1}번째 스케줄 + 버튼이 출력되지 않음"
    _tz_tap_node(self, btn)
    time.sleep(1)
    after = tz_day(self, day)
    assert len(after["rows"]) == before + 1, f"{day} 스케줄 행 추가 실패 ({before} → {len(after['rows'])})"
    new = after["rows"][-1]
    assert len(new["t"]) == 4, f"{day} {before + 1}번째 시작/종료 시간 드롭박스 미출력"
    assert new["minus"] is not None, f"{day} {before + 1}번째 - 버튼 미출력"
    return after


def tz_remove_row(self, day, row):
    minus = tz_day(self, day)["rows"][row]["minus"]
    assert minus is not None, f"{day} {row + 1}번째 스케줄 - 버튼 미출력"
    _tz_tap_node(self, minus)
    time.sleep(1)


def tz_copy(self, src, targets):
    """src 요일의 복사 → 팝업 기본 체크 상태 확인 → targets 선택 → 확인"""
    copy_btn = tz_day(self, src)["copy"]
    assert copy_btn is not None, f"{src} 복사 버튼 미출력"
    _tz_tap_node(self, copy_btn)
    time.sleep(1)
    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "스케줄 복사").is_displayed()
    checkbox = "//android.widget.CheckBox[@content-desc='{}']"
    for d in TZ_DAYS:
        checked = self.driver.find_element(AppiumBy.XPATH, checkbox.format(d)).get_attribute("checked")
        expected = "true" if d == src else "false"
        assert checked == expected, f"스케줄 복사 팝업 {d} 체크 상태 {checked} (기대: {expected})"
    for d in targets:
        box = self.driver.find_element(AppiumBy.XPATH, checkbox.format(d))
        box.click()
        assert box.get_attribute("checked") == "true", f"스케줄 복사 팝업 {d} 선택 안 됨"
    self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "확인").click()
    time.sleep(1)


def tz_save_enabled(self):
    return self.driver.find_element(AppiumBy.XPATH, "//android.widget.Button[@content-desc='저장']").get_attribute("enabled") == "true"


def tz_name_input(self):
    tz_scroll_top(self)
    return self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText")


def tz_enter_name(self, name):
    name_input = tz_name_input(self)
    name_input.click()
    name_input.clear()
    name_input.send_keys(name)
    self.driver.back()  # 키보드 닫기
    time.sleep(0.5)
    assert tz_name_input(self).text == name, f"이름 입력값 불일치: {tz_name_input(self).text!r}"


def tz_graph_capture(self, label):
    """시간 설정 그래프는 접근성 정보가 없어 스크린샷으로 남김 (그래프/색상은 스크린샷으로 확인)"""
    tz_scroll_top(self)
    capture_screenshot(self.driver, f"{self._testMethodName}_{label}")
    print(f"[그래프] {label} 스크린샷 저장 - 설정된 시간/색상은 스크린샷으로 확인")


def open_relay_setting(self, relay_name="DI_24_relay 0"):
    """메인 뷰 > I/O 탭 > Relay 선택 > 이름 클릭 → Relay 설정 화면"""
    self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "I/O").click()
    time.sleep(0.5)
    self.driver.tap([IO_EXPAND_POS])  # I/O 메뉴 펼치기
    time.sleep(1)
    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "Sensor").is_displayed()
    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "Relay").is_displayed()
    self.driver.find_element(AppiumBy.XPATH, relay_xpath(relay_name)).click()
    time.sleep(1)
    self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, relay_name).click()
    time.sleep(1)
    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "Relay name").is_displayed()


def tz_open_list(self, kind):
    """Relay(출입문) 설정 > 스케줄 열림/잠금 → 시간 구역 목록"""
    self.driver.find_element(AppiumBy.XPATH, f"//*[starts-with(@content-desc, '{kind}\n')]").click()
    time.sleep(1.5)
    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "시간 구역").is_displayed()


def tz_open_add(self):
    self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "추가").click()
    time.sleep(1.5)
    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "시간 구역 추가").is_displayed()
    assert self.driver.find_element(AppiumBy.XPATH, "//android.widget.EditText").is_displayed()
    for d in TZ_DAYS:
        blk = tz_day(self, d)
        assert blk["add"] is not None and not blk["rows"], f"시간 구역 추가 화면 {d} + 버튼 미출력"
    tz_scroll_top(self)


def tz_item_exists(self, name):
    self.driver.implicitly_wait(0)
    try:
        return bool(self.driver.find_elements(AppiumBy.XPATH, f"//android.view.View[@content-desc='{name}']"))
    finally:
        self.driver.implicitly_wait(10)


def tz_open_edit(self, name, capture=False):
    """시간 구역 목록에서 등록된 스케줄의 우측 버튼 클릭 → 설정된 이름/스케줄 화면
    ※ 수정 화면의 기존 이름은 입력값이 아닌 회색 hint 로 표시되어 text 가 '' 로 읽힘
      (Appium 1.22 는 hint 속성 조회 불가) → 이름은 스크린샷으로 확인, 스케줄 값은 _tz_times 로 확인"""
    self.driver.find_element(AppiumBy.XPATH, f"//android.view.View[@content-desc='{name}']/android.widget.ImageView[2]").click()
    time.sleep(1.5)
    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "시간 구역 추가").is_displayed()
    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "삭제").is_displayed()
    if capture:
        capture_screenshot(self.driver, f"{self._testMethodName}_edit_name")
        print(f"[수정 화면] 설정된 이름({name})은 hint 로 표시되어 스크린샷으로 확인")


def tz_save(self, name):
    assert tz_save_enabled(self), "저장 버튼 비활성화 상태"
    self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "저장").click()
    time.sleep(2)
    assert self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "시간 구역").is_displayed()
    assert tz_item_exists(self, name), f"저장한 스케줄 {name} 이 목록에 출력되지 않음"
    print(f"스케줄 저장: {name}")


def tz_delete_if_exists(self, names):
    """시간 구역 목록에서 names 중 남아 있는 스케줄 삭제 (이전 실행 잔여 데이터 정리)"""
    for name in names:
        if tz_item_exists(self, name):
            print(f"[시간 구역 정리] 잔여 스케줄 삭제: {name}")
            tz_open_edit(self, name)
            self.driver.find_element(AppiumBy.ACCESSIBILITY_ID, "삭제").click()
            time.sleep(1.5)


# ---------------------------------------------------------------------------
# 비디오 카메라 설정(톱니바퀴) 진입 (T14029)
# ---------------------------------------------------------------------------
CAMERA_SETTING_BTN = (1006, 545)   # 단일 뷰 영상 우상단 톱니바퀴 중심 (1080x2340)
VIDEO_AREA_CENTER = (540, 840)     # 영상 영역 중앙 (오버레이 아이콘 다시 표시용)


def open_camera_setting(self, cam_name="CAM_1", load_timeout=15, retries=3):
    """영상 로딩(카메라명 표시) 대기 → 톱니바퀴 탭 → '카메라 설정' 진입 확인.
    진입 안 되면 영상 영역을 한 번 탭해 오버레이 아이콘을 다시 띄운 뒤 재시도한다."""
    self.driver.implicitly_wait(0)
    try:
        # 1) 영상 로딩 대기: 카메라명이 화면에 나타날 때까지 (못 찾아도 진행)
        end = time.time() + load_timeout
        cam_xpath = f"//*[contains(@content-desc,'{cam_name}') or contains(@text,'{cam_name}')]"
        while time.time() < end and not _visible(self, AppiumBy.XPATH, cam_xpath):
            time.sleep(0.5)
        time.sleep(1)

        # 2) 톱니바퀴 탭 → '카메라 설정' 확인, 실패 시 재시도
        for attempt in range(1, retries + 1):
            self.driver.tap([CAMERA_SETTING_BTN])
            end = time.time() + 3
            while time.time() < end:
                if self.driver.find_elements(AppiumBy.ACCESSIBILITY_ID, "카메라 설정"):
                    return
                time.sleep(0.5)
            print(f"------------------- 카메라 설정 진입 실패, 재시도 {attempt}/{retries}")
            if attempt < retries:
                self.driver.tap([VIDEO_AREA_CENTER])  # 오버레이 아이콘 다시 표시
                time.sleep(1)
        raise Exception("카메라 설정 화면 진입 실패")
    finally:
        self.driver.implicitly_wait(10)


BACK_BTN = (67, 175)
def wait_page_and_back(self, page_acc_id, timeout=10, retries=2):
    """화면(page_acc_id 요소)이 뜬 것을 확인한 뒤 뒤로가기 좌표 탭.
    탭 후에도 해당 화면이 남아 있으면 재시도."""
    WebDriverWait(self.driver, timeout).until(
        EC.visibility_of_element_located((AppiumBy.ACCESSIBILITY_ID, page_acc_id)),
        message=f"'{page_acc_id}' 화면 미표시")
    time.sleep(1)  # 화면 전환 애니메이션 완료 대기
    self.driver.implicitly_wait(0)
    try:
        for i in range(retries + 1):
            self.driver.tap([BACK_BTN])
            time.sleep(1.5)
            if not self.driver.find_elements(AppiumBy.ACCESSIBILITY_ID, page_acc_id):
                return
            print(f"------------------- '{page_acc_id}' 화면 유지, 뒤로가기 재시도 {i + 1}/{retries}")
    finally:
        self.driver.implicitly_wait(10)
