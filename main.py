import threading
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from webdriver_manager.chrome import ChromeDriverManager
import os
import time
import requests
from datetime import datetime, timezone, timedelta
from dotenv import load_dotenv
import pandas as pd
import ccxt

load_dotenv()

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
SYMBOL = os.getenv("SYMBOL", "BTC/USDT")
EXCHANGE_ID = os.getenv("EXCHANGE", "binance")
TIMEFRAME = os.getenv("TIMEFRAME", "4h")
BB_PERIOD = int(os.getenv("BB_PERIOD", "20"))
BB_STD = float(os.getenv("BB_STD", "2"))
POLL_SEC = int(os.getenv("POLL_SECONDS", "30"))
CANDLES_LIM = int(os.getenv("CANDLES_LIMIT", "300"))

assert BOT_TOKEN and CHAT_ID

EVENT_URL = "https://upbit.com/service_center/notice"
seen_links = {}


def check_upbit_events():
    global seen_links
    print(f"[{datetime.now()}] seen_links: ", seen_links)
    try:
        options = webdriver.ChromeOptions()
        options.add_argument("--headless")  # 화면 안 띄우기
        options.add_argument("--no-sandbox")
        options.add_argument("--disable-dev-shm-usage")

        driver = webdriver.Chrome(service=Service(
            ChromeDriverManager().install()), options=options)
        driver.get(EVENT_URL)

        # 페이지 로딩 대기
        driver.implicitly_wait(10)

        link_elements = driver.find_elements(
            By.CSS_SELECTOR, "section.ty02 article table tbody tr td a"
        )

        for link_element in link_elements:
            title = link_element.text.strip()
            link = link_element.get_attribute("href")

            if title.startswith("이벤트") and "토큰 받아" and "이벤트 시작" in title[3:] and link not in seen_links:
                title = title[3:]
                seen_links.add(link)

                if "이벤트 종료" in title[3:]:
                    msg = f"🎉 업비트 토큰 받기 이벤트\n\n{title}"
                else:
                    msg = f"🎉 업비트 토큰 받기 이벤트\n\n{title}\n{link}"

                send_telegram(msg)  # 버퍼 거치지 않고 바로 전송
                print(f"[{datetime.now()}] Upbit Event Sent:", title, link)

        driver.quit()

    except Exception as e:
        print("업비트 이벤트 크롤링 오류:", e)


def start_upbit_event_monitor():
    while True:
        check_upbit_events()
        time.sleep(60)  # 1분 주기


def send_telegram(text: str):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    try:
        requests.post(url, json={"chat_id": CHAT_ID,
                      "text": text, "parse_mode": "HTML"}, timeout=10)
    except Exception as e:
        print("Telegram error:", e)


def utc_to_kst(ms):
    dt = datetime.fromtimestamp(ms/1000, tz=timezone.utc)
    dt = dt + timedelta(hours=9)
    return dt.strftime("%Y-%m-%d %H:%M:%S KST")


def format_price(val):
    return f"{int(val):,}"


def compute_bb(df: pd.DataFrame, period: int, std_mult: float):
    ma = df["close"].rolling(period).mean()
    sd = df["close"].rolling(period).std(ddof=0)
    df["bb_mid"] = ma
    df["bb_upper"] = ma + std_mult * sd
    df["bb_lower"] = ma - std_mult * sd
    return df


def crossed(a_prev, a_now, b_prev, b_now):
    if a_prev < b_prev and a_now >= b_now:
        return "up"
    if a_prev > b_prev and a_now <= b_now:
        return "down"
    return None


# --- exchange ---
ex_class = getattr(ccxt, EXCHANGE_ID)
ex = ex_class({"enableRateLimit": True})

message_buffer = []
last_sent_per_type = {}  # type별 마지막 전송 시간
last_signal_key = None
last_touch_price = None


def buffer_message(key, text):
    global message_buffer, last_sent_per_type
    now = time.time()
    if any(k == key and m == text for k, m in message_buffer):
        return
    if key in last_sent_per_type and now - last_sent_per_type[key] < 600:
        return
    message_buffer.append((key, text))
    last_sent_per_type[key] = now


def flush_messages():
    global message_buffer
    for _, msg in message_buffer:
        send_telegram(msg)
        print(f"[{datetime.now()}] Sent:", msg.replace("\n", " | "))
        time.sleep(1)
    message_buffer = []


