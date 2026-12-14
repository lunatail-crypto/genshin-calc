# -*- coding: utf-8 -*-
"""
원신 육성 계산기 (호요 소식 모아보기 1.2.0 의 계산기에서 갈라져 나옴)

- HoYoLAB 공식 육성계산기(sg-act-public-api)에 물어 가방 기준 필요·보유·부족 재료를 계산한다.
- 로그인: PC에 있는 크롬(없으면 Edge)을 이 프로그램 전용 프로필로 띄워 사용자가 직접 로그인하면,
  크롬 개발자 연결(CDP)로 hoyolab.com 로그인 쿠키 중 꼭 필요한 2개(ltoken_v2, ltuid_v2)만 읽어
  %APPDATA%\\원신육성계산기 에 저장한다. (쿠키 값은 화면·기록에 남기지 않는다.)
  - 1.1.0 (2026-12-14) 시험: 원신 계정 찾기·보유 캐릭터·가방 계산 모두 이 2개로 된다.
    더 강한 쿠키(cookie_token_v2, account_*)는 저장하지 않는다.
- 출시 예정 캐릭터: 재료 종류만 고르면, 같은 재료를 쓰는 출시 캐릭터로 공식 계산기에 물어
  그 재료의 필요·부족 개수를 가져온다(같은 성급이면 필요 개수가 같기 때문).
파이썬 기본 기능만 쓴다.
"""
import base64
import json
import os
import socket
import subprocess
import threading
import time
import urllib.request
from urllib.parse import urlencode, urlparse

API = "https://sg-act-public-api.hoyolab.com/event/e20200928calculate"
APPDIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "원신육성계산기")
COOKIE_FILE = os.path.join(APPDIR, "hoyolab_login.json")
CATALOG_FILE = os.path.join(APPDIR, "genshin_catalog.json")
PROFILE_DIR = os.path.join(APPDIR, "login_chrome")  # 평소 크롬과 따로 쓰는 로그인 전용 프로필
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
KEEP = ("ltoken_v2", "ltuid_v2")  # 원신 계산에 꼭 필요한 것만 (1.1.0 시험으로 확인)
SERVERS = {"6": "os_usa", "7": "os_euro", "8": "os_asia", "18": "os_asia", "9": "os_cht"}
ELEMENTS = {1: "불", 2: "바람", 3: "바위", 4: "풀", 5: "번개", 6: "물", 7: "얼음"}

os.makedirs(APPDIR, exist_ok=True)


class CalcError(Exception):
    pass


# ================================================================ 로그인 정보
def load_login():
    try:
        with open(COOKIE_FILE, encoding="utf-8") as f:
            d = json.load(f)
        if d.get("cookie", {}).get("ltoken_v2"):
            return d
    except Exception:
        pass
    return None


def save_login(d):
    with open(COOKIE_FILE, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)


def logout():
    try:
        os.remove(COOKIE_FILE)
    except FileNotFoundError:
        pass


def _cookie_header(login):
    return "; ".join("%s=%s" % kv for kv in (login or {}).get("cookie", {}).items() if kv[0] in KEEP)


