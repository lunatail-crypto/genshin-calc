# -*- coding: utf-8 -*-
"""
원신 육성 계산기 (호요 소식 모아보기 1.11.0 의 '육성 계산 > 원신'만 따로 뺀 프로그램)

- 실행하면 이 PC 안에서만 열리는 작은 웹 서버를 띄우고 브라우저로 계산기 화면을 연다.
- 계산 기능은 genshin_calc.py (호요소식 1.11.0 의 같은 이름 파일에서 시작, 1.1.0 부터 저장 위치·쿠키가 다름)에 있다.
- 로그인 정보·재료 목록은 이 프로그램 전용 폴더(%APPDATA%\\원신육성계산기)에 둔다.
- 검은 창을 닫으면 꺼진다. 파이썬 기본 기능만 쓴다.

변경 기록
  1.0.0 (2026-12-14) 첫 버전: 호요소식 1.11.0 에서 원신 육성 계산기만 분리 (출시 캐릭터·출시 예정 캐릭터·무기, HoYoLAB 로그인, 다크 모드)
  1.1.0 (2026-12-14) 로그인 쿠키를 꼭 필요한 2개(ltoken_v2, ltuid_v2)만 저장. 저장 폴더를 %APPDATA%\\원신육성계산기 로 분리
                     (호요소식과 로그인 공유 안 함 → 처음 한 번 다시 로그인, 재료 목록도 처음 한 번 다시 만듦)
  1.1.1 (2026-12-14) 'HoYoLAB 로그인'을 누르면 로그인 창이 다른 창들 뒤에 숨지 않고 화면 맨 위로 올라옴
                     (이미 열려 있을 때 다시 누르면 그 창을 다시 맨 위로)
"""
import json
import os
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import genshin_calc as gcalc

VERSION = "1.1.1"
PORT = 8788  # 호요소식(8787)과 같이 켜 둘 수 있게 다른 번호

# exe 로 묶으면 index.html 은 임시 풀림 폴더(_MEIPASS)에 있다
HERE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
URL = "http://127.0.0.1:%d/" % PORT


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, body, ctype="application/json; charset=utf-8", code=200):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, obj, code=200):
        return self.send(json.dumps(obj, ensure_ascii=False), code=code)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            with open(os.path.join(HERE, "index.html"), encoding="utf-8") as f:
                return self.send(f.read().replace("{{VERSION}}", VERSION), "text/html; charset=utf-8")
        if u.path == "/api/calc/status":
            return self.send_json(gcalc.status())
        try:
            if u.path == "/api/calc/characters":
                return self.send_json({"list": gcalc.character_list()})
            if u.path == "/api/calc/families":
                return self.send_json(gcalc.families())
            if u.path == "/api/calc/weapons":
                return self.send_json({"list": gcalc.weapon_list()})
            if u.path == "/api/calc/upcoming":
                return self.send_json(gcalc.upcoming_from_site())
        except Exception as ex:
            return self.send_json({"error": str(ex)[:300]}, 502)
        self.send("not found", "text/plain", 404)

    def do_POST(self):
        u = urlparse(self.path)
        # 다른 웹사이트가 몰래 요청하지 못하게: 이 화면만 붙이는 머리글이 있어야 받는다
        if self.headers.get("X-Genshin-Calc") != "1":
            return self.send_json({"error": "forbidden"}, 403)
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}") if n else {}
        except ValueError:
            return self.send_json({"error": "bad json"}, 400)
        try:
            if u.path == "/api/calc/login":
                gcalc.start_login()
                res = gcalc.status()
            elif u.path == "/api/calc/logout":
                gcalc.logout()
                res = gcalc.status()
            elif u.path == "/api/calc/compute":
                res = gcalc.compute_released(body.get("plans") or [])
            elif u.path == "/api/calc/upcoming":
                res = gcalc.compute_upcoming(body)
            else:
                return self.send("not found", "text/plain", 404)
            return self.send_json(res)
        except gcalc.CalcError as ex:
            return self.send_json({"error": str(ex)}, 400)
        except Exception as ex:
            return self.send_json({"error": "%s: %s" % (type(ex).__name__, str(ex)[:300])}, 502)


def main():
    try:
        os.system("title 원신 육성 계산기 v" + VERSION)
    except Exception:
        pass
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        print("이미 실행 중입니다. 브라우저 화면만 엽니다.")
        webbrowser.open(URL)
        return
    srv.daemon_threads = True
    gcalc.build_catalog_async()  # 출시 예정 캐릭터용 재료 목록 (처음 한 번 2~3분, 이후 새 캐릭터만)
    print("원신 육성 계산기 v%s 실행 중: %s" % (VERSION, URL))
    print("이 창을 닫으면 프로그램이 꺼집니다.")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.5, webbrowser.open, args=(URL,)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
