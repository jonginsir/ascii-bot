"""
아스키 릴스 텔레그램 승인 봇 — out/ 의 새 릴스를 형 텔레그램으로 보내고,
[승인]을 누르면 아스키 인스타 계정에 릴스로 올린 뒤 링크를 다시 보낸다.
(신뚱 gugak-auto 의 approve_bot 과 같은 방식, 봇·토큰은 따로)

나눠서 돈다 (12-07 형 결정: PC를 꺼도 승인·게시는 되게)
  PC     send : out/ 새 릴스 → 영상·표지를 공개 주소(gugak-media/ascii/)에 올리고
                게시 기록(posts/이름.json)을 저장소 jonginsir/ascii-bot 에 쓴 뒤 텔레그램으로 보냄
  클라우드 poll : ascii-bot 저장소의 GitHub Actions 가 5분마다 버튼을 확인 → 승인이면 게시·링크 보고

필요한 값 (PC: ascii-art-insta/ascii.env, 클라우드: 저장소 Secrets)
  TELEGRAM_BOT_TOKEN=...   # 아스키 전용 봇 (BotFather)
  TELEGRAM_CHAT_ID=...     # 형 채팅 id (whoami 로 확인)
  IG_ACCESS_TOKEN=...      # 아스키 인스타 계정만 보는 메타 토큰
  IG_USERNAME=ascii.k.dev  # 이 계정이 아니면 올리지 않음
  MEDIA_TOKEN=...          # PC만: GitHub 토큰 (gugak-media 영상, ascii-bot 기록)

사용법
  python tools/approve_bot.py whoami   # 봇에게 아무 말이나 보낸 뒤 → 채팅 id 출력 (클라우드 poll 과 겹치니 잠깐만)
  python tools/approve_bot.py ping     # 형에게 테스트 메시지 1통
  python tools/approve_bot.py check    # 인스타 토큰이 어느 계정을 보는지 확인
  python tools/approve_bot.py send     # PC: out/ 의 아직 안 보낸 릴스를 보내기 (작업 스케줄러가 10분마다)
  python approve_bot.py poll <폴더>    # 클라우드: 버튼 확인·게시, <폴더>의 posts/·state.json 갱신
  python approve_bot.py stats <폴더>   # 클라우드 매일 21시: 팔로워·좋아요·댓글 → <폴더>/stats.csv + 텔레그램 한 줄

안전장치
  - TELEGRAM_CHAT_ID 가 아닌 곳에서 누른 버튼은 무시한다.
  - 같은 릴스는 두 번 올라가지 않는다(PC state.json + 저장소 posts/).
  - reel.mp4·cover.png·caption.txt 가 모두 있고 영상이 1MB 이상일 때만 보낸다(만드는 중인 것 제외).
"""
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "out")
ENV_PATH = os.path.join(HERE, "ascii.env")
STATE = os.path.join(HERE, "state.json")
FB = "https://graph.facebook.com/v26.0"
TAG = "[아스키]"
MIN_VIDEO = 1_000_000
BOT_REPO = "jonginsir/ascii-bot"  # 게시 기록·클라우드 승인 확인 (공개 저장소, 토큰은 Secrets)
KEYS = ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "IG_ACCESS_TOKEN", "IG_USERNAME", "MEDIA_TOKEN")

urlopen = urllib.request.urlopen  # 테스트에서 바꿔 끼운다


def _urlopen(req, timeout=60, tries=3):
    """연결 단계 끊김(Connection reset 등)만 다시 시도 — 응답을 받은 HTTP 오류는 그대로 올린다."""
    for i in range(tries):
        try:
            return urlopen(req, timeout=timeout)
        except urllib.error.HTTPError:
            raise
        except urllib.error.URLError:
            if i == tries - 1:
                raise
            time.sleep(3)


def load_env(path=ENV_PATH):
    env = {}
    if not os.path.exists(path):  # 클라우드: Secrets 가 환경변수로 들어온다
        return {k: os.environ[k] for k in KEYS if os.environ.get(k)}
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip().upper()] = v.strip().strip('"').strip("'")
    return env


def load_state():
    if os.path.exists(STATE):
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    return {"offset": 0, "posts": {}}


def save_state(st):
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE)


# ---------- 텔레그램 ----------
def _multipart(fields, files):
    b = uuid.uuid4().hex
    out = bytearray()
    for k, v in fields.items():
        out += f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    for k, (fname, data, ctype) in files.items():
        out += (f'--{b}\r\nContent-Disposition: form-data; name="{k}"; filename="{fname}"\r\n'
                f"Content-Type: {ctype}\r\n\r\n").encode() + data + b"\r\n"
    out += f"--{b}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={b}"