# ================================================================ HTTP
def _req(url, body=None, login=None, method=None):
    h = {"User-Agent": UA, "Referer": "https://act.hoyolab.com/", "Origin": "https://act.hoyolab.com",
         "x-rpc-language": "ko-kr", "Accept": "application/json"}
    data = None
    if body is not None:
        h["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    if login:
        h["Cookie"] = _cookie_header(login)
    r = urllib.request.Request(url, data=data, headers=h, method=method or ("POST" if data else "GET"))
    with urllib.request.urlopen(r, timeout=30) as resp:
        j = json.loads(resp.read().decode("utf-8"))
    if j.get("retcode") != 0:
        raise CalcError("%s (%s)" % (j.get("message"), j.get("retcode")))
    return j.get("data") or {}


def api_post(path, body, login=None, with_user=False):
    body = dict(body)
    body["lang"] = "ko-kr"
    if with_user and login:
        body["uid"] = str(login["uid"])
        body["region"] = login["region"]
    return _req(API + path, body, login if with_user else None)


def api_get(path, params, login=None):
    params = dict(params)
    params["lang"] = "ko-kr"
    return _req(API + path + "?" + urlencode(params), login=login)


# ================================================================ Edge 전용 로그인 창
login_state = {"state": "idle", "message": ""}
_login_lock = threading.Lock()


def _find_browser():
    """크롬을 먼저 찾고, 없으면 Edge."""
    for p in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
              os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if os.path.exists(p):
            return p
    return None


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _ws_call(ws_url, method, params=None):
    """아주 작은 WebSocket 클라이언트: CDP 명령 하나를 보내고 결과를 받는다."""
    u = urlparse(ws_url)
    s = socket.create_connection((u.hostname, u.port), timeout=10)
    try:
        key = base64.b64encode(os.urandom(16)).decode()
        s.sendall(("GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n"
                   % (u.path, u.hostname, u.port, key)).encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = s.recv(4096)
            if not chunk:
                raise CalcError("Edge 연결 실패")
            buf += chunk
        if b" 101 " not in buf.split(b"\r\n", 1)[0]:
            raise CalcError("Edge 연결 거부")
        rest = buf.split(b"\r\n\r\n", 1)[1]

        payload = json.dumps({"id": 1, "method": method, "params": params or {}}).encode()
        mask = os.urandom(4)
        n = len(payload)
        head = bytearray([0x81])
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head += bytes([0x80 | 126]) + n.to_bytes(2, "big")
        else:
            head += bytes([0x80 | 127]) + n.to_bytes(8, "big")
        s.sendall(bytes(head) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

        def recv_exact(k):
            nonlocal rest
            while len(rest) < k:
                chunk = s.recv(65536)
                if not chunk:
                    raise CalcError("Edge 연결 끊김")
                rest += chunk
            out, rest = rest[:k], rest[k:]
            return out

        msg = b""
        while True:
            b1, b2 = recv_exact(2)
            ln = b2 & 0x7F
            if ln == 126:
                ln = int.from_bytes(recv_exact(2), "big")
            elif ln == 127:
                ln = int.from_bytes(recv_exact(8), "big")
            data = recv_exact(ln)
            op = b1 & 0x0F
            if op in (0x1, 0x0):
                msg += data
                if b1 & 0x80:
                    j = json.loads(msg.decode("utf-8"))
                    if j.get("id") == 1:
                        return j.get("result") or {}
                    msg = b""
            elif op == 0x8:
                raise CalcError("Edge 연결 종료")
    finally:
        s.close()


def _game_account(login):
    """로그인한 HoYoLAB 계정의 원신 UID·서버를 찾는다."""
    uid = login["cookie"].get("ltuid_v2")
    d = _req("https://bbs-api-os.hoyolab.com/game_record/card/wapi/getGameRecordCard?uid=%s" % uid, login=login)
    for g in d.get("list") or []:
        if g.get("game_id") == 2:
            return str(g["game_role_id"]), g.get("region") or SERVERS.get(str(g["game_role_id"])[:-8]), g.get("nickname", "")
    raise CalcError("이 HoYoLAB 계정에 연결된 원신 계정을 찾지 못했습니다")


# 페이지가 뜨면 '로그인' 버튼을 대신 눌러 로그인 창을 바로 띄운다 (아이디·비밀번호 입력은 사용자가 직접)
_OPEN_LOGIN_JS = r"""
(() => {
  if (document.readyState !== 'complete') return 'notyet';
  if (document.querySelector('input[type=password], iframe[src*="login-platform"]')) return 'shown';
  const btn = [...document.querySelectorAll('span, button, a, div')].find(e =>
    e.childElementCount === 0 && e.textContent.trim() === '로그인' && e.offsetParent !== null);
  if (!btn) return 'notyet';
  (btn.closest('button, a, [class*=btn], [class*=button]') || btn).click();
  return 'clicked';
})()
"""


def _open_login_form(port):
    """로그인 창이 떴거나(또는 이미 로그인돼 버튼이 없음) 더 할 일이 없으면 True."""
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % port, timeout=3) as r:
            pages = [p for p in json.loads(r.read().decode())
                     if p.get("type") == "page" and "hoyolab.com" in p.get("url", "")]
        if not pages:
            return False
        res = _ws_call(pages[0]["webSocketDebuggerUrl"], "Runtime.evaluate",
                       {"expression": _OPEN_LOGIN_JS, "returnByValue": True})
        return (res.get("result") or {}).get("value") == "shown"
    except Exception:
        return False


# ---------------------------------------------------------------- 로그인 창을 화면 맨 위로
_login_proc = {"pid": None}


def _find_login_windows(pid):
    """로그인 전용 크롬 창 찾기: 띄운 크롬 프로세스의 창, 또는 제목에 HoYoLAB 이 들어간 크롬 창."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(h, _):
        if not user32.IsWindowVisible(h):
            return True
        cls = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(h, cls, 64)
        if cls.value != "Chrome_WidgetWin_1":
            return True
        wpid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(h, ctypes.byref(wpid))
        n = user32.GetWindowTextLengthW(h)
        title = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(h, title, n + 1)
        if n and (wpid.value == pid or "HoYoLAB" in title.value):
            found.append(h)
        return True

    user32.EnumWindows(proto(cb), 0)
    return found


def _raise_window(h):
    """창을 다른 모든 창 위로 올리고 앞으로 가져온다."""
    import ctypes
    user32 = ctypes.windll.user32
    HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
    flags = 0x0001 | 0x0002 | 0x0040  # SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW
    user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    if user32.IsIconic(h):
        user32.ShowWindow(h, 9)  # SW_RESTORE
    # 잠깐 '항상 위'로 올렸다가 풀면 다른 창들 위에 남는다
    user32.SetWindowPos(h, HWND_TOPMOST, 0, 0, 0, 0, flags)
    user32.SetWindowPos(h, HWND_NOTOPMOST, 0, 0, 0, 0, flags)
    # Windows 는 뒤에 있던 프로그램이 앞으로 나오는 걸 막으므로,
    # 지금 앞에 있는 창의 입력에 잠깐 붙었다가(AttachThreadInput) Alt 키를 눌렀다 떼는 방법으로 허용받는다
    kernel32 = ctypes.windll.kernel32
    fg = user32.GetForegroundWindow()
    me = kernel32.GetCurrentThreadId()
    other = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    attached = bool(other and other != me and user32.AttachThreadInput(me, other, True))
    try:
        user32.keybd_event(0x12, 0, 0, 0)
        user32.BringWindowToTop(h)
        user32.SetForegroundWindow(h)
        user32.keybd_event(0x12, 0, 2, 0)
    finally:
        if attached:
            user32.AttachThreadInput(me, other, False)


def _bring_login_to_front(pid, seconds=20):
    """창이 뜰 때까지 기다렸다가 맨 위로 올린다 (최대 seconds 초)."""
    if os.name != "nt":
        return False
    end = time.time() + seconds
    while time.time() < end:
        try:
            wins = _find_login_windows(pid)
            if wins:
                time.sleep(0.3)  # 창이 다 그려진 뒤에 올린다
                for h in wins:
                    _raise_window(h)
                return True
        except Exception:
            return False
        time.sleep(0.3)
    return False


def start_login():
    with _login_lock:
        if login_state["state"] == "waiting":
            # 이미 열려 있으면 그 창을 다시 맨 위로
            threading.Thread(target=_bring_login_to_front, args=(_login_proc["pid"], 3), daemon=True).start()
            return
        login_state.update(state="waiting", message="크롬 로그인 창을 여는 중…")
    threading.Thread(target=_login_worker, daemon=True).start()


def _login_worker():
    edge = _find_browser()
    if not edge:
        login_state.update(state="error", message="크롬(또는 Edge)을 찾지 못했습니다")
        return
    port = _free_port()
    os.makedirs(PROFILE_DIR, exist_ok=True)
    # 전용 프로필 크롬이 이미 떠 있으면 새 실행은 그 창에 넘겨지고 바로 끝난다.
    # 그래서 실제 연결 포트는 프로필 폴더의 DevToolsActivePort 파일에서 읽는다.
    proc = subprocess.Popen([edge, "--remote-debugging-port=%d" % port, "--user-data-dir=" + PROFILE_DIR,
                             "--no-first-run", "--no-default-browser-check", "--window-size=1100,860",
                             "--app=https://www.hoyolab.com/home"])
    _login_proc["pid"] = proc.pid
    threading.Thread(target=_bring_login_to_front, args=(proc.pid,), daemon=True).start()
    login_state.update(message="열린 창에서 HoYoLAB에 로그인해 주세요")
    deadline = time.time() + 15 * 60
    ws, fails, seen, opened, tries = None, 0, False, False, 0
    port_file = os.path.join(PROFILE_DIR, "DevToolsActivePort")
    try:
        while time.time() < deadline:
            time.sleep(2)
            try:
                if not ws:
                    try:
                        with open(port_file, encoding="utf-8") as f:
                            port = int(f.readline().strip())
                    except (OSError, ValueError):
                        pass
                    with urllib.request.urlopen("http://127.0.0.1:%d/json/version" % port, timeout=3) as r:
                        ws = json.loads(r.read().decode())["webSocketDebuggerUrl"]
                res = _ws_call(ws, "Storage.getCookies")
                fails, seen = 0, True
                if not opened and tries < 20:  # 최대 약 40초 동안 로그인 버튼을 대신 눌러 본다
                    tries += 1
                    opened = _open_login_form(port)
            except Exception:
                ws = None
                fails += 1
                # 한 번 연결됐다가 10초 넘게 끊기면 창이 닫힌 것, 처음부터 30초 넘게 안 되면 실패
                if (seen and fails > 5) or (not seen and fails > 15):
                    break
                continue
            jar = {c["name"]: c["value"] for c in res.get("cookies", [])
                   if c.get("domain", "").endswith("hoyolab.com") and c["name"] in KEEP}
            if jar.get("ltoken_v2") and jar.get("ltuid_v2"):
                login = {"cookie": jar, "saved": int(time.time())}
                try:
                    login["uid"], login["region"], login["nickname"] = _game_account(login)
                except Exception as ex:
                    login_state.update(state="error", message="로그인은 됐지만 원신 계정을 못 찾았습니다: %s" % ex)
                    return
                save_login(login)
                login_state.update(state="done", message="로그인 완료")
                try:
                    _ws_call(ws, "Browser.close")
                except Exception:
                    pass
                return
        if login_state["state"] == "waiting":
            login_state.update(state="error", message="로그인 창이 닫혔거나 시간이 지났습니다")
    finally:
        if proc.poll() is None and login_state["state"] != "waiting":
            try:
                proc.terminate()
            except Exception:
                pass


def status():
    lg = load_login()
    return {"logged_in": bool(lg), "uid": lg and lg.get("uid"), "region": lg and lg.get("region"),
            "nickname": lg and lg.get("nickname"), "login": dict(login_state),
            "catalog": catalog_state}


# ================================================================ 캐릭터 목록
_cache = {}


def all_characters():
    if "all" in _cache and time.time() - _cache["all"][0] < 3600:
        return _cache["all"][1]
    out, page = [], 1
    while True:
        d = api_post("/v1/avatar/list", {"page": page, "size": 100, "element_attr_ids": [], "weapon_cat_ids": []})
        out += d.get("list") or []
        if not d.get("list") or len(out) >= d.get("total", 0):
            break
        page += 1
    _cache["all"] = (time.time(), out)
    return out


def owned_characters(login):
    out, page = [], 1
    while True:
        d = api_post("/v1/sync/avatar/list", {"page": page, "size": 100, "element_attr_ids": [], "weapon_cat_ids": []},
                     login, with_user=True)
        out += d.get("list") or []
        if not d.get("list") or len(out) >= d.get("total", 0):
            break
        page += 1
    return out


def all_weapons():
    if "weapons" in _cache and time.time() - _cache["weapons"][0] < 3600:
        return _cache["weapons"][1]
    out, page = [], 1
    while True:
        d = api_post("/v1/weapon/list", {"page": page, "size": 100, "weapon_cat_ids": [], "weapon_levels": []})
        out += d.get("list") or []
        if not d.get("list") or len(out) >= d.get("total", 0):
            break
        page += 1
    _cache["weapons"] = (time.time(), out)
    return out


def weapon_list():
    return [{"id": w["id"], "name": w["name"], "icon": w.get("icon"), "rarity": w.get("weapon_level"),
             "cat": w.get("weapon_cat_id"), "max_level": w.get("max_level", 90)} for w in all_weapons()]


def _talents(char):
    """일반공격·스킬·폭발 3개 (max_level 10). 계산기에는 group_id 를 보내야 한다."""
    return [s for s in char.get("skill_list") or [] if s.get("max_level", 1) > 1][:3]


def character_list():
    login = load_login()
    owned = {}
    if login:
        try:
            owned = {c["id"]: c for c in owned_characters(login)}
        except CalcError:
            owned = {}
    res = []
    for c in all_characters():
        if c.get("max_level", 90) < 90 and c["id"] not in owned:
            continue  # 별인형 같은 특수 캐릭터 제외
        o = owned.get(c["id"])
        cur = {s["group_id"]: s.get("level_current", 1) for s in (o or {}).get("skill_list") or []}
        res.append({
            "id": c["id"], "name": c["name"], "icon": c.get("icon"), "rarity": c.get("avatar_level"),
            "element": c.get("element_attr_id"), "element_name": ELEMENTS.get(c.get("element_attr_id"), ""),
            "owned": bool(o), "level": (o or {}).get("level_current", 1), "weapon_cat": c.get("weapon_cat_id"),
            "weapon": ({"id": o["weapon"]["id"], "name": o["weapon"].get("name"), "icon": o["weapon"].get("icon"),
                        "level": o["weapon"].get("level_current", 1), "rarity": o["weapon"].get("weapon_level")}
                       if o and o.get("weapon") else None),
            "talents": [{"group_id": s["group_id"], "name": s["name"], "icon": s.get("icon"),
                         "current": max(1, cur.get(s["group_id"], 1))} for s in _talents(c)],
        })
    return res


# ================================================================ 결과 정리
CAT_NAMES = {"gem": "원소 보석", "common": "일반 몹 재료", "boss": "보스 재료", "specialty": "지역 특산물",
             "book": "특성 책", "weekly": "주간 보스 재료", "exp": "경험치 책", "mora": "모라", "crown": "지식의 왕관",
             "wbook": "무기 돌파 재료", "elite": "정예 몹 재료", "ore": "무기 강화 광석"}
CAT_ORDER = ["gem", "boss", "specialty", "common", "book", "weekly", "crown", "wbook", "elite", "exp", "ore", "mora"]


def _classify(groups, part):
    """overall_material_consume 의 묶음을 종류별로 나눈다."""
    out = []
    for g in groups or []:
        items = g.get("consume") or []
        if not items:
            continue
        src, ids = g.get("material_source"), [i["id"] for i in items]
        if part == "weapon":
            if 202 in ids:
                cat = "mora"
            elif src == "MT_DUNGEON" and len(items) == 1:
                cat = "ore"
            elif src == "MT_DUNGEON":
                cat = "wbook"
            elif src == "MT_MONSTER" and min(i.get("level", 1) for i in items) >= 2:
                cat = "elite"
            else:
                cat = "common"
            out.append((cat, items))
            continue
        if 202 in ids:
            cat = "mora"
        elif 104319 in ids:
            cat = "crown"
        elif src == "MT_SPECIAL":
            cat = "exp"
        elif src == "MT_WORLD":
            cat = "specialty"
        elif src == "MT_DUNGEON":
            cat = "book"
        elif src == "MT_WEEKLY_DUNGEON":
            cat = "weekly"
        elif src == "MT_MONSTER" and len(items) == 1:
            cat = "boss"
        elif src == "MT_MONSTER" and len(items) == 4 and part == "avatar":
            cat = "gem"
        else:
            cat = "common"
        out.append((cat, items))
    return out


def _rows(data):
    """계산 결과 → 재료 행 목록 (필요, 부족, 보유 추정)."""
    avail = {m["id"]: m.get("num", 0) for m in data.get("available_material") or []}
    cats = {}
    omc = data.get("overall_material_consume") or {}
    for part, key in (("avatar", "avatar_consume"), ("skill", "avatar_skill_consume"), ("weapon", "weapon_consume")):
        for cat, items in _classify(omc.get(key), part):
            for i in items:
                cats.setdefault(i["id"], cat)
    rows = []
    for m in data.get("overall_consume") or []:
        need, lack = m.get("num", 0), m.get("lack_num", 0)
        have = need - lack if lack > 0 else need + avail.get(m["id"], 0)
        # 부족하지 않고 '남는 개수'도 없으면 실제 보유 수는 모르고 '필요량 이상'만 안다
        have_min = lack == 0 and m["id"] not in avail
        rows.append({"id": m["id"], "name": m["name"], "icon": m.get("icon"), "level": m.get("level", 1),
                     "cat": cats.get(m["id"], "common"), "need": need, "lack": lack, "have": have,
                     "have_min": have_min})
    order = {c: i for i, c in enumerate(CAT_ORDER)}
    rows.sort(key=lambda r: (order.get(r["cat"], 99), r["id"]))
    return rows


def _item(char_id, element, lv_from, lv_to, talents, weapon=None):
    it = {"avatar_id": char_id, "avatar_level_current": lv_from, "avatar_level_target": lv_to,
          "element_attr_id": element,
          "skill_list": [{"id": t["group_id"], "level_current": t["from"], "level_target": t["to"]}
                         for t in talents if t["to"] > t["from"]]}
    if weapon and int(weapon.get("to", 0)) > int(weapon.get("from", 0)):
        it["weapon"] = {"id": int(weapon["id"]), "level_current": int(weapon["from"]), "level_target": int(weapon["to"])}
    return it


def _witem(weapon_id, lv_from, lv_to):
    """무기만 계산 (캐릭터 없이)."""
    return {"weapon": {"id": int(weapon_id), "level_current": lv_from, "level_target": lv_to}}


def compute_released(plans):
    """plans: [{id, element, level_from, level_to, talents:[{group_id, from, to}], weapon?:{id, from, to}}] (최대 8명)"""
    login = load_login()
    if not plans:
        raise CalcError("캐릭터를 골라 주세요")
    items = [_item(p["id"], p["element"], int(p["level_from"]), int(p["level_to"]), p.get("talents") or [],
                   p.get("weapon")) for p in plans[:8]]
    data = api_post("/v3/batch_compute", {"items": items}, login, with_user=bool(login))
    return {"has_user_info": bool(data.get("has_user_info")), "rows": _rows(data), "cat_names": CAT_NAMES}


# ================================================================ 재료 카탈로그 (출시 예정 캐릭터용)
catalog_state = {"state": "idle", "done": 0, "total": 0}
_catalog_lock = threading.Lock()


def load_catalog():
    try:
        with open(CATALOG_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"chars": {}, "families": {}}


def build_catalog_async():
    with _catalog_lock:
        if catalog_state["state"] == "building":
            return
        catalog_state.update(state="building")
    threading.Thread(target=_build_catalog, daemon=True).start()


def _build_catalog():
    """출시 캐릭터마다 1→90, 특성 1→10 을 (로그인 없이) 계산해 재료 종류를 모은다. 이미 아는 캐릭터는 건너뛴다."""
    try:
        cat = load_catalog()
        chars = [c for c in all_characters() if c.get("max_level", 90) >= 90]
        todo = [c for c in chars if str(c["id"]) not in cat["chars"]]
        weapons = [w for w in all_weapons() if w.get("weapon_level", 0) >= 4 and w.get("max_level", 90) >= 90]
        cat.setdefault("weapons", {})
        wtodo = [w for w in weapons if str(w["id"]) not in cat["weapons"]]
        catalog_state.update(done=len(chars) - len(todo) + len(weapons) - len(wtodo), total=len(chars) + len(weapons))
        for c in todo:
            talents = [{"group_id": s["group_id"], "from": 1, "to": 10} for s in _talents(c)]
            try:
                data = api_post("/v3/batch_compute", {"items": [_item(c["id"], c["element_attr_id"], 1, 90, talents)]})
            except Exception:
                time.sleep(2)
                continue
            fam = {}
            omc = data.get("overall_material_consume") or {}
            for part, key in (("avatar", "avatar_consume"), ("skill", "avatar_skill_consume")):
                for kind, items in _classify(omc.get(key), part):
                    if kind in ("mora", "exp", "crown"):
                        continue
                    fid = "%s:%d" % (kind, min(i["id"] for i in items))
                    fam[kind] = fid
                    cat["families"].setdefault(fid, {
                        "cat": kind, "items": [{"id": i["id"], "name": i["name"], "icon": i.get("icon"),
                                                "level": i.get("level", 1)} for i in sorted(items, key=lambda x: x["id"])]})
            cat["chars"][str(c["id"])] = {"name": c["name"], "element": c["element_attr_id"],
                                         "rarity": c.get("avatar_level"), "families": fam,
                                         "talents": [t["group_id"] for t in talents]}
            catalog_state["done"] += 1
            if catalog_state["done"] % 10 == 0:
                _save_catalog(cat)
            time.sleep(0.4)
        for w in wtodo:  # 무기: 1→90 을 무기만 계산
            try:
                data = api_post("/v3/batch_compute", {"items": [_witem(w["id"], 1, 90)]})
            except Exception:
                time.sleep(2)
                continue
            fam = {}
            for kind, items in _classify((data.get("overall_material_consume") or {}).get("weapon_consume"), "weapon"):
                if kind in ("mora", "ore"):
                    continue
                fid = "%s:%d" % (kind, min(i["id"] for i in items))
                fam[kind] = fid
                cat["families"].setdefault(fid, {
                    "cat": kind, "items": [{"id": i["id"], "name": i["name"], "icon": i.get("icon"),
                                            "level": i.get("level", 1)} for i in sorted(items, key=lambda x: x["id"])]})
            cat["weapons"][str(w["id"])] = {"name": w["name"], "rarity": w.get("weapon_level"), "families": fam}
            catalog_state["done"] += 1
            if catalog_state["done"] % 10 == 0:
                _save_catalog(cat)
            time.sleep(0.4)
        _save_catalog(cat)
        catalog_state.update(state="ready")
    except Exception as ex:
        catalog_state.update(state="error", message=str(ex)[:200])


def _save_catalog(cat):
    tmp = CATALOG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cat, f, ensure_ascii=False)
    os.replace(tmp, CATALOG_FILE)


def families():
    """종류별 재료 목록 (출시 예정 캐릭터 입력 화면용)."""
    cat = load_catalog()
    users = {}
    for cid, c in cat["chars"].items():
        for kind, fid in c["families"].items():
            users.setdefault(fid, []).append(c["name"])
    wusers = {}
    for wid, w in (cat.get("weapons") or {}).items():
        for kind, fid in w["families"].items():
            (wusers if kind == "common" else users).setdefault(fid, []).append(w["name"])
    for fid, names in wusers.items():  # 일반 몹 재료는 캐릭터 이름을 앞에, 무기만 쓰는 묶음은 무기 이름
        users.setdefault(fid, []).extend(names)
    out = {}
    for fid, f in cat["families"].items():
        top = max(f["items"], key=lambda i: i["level"])
        out.setdefault(f["cat"], []).append({"fid": fid, "name": top["name"], "icon": top.get("icon"),
                                             "users": users.get(fid, [])[:6]})
    for k in out:
        out[k].sort(key=lambda x: x["name"])
    return {"families": out, "cat_names": CAT_NAMES, "elements": ELEMENTS, "state": catalog_state}


def compute_upcoming(plan):
    """
    plan: {name, rarity, element, level_from, level_to, talent_from:[3], talent_to:[3],
           families: {gem?, boss, specialty, common, book, weekly}  (값이 "new" 면 새 재료 = 보유 0)}
    같은 재료를 쓰는 출시 캐릭터(대리)로 공식 계산기에 묻고, 그 재료 행만 가져온다.
    """
    login = load_login()
    cat = load_catalog()
    if not cat["chars"]:
        raise CalcError("재료 목록을 아직 만들고 있습니다. 잠시 후 다시 해 주세요")
    rarity, element = int(plan.get("rarity", 5)), int(plan["element"])
    lv_from, lv_to = int(plan.get("level_from", 1)), int(plan.get("level_to", 90))
    tf = [int(x) for x in plan.get("talent_from", [1, 1, 1])]
    tt = [int(x) for x in plan.get("talent_to", [10, 10, 10])]
    want = dict(plan.get("families") or {})
    # 원소 보석은 원소로 정해진다
    gem_fid = next((c["families"].get("gem") for c in cat["chars"].values()
                    if c["element"] == element and c["families"].get("gem")), None)
    want["gem"] = gem_fid or "new"

    def proxies_for(kind, fid):
        cands = [(cid, c) for cid, c in cat["chars"].items()
                 if (fid == "new" or c["families"].get(kind) == fid)]
        cands.sort(key=lambda x: (x[1]["rarity"] != rarity, x[1]["name"]))  # 같은 성급 먼저
        return cands

    def run(cid, c):
        talents = [{"group_id": g, "from": tf[i], "to": tt[i]} for i, g in enumerate(c["talents"][:3])]
        data = api_post("/v3/batch_compute", {"items": [_item(int(cid), c["element"], lv_from, lv_to, talents)]},
                        login, with_user=bool(login))
        return _rows(data), bool(data.get("has_user_info"))

    rows, used, has_user = [], {}, bool(login)
    cache = {}
    for kind in ["gem", "boss", "specialty", "common", "book", "weekly", "base"]:
        fid = want.get(kind, "new") if kind != "base" else "new"
        got = None
        for cid, c in proxies_for(kind if kind != "base" else "gem", fid if kind != "base" else
                                  (gem_fid or "new"))[:4]:
            try:
                if cid not in cache:
                    cache[cid] = run(cid, c)
                got = (cid, c, cache[cid][0])
                has_user = has_user and cache[cid][1]
                break
            except CalcError:
                continue
        if not got:
            raise CalcError("%s 계산에 실패했습니다" % CAT_NAMES.get(kind, kind))
        cid, c, prow = got
        if kind == "base":
            sel = [r for r in prow if r["cat"] in ("exp", "mora", "crown")]
        else:
            sel = [dict(r) for r in prow if r["cat"] == kind]
            if fid == "new":
                for r in sel:  # 새 재료: 이름 대신 '새 ○○', 보유 0
                    r.update(name="새 " + CAT_NAMES[kind] + (" (%d단계)" % r["level"] if len(sel) > 1 else ""),
                             icon=None, have=0, lack=r["need"], id="new-%s-%d" % (kind, r["level"]))
        used[kind] = c["name"] if fid != "new" else None
        # 일반 몹 재료는 레벨업·특성 양쪽에서 같은 묶음 → 이미 넣었으면 건너뜀
        have_ids = {r["id"] for r in rows}
        rows += [r for r in sel if r["id"] not in have_ids]
    if plan.get("weapon"):
        wrows, wused = _upcoming_weapon(plan["weapon"], cat, login)
        used.update(wused)
        rows = _merge_rows(rows, wrows)
    order = {c: i for i, c in enumerate(CAT_ORDER)}
    rows.sort(key=lambda r: (order.get(r["cat"], 99), str(r["id"])))
    return {"has_user_info": has_user, "rows": rows, "proxies": used, "cat_names": CAT_NAMES}


def _merge_rows(a, b):
    """같은 재료(예: 캐릭터·무기가 같은 일반 몹 재료)는 필요량을 더하고 부족을 다시 계산."""
    out = {r["id"]: dict(r) for r in a}
    for r in b:
        if r["id"] in out:
            m = out[r["id"]]
            m["need"] += r["need"]
            exact = [x["have"] for x in (m, r) if not x.get("have_min")]
            if exact:
                m["have"], m["have_min"] = exact[0], False
            else:
                m["have"], m["have_min"] = max(m["have"], r["have"]), True
            # 보유 수를 정확히 모르는데 합친 필요량이 더 크면 부족 여부를 알 수 없음(None)
            m["lack"] = max(0, m["need"] - m["have"]) if not m["have_min"] or m["need"] <= m["have"] else None
        else:
            out[r["id"]] = dict(r)
    return list(out.values())


def _upcoming_weapon(w, cat, login):
    """
    w: {rarity, level_from, level_to, families:{wbook, elite, common}}
    필요 개수는 같은 성급 아무 무기로, 보유 개수는 그 재료를 쓰는 무기로 물어서 단계별로 맞춘다.
    """
    wr, lf, lt = int(w.get("rarity", 5)), int(w.get("level_from", 1)), int(w.get("level_to", 90))
    if lt <= lf:
        return [], {}
    weps = cat.get("weapons") or {}
    if not weps:
        raise CalcError("무기 재료 목록을 아직 만들고 있습니다. 잠시 후 다시 해 주세요")
    cache = {}

    def run(wid):
        if wid not in cache:
            data = api_post("/v3/batch_compute", {"items": [_witem(int(wid), lf, lt)]}, login, with_user=bool(login))
            cache[wid] = _rows(data)
        return cache[wid]

    def first_ok(cands):
        for wid, info in cands[:4]:
            try:
                return wid, info, run(wid)
            except CalcError:
                continue
        raise CalcError("전용 무기 계산에 실패했습니다")

    same = sorted([(k, v) for k, v in weps.items() if v.get("rarity") == wr], key=lambda x: x[1]["name"])
    if not same:
        raise CalcError("%d성 무기 정보가 없습니다" % wr)
    _, _, base = first_ok(same)  # 필요 개수 기준
    rows, used = [], {}
    for kind in ("wbook", "elite", "common"):
        need_rows = sorted([r for r in base if r["cat"] == kind], key=lambda r: r["level"])
        fid = (w.get("families") or {}).get(kind, "new")
        if fid == "new":
            for r in need_rows:
                rows.append(dict(r, id="new-w%s-%d" % (kind, r["level"]), icon=None, have=0, lack=r["need"],
                                 name="새 " + CAT_NAMES[kind] + " (%d단계)" % r["level"]))
            used["w_" + kind] = None
            continue
        cands = sorted([(k, v) for k, v in weps.items() if v["families"].get(kind) == fid],
                       key=lambda x: (x[1].get("rarity") != wr, x[1]["name"]))
        wid, info, prow = first_ok(cands)
        fam_rows = sorted([r for r in prow if r["cat"] == kind], key=lambda r: r["level"])
        used["w_" + kind] = info["name"]
        # 단계 수가 같으면 단계별로 짝지음 (낮은 단계부터)
        for i, nr in enumerate(need_rows):
            fr = fam_rows[i] if i < len(fam_rows) else None
            have = fr["have"] if fr else 0
            hmin = bool(fr and fr.get("have_min"))
            rows.append({"id": fr["id"] if fr else "new-w%s-%d" % (kind, nr["level"]),
                         "name": fr["name"] if fr else nr["name"], "icon": fr["icon"] if fr else None,
                         "level": nr["level"], "cat": kind, "need": nr["need"], "have": have, "have_min": hmin,
                         "lack": (max(0, nr["need"] - have) if not hmin or nr["need"] <= have else None)})
    rows += [dict(r) for r in base if r["cat"] in ("ore", "mora")]
    return rows, used


# ================================================================ 출시 예정 목록 (genshin-builds.com)
GB_URL = "https://genshin-builds.com/ko/%s"
GB_ELEMENTS = {"pyro": 1, "anemo": 2, "geo": 3, "dendro": 4, "electro": 5, "hydro": 6, "cryo": 7}
_gb_cache = {}


def _astro_decode(v):
    """Astro 페이지에 들어 있는 [형식, 값] 직렬화를 보통 JSON 으로 푼다."""
    if isinstance(v, list) and len(v) == 2 and isinstance(v[0], int):
        t, x = v
        if t == 0:
            return {k: _astro_decode(y) for k, y in x.items()} if isinstance(x, dict) else x
        if t == 1:
            return [_astro_decode(y) for y in x]
        return x
    if isinstance(v, dict):
        return {k: _astro_decode(y) for k, y in v.items()}
    return v


def _gb_list(kind):
    import html as _html
    import re as _re
    if kind in _gb_cache and time.time() - _gb_cache[kind][0] < 6 * 3600:
        return _gb_cache[kind][1]
    req = urllib.request.Request(GB_URL % kind, headers={"User-Agent": UA, "Accept-Language": "ko-KR"})
    with urllib.request.urlopen(req, timeout=30) as r:
        page = r.read().decode("utf-8", "replace")
    props = [_html.unescape(m) for m in _re.findall(r'props="([^"]+)"', page)]
    data = None
    for p in sorted(props, key=len, reverse=True):
        try:
            d = _astro_decode(json.loads(p))
        except ValueError:
            continue
        if isinstance(d, dict) and isinstance(d.get(kind), list):
            data = d[kind]
            break
    if data is None:
        raise CalcError("genshin-builds.com 페이지 구조가 바뀌어 %s 목록을 읽지 못했습니다" % kind)
    _gb_cache[kind] = (time.time(), data)
    return data


def _item_to_fid(cat):
    m = {}
    for fid, f in cat["families"].items():
        for it in f["items"]:
            m[it["id"]] = fid
    return m


def _pick(kind, ids, names, id2fid):
    """그 종류로 쓰이는 재료 id 들 → 카탈로그 묶음(fid). 없으면 'new' 와 사이트 이름."""
    for i in ids:
        fid = id2fid.get(i)
        if fid and fid.startswith(kind + ":"):
            return fid, None
    return "new", (names[-1] if names else None)


def upcoming_from_site():
    cat = load_catalog()
    if not cat["chars"]:
        raise CalcError("재료 목록을 아직 만들고 있습니다. 잠시 후 다시 해 주세요")
    id2fid = _item_to_fid(cat)
    chars, weapons = [], []

    for c in _gb_list("characters"):
        if not c.get("upcoming"):
            continue
        slots = {"gem": [], "boss": [], "specialty": [], "common": [], "book": [], "weekly": []}
        names = {k: [] for k in slots}
        for a in c.get("ascension") or []:
            for slot, kind in (("mat1", "gem"), ("mat2", "boss"), ("mat3", "specialty"), ("mat4", "common")):
                m = a.get(slot)
                if isinstance(m, dict) and m.get("_id"):
                    slots[kind].append(m["_id"]); names[kind].append(m.get("name"))
        common_ids = set(slots["common"])
        for t in c.get("talent_materials") or []:
            for m in t.get("items") or []:
                i = m.get("_id")
                if not i or i == 104319 or i in common_ids or i == 202:
                    continue
                kind = "weekly" if m.get("rarity") == 5 else "book"
                slots[kind].append(i); names[kind].append(m.get("name"))
        fams, new_names = {}, {}
        for kind in ("boss", "specialty", "common", "book", "weekly"):
            fams[kind], nn = _pick(kind, slots[kind], names[kind], id2fid)
            if nn:
                new_names[kind] = nn
        wt = c.get("weapon_type") or {}
        el = c.get("element") or {}
        chars.append({"key": c.get("id"), "name": c.get("name"), "game_id": c.get("_id"), "rarity": c.get("rarity"),
                      "element": GB_ELEMENTS.get(el.get("id")), "element_name": ELEMENTS.get(GB_ELEMENTS.get(el.get("id")), ""),
                      "weapon_type": wt.get("id"), "release": c.get("release"), "families": fams, "new_names": new_names})

    for w in _gb_list("weapons"):
        if not w.get("upcoming"):
            continue
        slots = [[], [], []]
        names = [[], [], []]
        for a in w.get("ascensions") or []:
            for i, m in enumerate((a.get("materials") or [])[:3]):
                if m.get("_id"):
                    slots[i].append(m["_id"]); names[i].append(m.get("name"))
        fams, new_names = {}, {}
        for i, kind in enumerate(("wbook", "elite", "common")):
            fams[kind], nn = _pick(kind, slots[i], names[i], id2fid)
            if nn:
                new_names[kind] = nn
        wt = w.get("type") or {}
        weapons.append({"key": w.get("id"), "name": w.get("name"), "game_id": w.get("_id"), "rarity": w.get("rarity"),
                        "weapon_type": wt.get("id") if isinstance(wt, dict) else wt, "families": fams, "new_names": new_names})

    # 같은 무기 종류의 5성 출시 예정 무기를 전무 후보로 짝지음
    for c in chars:
        sig = next((w for w in weapons if w["weapon_type"] == c["weapon_type"] and w["rarity"] == 5), None)
        c["signature"] = sig["key"] if sig else None
    return {"characters": chars, "weapons": weapons, "source": "https://genshin-builds.com/ko/characters"}
