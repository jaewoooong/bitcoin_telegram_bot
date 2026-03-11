### 비트코인 알람 봇
---
특정 보조지표 기준을 감지해 자동으로 텔레그램으로 푸시 메세지를 보내줍니다.

#### 환경설정 및 실행
```bash
# 가상환경 생성
python -m venv .venv

# 가상환경 활성화
# Windows:
.venv\Scripts\activate
# Mac/Linux:
source .venv/bin/activate

# 필수 종속성 설치
pip install -r requirements.txt

# 프로그램 실행
python main.py
```