def tg(env, method, params=None, files=None, timeout=60):
    token = env.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN 이 ascii.env 에 없음")
    params = {k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
              for k, v in (params or {}).items()}
    if files:
        data, ctype = _multipart(params, files)
    else:
        data, ctype = json.dumps(params, ensure_ascii=False).encode(), "application/json"
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}", data=data,
                                 headers={"Content-Type": ctype})
    try:
        with _urlopen(req, timeout=timeout) as r:
            body = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode())
        except Exception:
            body = {"description": f"HTTP {e.code}"}
    if not body.get("ok"):  # 토큰이 섞이지 않게 설명만
        raise RuntimeError(f"텔레그램 {method} 실패: {body.get('description')}")
    return body["result"]


def say(env, text, **extra):
    return tg(env, "sendMessage", dict(chat_id=env["TELEGRAM_CHAT_ID"], text=text[:4000], **extra))


# ---------- 메타(인스타) ----------
def fb(method, path, params):
    data = urllib.parse.urlencode(params).encode()
    url = f"{FB}/{path}"
    req = urllib.request.Request(url + "?" + data.decode()) if method == "GET" else \
        urllib.request.Request(url, data=data, method="POST")
    try:
        with _urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode()).get("error", {}).get("message")
        except Exception:
            msg = f"HTTP {e.code}"
        raise RuntimeError(f"인스타 {path.split('/')[-1]} 실패: {msg}")


def ig_account(env):
    tok = env["IG_ACCESS_TOKEN"]
    want = env.get("IG_USERNAME")
    if not want:  # 신뚱과 같은 토큰을 쓰므로 이름 없이는 절대 올리지 않는다
        raise RuntimeError("ascii.env 에 IG_USERNAME(아스키 계정 아이디)이 없음")
    ids = [a["id"] for a in fb("GET", "me/assigned_instagram_accounts", {"access_token": tok}).get("data", [])]
    names = {i: fb("GET", i, {"fields": "username", "access_token": tok}).get("username") for i in ids}
    for i, n in names.items():
        if n and n.lower() == want.strip().lstrip("@").lower():  # 인스타 아이디는 대소문자 구분 없음
            return i, n
    raise RuntimeError(f"토큰이 보는 계정 {sorted(names.values())} 중에 {want} 이 없음")


def post_reel(env, video_url, cover_url, caption, tries=60, delay=5):
    tok = env["IG_ACCESS_TOKEN"]
    ig, _ = ig_account(env)
    c = fb("POST", f"{ig}/media", {"media_type": "REELS", "video_url": video_url, "cover_url": cover_url,
                                   "caption": caption, "share_to_feed": "true", "access_token": tok})
    for _ in range(tries):  # 영상 처리는 수십 초~몇 분
        s = fb("GET", c["id"], {"fields": "status_code", "access_token": tok}).get("status_code")
        if s == "FINISHED":
            break
        if s in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"인스타가 영상을 거절함(상태 {s})")
        time.sleep(delay)
    else:
        raise RuntimeError("인스타 영상 처리가 시간 안에 끝나지 않음")
    p = fb("POST", f"{ig}/media_publish", {"creation_id": c["id"], "access_token": tok})
    return fb("GET", p["id"], {"fields": "permalink", "access_token": tok}).get("permalink")


# ---------- 공개 주소 (인스타는 공개 URL 의 영상만 받는다) ----------
def host(env, local, repo_path, tries=48):
    token = env.get("MEDIA_TOKEN") or env.get("GITHUB_TOKEN") or env.get("GH_TOKEN")
    if not token:
        raise RuntimeError("MEDIA_TOKEN 이 ascii.env 에 없음")
    repo = env.get("GITHUB_REPO", "jonginsir/gugak-media")
    owner, name = repo.split("/")
    with open(local, "rb") as f:
        body = json.dumps({"message": f"ascii {repo_path}", "content": base64.b64encode(f.read()).decode()}).encode()
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/contents/{repo_path}", data=body,
                                 method="PUT", headers={"Authorization": f"Bearer {token}",
                                                        "Accept": "application/vnd.github+json",
                                                        "User-Agent": "ascii-art-insta"})
    try:
        with _urlopen(req, timeout=120):
            pass
    except urllib.error.HTTPError as e:
        if e.code not in (422, 502, 504):  # 422=이미 있음, 502/504=큰 파일은 응답만 늦는 일이 있음
            raise RuntimeError(f"GitHub 업로드 실패 HTTP {e.code}")
    public = f"https://{owner}.github.io/{name}/{repo_path}"
    for _ in range(tries):  # Pages 반영까지 보통 30초~2분
        try:
            with _urlopen(urllib.request.Request(public, method="HEAD"), timeout=15) as r:
                if r.status == 200:
                    return public
        except Exception:
            pass
        time.sleep(5)
    raise RuntimeError(f"공개 주소가 열리지 않음: {public}")