def check_and_alert():
    global last_signal_key
    ohlcv = ex.fetch_ohlcv(SYMBOL, timeframe=TIMEFRAME, limit=CANDLES_LIM)
    if not ohlcv or len(ohlcv) < BB_PERIOD + 3:
        return

    df = pd.DataFrame(
        ohlcv, columns=["time", "open", "high", "low", "close", "volume"])
    df = compute_bb(df, BB_PERIOD, BB_STD)
    df = compute_rsi(df)

    prev = df.iloc[-3]
    curr = df.iloc[-2]

    events = []

    # 볼린저밴드 알람
    cross_upper = crossed(prev.close, curr.close, prev.bb_upper, curr.bb_upper)
    if cross_upper == "up":
        events.append(("UPPER_UP",
                       f"😎 BTC 상단선 상향 돌파\n종가: {format_price(curr.close)}\n상단선: {format_price(curr.bb_upper)}\n봉시간: {utc_to_kst(curr.time)}"))
    elif cross_upper == "down":
        events.append(("UPPER_DOWN",
                       f"🔔 BTC 상단선 하향 이탈\n종가: {format_price(curr.close)}\n상단선: {format_price(curr.bb_upper)}\n봉시간: {utc_to_kst(curr.time)}"))

    cross_mid = crossed(prev.close, curr.close, prev.bb_mid, curr.bb_mid)
    if cross_mid == "up":
        events.append(("MID_UP",
                       f"😎 BTC 중단선 상향 돌파\n종가: {format_price(curr.close)}\n중단선: {format_price(curr.bb_mid)}\n봉시간: {utc_to_kst(curr.time)}"))
    elif cross_mid == "down":
        events.append(("MID_DOWN",
                       f"🚨 BTC 중단선 하향 이탈\n종가: {format_price(curr.close)}\n중단선: {format_price(curr.bb_mid)}\n봉시간: {utc_to_kst(curr.time)}"))

    cross_low = crossed(prev.close, curr.close, prev.bb_lower, curr.bb_lower)
    if cross_low == "up":
        events.append(("LOW_UP",
                       f"😄 BTC 하단선 상향 돌파\n종가: {format_price(curr.close)}\n하단선: {format_price(curr.bb_lower)}\n봉시간: {utc_to_kst(curr.time)}"))
    elif cross_low == "down":
        events.append(("LOW_DOWN",
                       f"🚨 BTC 하단선 하향 이탈\n종가: {format_price(curr.close)}\n하단선: {format_price(curr.bb_lower)}\n봉시간: {utc_to_kst(curr.time)}"))

    # RSI 알람
    rsi_msgs = check_rsi_alert(df)
    events.extend(rsi_msgs)

    # 여러 선이 동시에 돌파된 경우 마지막(하향 시 하단, 상향 시 상단)만 알림
    if events:
        # 하향돌파 우선순위: LOW > MID > UPPER
        # 상향돌파 우선순위: UPPER > MID > LOW
        down_events = [e for e in events if e[0].endswith("_DOWN")]
        up_events = [e for e in events if e[0].endswith("_UP")]

        final_event = None
        if down_events:
            final_event = down_events[-1]  # 마지막 하향돌파(가장 아래선)
        elif up_events:
            final_event = up_events[0]  # 첫 상향돌파(가장 위선)
        else:
            # RSI 알람 같은 경우는 그대로 모두 보냄
            for key, msg in events:
                buffer_message(key, msg)
            return

        key, msg = final_event
        sig_key = f"{int(curr.time)}:{key}"
        if sig_key != last_signal_key:
            buffer_message(key, msg)
            print(f"[{datetime.now()}] Buffered:",
                  sig_key, msg.replace("\n", " | "))
            last_signal_key = sig_key


last_rsi_state = "neutral"
last_rsi_alert_time = None


def compute_rsi(df: pd.DataFrame, period: int = 14) -> pd.DataFrame:
    delta = df["close"].diff()

    gain = delta.where(delta > 0, 0.0)
    loss = -delta.where(delta < 0, 0.0)

    # Wilder’s smoothing (EMA 기반)
    avg_gain = gain.ewm(alpha=1/period, min_periods=period,
                        adjust=False).mean()
    avg_loss = loss.ewm(alpha=1/period, min_periods=period,
                        adjust=False).mean()

    rs = avg_gain / avg_loss
    df["rsi"] = 100 - (100 / (1 + rs))

    return df