def put_record(env, name, rec):
    """게시 기록을 ascii-bot 저장소 posts/이름.json 에 쓴다 (클라우드 poll 이 읽음)."""
    token = env.get("MEDIA_TOKEN")
    if not token:
        raise RuntimeError("MEDIA_TOKEN 이 ascii.env 에 없음")
    url = f"https://api.github.com/repos/{BOT_REPO}/contents/posts/{name}.json"
    head = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "User-Agent": "ascii-art-insta"}
    body = {"message": f"보냄 {name}",
            "content": base64.b64encode(json.dumps(rec, ensure_ascii=False, indent=1).encode()).decode()}
    try:  # 다시 보내는 경우 덮어쓰려면 sha 가 필요
        with _urlopen(urllib.request.Request(url, headers=head), timeout=30) as r:
            body["sha"] = json.loads(r.read().decode())["sha"]
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise RuntimeError(f"ascii-bot 기록 읽기 실패 HTTP {e.code}")
    try:
        with _urlopen(urllib.request.Request(url, data=json.dumps(body).encode(), method="PUT", headers=head),
                     timeout=60):
            pass
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"ascii-bot 기록 쓰기 실패 HTTP {e.code}")


# ---------- 게시물 ----------
def ready_posts():
    """out/NNN_이름/ 중 보낼 준비가 된 것."""
    names = []
    for n in sorted(os.listdir(OUT)) if os.path.isdir(OUT) else []:
        d = os.path.join(OUT, n)
        if not os.path.isdir(d):
            continue
        need = [os.path.join(d, f) for f in ("reel.mp4", "cover.png", "caption.txt")]
        if all(os.path.exists(p) for p in need) and os.path.getsize(need[0]) >= MIN_VIDEO:
            names.append(n)
    return names


def caption_of(name):
    with open(os.path.join(OUT, name, "caption.txt"), encoding="utf-8") as f:
        return f.read().strip()


def buttons(name):
    return {"inline_keyboard": [[{"text": "✅ 승인 — 인스타에 올리기", "callback_data": f"ok:{name}"[:64]},
                                 {"text": "⏸ 보류", "callback_data": f"no:{name}"[:64]}]]}


def send_new(env, st):
    sent = 0
    for name in ready_posts():
        if name in st["posts"]:
            continue
        d = os.path.join(OUT, name)
        cap = caption_of(name)
        stamp = time.strftime("%Y%m%d%H%M")  # 승인은 클라우드에서 하므로 공개 주소를 먼저 만든다
        video = host(env, os.path.join(d, "reel.mp4"), f"ascii/{name}-{stamp}/reel.mp4")
        cover = host(env, os.path.join(d, "cover.png"), f"ascii/{name}-{stamp}/cover.png")
        put_record(env, name, {"name": name, "status": "sent", "sent_at": time.strftime("%Y-%m-%d %H:%M"),
                               "video_url": video, "cover_url": cover, "caption": cap})
        with open(os.path.join(d, "reel.mp4"), "rb") as f:
            tg(env, "sendVideo", {"chat_id": env["TELEGRAM_CHAT_ID"], "caption": f"{TAG} 새 릴스 {name}",
                                  "supports_streaming": "true"}, files={"video": ("reel.mp4", f.read(), "video/mp4")},
               timeout=300)
        with open(os.path.join(d, "cover.png"), "rb") as f:
            tg(env, "sendPhoto", {"chat_id": env["TELEGRAM_CHAT_ID"], "caption": f"{TAG} 표지"},
               files={"photo": ("cover.png", f.read(), "image/png")}, timeout=120)
        say(env, f"{TAG} {name}\n\n【인스타 캡션】\n{cap}\n\n올릴까요?", reply_markup=buttons(name))
        st["posts"][name] = {"status": "sent", "sent_at": time.strftime("%Y-%m-%d %H:%M")}
        save_state(st)
        sent += 1
    return sent