def check_rsi_alert(df):
    global last_rsi_state, last_rsi_alert_time
    curr = df.iloc[-2]
    now = datetime.now()

    state = "neutral"
    if curr.rsi >= 70:
        state = "overbought"
    elif curr.rsi <= 30:
        state = "oversold"

    messages = []
    if state != last_rsi_state:
        # 돌입 알람
        if state == "overbought":
            messages.append(("RSI_OVERBOUGHT",
                             f"🔥 RSI 과매수 구간 돌입\nRSI: {curr.rsi:.0f}\n봉시간: {utc_to_kst(curr.time)}"))
        elif state == "oversold":
            messages.append(("RSI_OVERSOLD",
                             f"❄️ RSI 과매도 구간 돌입\nRSI: {curr.rsi:.0f}\n봉시간: {utc_to_kst(curr.time)}"))
        else:
            # 구간 이탈
            if last_rsi_state == "overbought":
                messages.append(("RSI_EXIT_OVERBOUGHT",
                                 f"✅ RSI 과매수 구간 이탈\nRSI: {curr.rsi:.0f}\n봉시간: {utc_to_kst(curr.time)}"))
            elif last_rsi_state == "oversold":
                messages.append(("RSI_EXIT_OVERSOLD",
                                 f"✅ RSI 과매도 구간 이탈\nRSI: {curr.rsi:.0f}\n봉시간: {utc_to_kst(curr.time)}"))

        last_rsi_alert_time = now
        last_rsi_state = state

    else:
        # 상태 유지 중이라면 4시간마다 알람
        if state in ["overbought", "oversold"]:
            if (last_rsi_alert_time is None) or (now - last_rsi_alert_time >= timedelta(hours=4)):
                if state == "overbought":
                    messages.append(("RSI_OVERBOUGHT_HOLD",
                                     f"🔥 RSI 과매수 구간 유지\nRSI: {curr.rsi:.0f}\n봉시간: {utc_to_kst(curr.time)}"))
                elif state == "oversold":
                    messages.append(("RSI_OVERSOLD_HOLD",
                                     f"❄️ RSI 과매도 구간 유지\nRSI: {curr.rsi:.0f}\n봉시간: {utc_to_kst(curr.time)}"))
                last_rsi_alert_time = now

    return messages


# --- bias 주기 적용용 전역 변수 선언 (파일 상단 전역 위치에 추가) ---
touch_count = 0
last_touch_time = 0
touch_interval = 600  # 10분 (기본값)


def check_realtime_touch():
    """실시간 가격 하단선 터치, 주기 bias 적용"""
    global last_touch_price, touch_count, last_touch_time, touch_interval

    ohlcv = ex.fetch_ohlcv(SYMBOL, timeframe=TIMEFRAME, limit=CANDLES_LIM)
    df = pd.DataFrame(
        ohlcv, columns=["time", "open", "high", "low", "close", "volume"])
    df = compute_bb(df, BB_PERIOD, BB_STD)
    curr = df.iloc[-1]

    ticker = ex.fetch_ticker(SYMBOL)
    price = ticker["last"]
    now = time.time()

    # bias 주기 로직
    if price <= curr.bb_lower:
        if now - last_touch_time >= touch_interval:  # 주기 도달했을 때만
            last_touch_price = price
            buffer_message("REALTIME_TOUCH",
                           f"⚡ BTC 실시간 하단선 터치\n현재가: {format_price(price)}\n하단선: {format_price(curr.bb_lower)}\n봉시간(진행중): {utc_to_kst(curr.time)}")
            print(f"[{datetime.now()}] Buffered realtime:",
                  price, curr.bb_lower)

            last_touch_time = now
            touch_count += 1

            # 5회마다 주기 늘리기
            if touch_count <= 5:
                touch_interval = 600  # 10분
            elif touch_count <= 10:
                touch_interval = 1200  # 20분
            else:
                touch_interval = 1800  # 30분

    else:
        # 하단선 이탈 시 초기화
        touch_count = 0
        touch_interval = 600


if __name__ == "__main__":
    print(
        f"Start BB watch: {SYMBOL} {TIMEFRAME}, period={BB_PERIOD}, std={BB_STD}")
    # send_telegram(f"✅ BB Watch Bot Started\n심볼: {SYMBOL}, 타임프레임: {TIMEFRAME}")

    # 업비트 이벤트 모니터링 쓰레드 시작
    # threading.Thread(target=start_upbit_event_monitor, daemon=True).start()

    while True:
        try:
            check_and_alert()
            check_realtime_touch()
            if message_buffer:
                flush_messages()
        except ccxt.RateLimitExceeded as e:
            print("Rate limit, sleeping 10s", e)
            time.sleep(10)
        except Exception as e:
            print("Error:", e)
        time.sleep(POLL_SEC)