def _read(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def _write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def handle(env, root, upd):
    """클라우드: 버튼 하나 처리. 기록은 root/posts/이름.json."""
    q = upd.get("callback_query")
    if not q:
        return
    chat = str(q.get("message", {}).get("chat", {}).get("id"))
    if chat != str(env["TELEGRAM_CHAT_ID"]):
        return  # 형 채팅이 아니면 무시
    act, _, name = q.get("data", "").partition(":")
    path = os.path.join(root, "posts", os.path.basename(name) + ".json")
    post = _read(path, None)
    try:
        tg(env, "answerCallbackQuery", {"callback_query_id": q["id"]})
    except Exception:
        pass  # 몇 분 지난 버튼은 응답 기한이 지나 실패한다 — 무시
    if not post:
        say(env, f"{TAG} {name}: 모르는 릴스예요.")
        return
    if post["status"] == "published":
        say(env, f"{TAG} {name}: 이미 올렸어요 → {post.get('link')}")
        return
    if act == "no":
        post["status"] = "held"
        _write(path, post)
        say(env, f"{TAG} {name}: 보류했어요. 다시 올리려면 위 메시지의 [승인]을 누르면 돼요.")
        return
    if act != "ok":
        return
    say(env, f"{TAG} {name}: 승인 확인, 올리는 중… (1~3분)")
    try:
        link = post_reel(env, post["video_url"], post["cover_url"], post["caption"])
        post.update(status="published", link=link, published_at=time.strftime("%Y-%m-%d %H:%M"))
        _write(path, post)
        say(env, f"{TAG} {name} 올렸어요 ✅\n{link}")
    except Exception as e:
        say(env, f"{TAG} {name} 올리기 실패 ❌\n{e}\n다시 [승인]을 누르면 처음부터 다시 해요.")


def poll(env, root):
    """클라우드 한 번: 쌓인 버튼을 처리하고 offset 을 root/state.json 에 남긴다."""
    spath = os.path.join(root, "state.json")
    st = _read(spath, {"offset": 0})
    ups = tg(env, "getUpdates", {"offset": st["offset"], "timeout": 0,
                                 "allowed_updates": ["callback_query", "message"]})
    for u in ups:
        st["offset"] = u["update_id"] + 1
        _write(spath, st)  # 처리 전에 남겨서, 도중에 죽어도 같은 버튼을 두 번 처리하지 않게
        handle(env, root, u)
    print("처리한 업데이트:", len(ups))


STATS_HEAD = "date,followers,follows,media,likes,comments,latest_likes,latest_comments,latest_link"


def stats(env, root, today=None):
    """클라우드 매일 밤: 팔로워·좋아요·댓글을 root/stats.csv 에 한 줄 쌓고 텔레그램으로 한 줄 보고."""
    tok = env["IG_ACCESS_TOKEN"]
    ig, _ = ig_account(env)
    me = fb("GET", ig, {"fields": "followers_count,follows_count,media_count", "access_token": tok})
    media = fb("GET", f"{ig}/media", {"fields": "permalink,like_count,comments_count", "limit": 100,
                                      "access_token": tok}).get("data", [])
    latest = media[0] if media else {}
    today = today or time.strftime("%Y-%m-%d", time.gmtime(time.time() + 9 * 3600))  # 한국 날짜
    row = [today, me.get("followers_count", 0), me.get("follows_count", 0), me.get("media_count", 0),
           sum(m.get("like_count", 0) for m in media), sum(m.get("comments_count", 0) for m in media),
           latest.get("like_count", 0), latest.get("comments_count", 0), latest.get("permalink", "")]
    path = os.path.join(root, "stats.csv")
    lines = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            lines = [l.rstrip("\n") for l in f if l.strip()][1:]
    lines = [l for l in lines if not l.startswith(today + ",")]  # 같은 날 다시 돌면 덮어쓰기
    prev = int(lines[-1].split(",")[1]) if lines else None
    lines.append(",".join(str(x) for x in row))
    with open(path, "w", encoding="utf-8") as f:
        f.write(STATS_HEAD + "\n" + "\n".join(lines) + "\n")
    diff = "" if prev is None else f" ({row[1] - prev:+d})"
    msg = (f"{TAG} {today[5:].replace('-', '/')} 팔로워 {row[1]}{diff} · 게시물 {row[3]} · "
           f"전체 ♥{row[4]} 💬{row[5]}")
    if latest:
        msg += f"\n최근 릴스 ♥{row[6]} 💬{row[7]} {row[8]}"
    say(env, msg, disable_web_page_preview=True)
    print("기록:", row[:6])


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    env = load_env()
    if cmd == "whoami":
        for u in tg(env, "getUpdates", {})[-5:]:
            m = u.get("message") or {}
            print("chat id:", m.get("chat", {}).get("id"), "|", (m.get("text") or "")[:20])
    elif cmd == "ping":
        print("OK message_id=", say(env, f"{TAG} 아스키 승인 봇 연결 확인 ✅")["message_id"])
    elif cmd == "check":
        print("인스타 계정:", ig_account(env)[1])
    elif cmd == "send":
        try:
            print("보낸 릴스:", send_new(env, load_state()))
        except Exception as e:  # 작업 스케줄러로 창 없이 도니, 실패는 텔레그램으로 알린다
            say(env, f"{TAG} 새 릴스 보내기 실패 ❌\n{e}")
            raise
    elif cmd == "poll":
        poll(env, argv[2] if len(argv) > 2 else ".")
    elif cmd == "stats":
        stats(env, argv[2] if len(argv) > 2 else ".")
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv)
