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
    return wait_public(upload(env, local, repo_path), tries)


def wait_public(public, tries=48):
    for _ in range(tries):  # Pages 반영까지 보통 30초~2분, 붐비면 더
        try:
            with _urlopen(urllib.request.Request(public, method="HEAD"), timeout=15) as r:
                if r.status == 200:
                    return public
        except Exception:
            pass
        time.sleep(5)
    raise RuntimeError(f"공개 주소가 열리지 않음(다음 실행 때 다시 기다려요, 다시 올리지는 않아요): {public}")


def upload(env, local, repo_path):
    """gugak-media 에 올리고 공개 주소를 돌려준다(열릴 때까지 기다리지는 않음)."""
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
    size = os.path.getsize(local)
    try:
        with _urlopen(req, timeout=120):
            pass
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as e:
        if getattr(e, "code", 0) not in (0, 422, 502, 504):  # 422=이미 있음, 502/504·끊김=실제로 들어갔는지 아래에서 확인
            raise RuntimeError(f"GitHub 업로드 실패 HTTP {e.code}")
    if not _landed(token, repo, repo_path, size):  # 큰 파일은 응답 없이 버려지는 일이 있음(12-08 009b 46MB)
        _git_upload(env, repo, local, repo_path)
        if not _landed(token, repo, repo_path, size, tries=12):
            raise RuntimeError(f"GitHub 업로드 실패: 올린 뒤에도 파일이 없음 {repo_path}")
    return f"https://{owner}.github.io/{name}/{repo_path}"


def _landed(token, repo, repo_path, size, tries=6):
    """저장소에 그 파일이 같은 크기로 있는지(몇 번 다시 봄)."""
    url = f"https://api.github.com/repos/{repo}/contents/{repo_path}"
    for i in range(tries):
        req = urllib.request.Request(url, method="GET", headers={"Authorization": f"Bearer {token}",
                                                                 "Accept": "application/vnd.github.object+json",
                                                                 "User-Agent": "ascii-art-insta"})
        try:
            with _urlopen(req, timeout=30) as r:
                if json.loads(r.read()).get("size") == size:
                    return True
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
        if i < tries - 1:
            time.sleep(10)
    return False


def _git_upload(env, repo, local, repo_path):
    """contents API 가 못 받은 큰 파일을 git 으로 그 파일 하나만 올린다(얕은·부분 복제)."""
    import shutil, subprocess, tempfile
    gh = r"C:\Program Files\GitHub CLI\gh.exe"
    helper = f'credential.helper=!"{gh if os.path.exists(gh) else "gh"}" auth git-credential'
    run = lambda *a, **k: subprocess.run(["git", "-c", "credential.helper=", "-c", helper, *a], check=True,
                                         capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=900,
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **k)
    tmp = tempfile.mkdtemp(prefix="ascii-up-")
    try:
        # --no-checkout 을 쓰면 색인이 비어 커밋이 나머지 파일을 모두 지움(12-08 시험에서 겪음) → 쓰지 않는다
        run("clone", "-q", "--depth", "1", "--filter=blob:none", "--sparse",
            f"https://github.com/{repo}.git", tmp)
        dst = os.path.join(tmp, *repo_path.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(local, dst)
        run("add", "--sparse", repo_path, cwd=tmp)
        changed = run("diff", "--cached", "--name-status", "HEAD", cwd=tmp).stdout.splitlines()
        if [c.split() for c in changed if c.strip()] != [["A", repo_path]]:  # 그 파일 하나 추가가 아니면 절대 올리지 않음
            raise RuntimeError(f"git 업로드 중단: 바뀐 파일이 예상과 다름 {changed[:3]}")
        run("-c", "user.name=jonginsir", "-c", "user.email=jonginsir@users.noreply.github.com",
            "commit", "-q", "-m", f"ascii {repo_path}", cwd=tmp)
        for _ in range(3):  # 그사이 다른 커밋이 끼면 받아서 다시
            try:
                run("push", "-q", "origin", "HEAD", cwd=tmp)
                return
            except subprocess.CalledProcessError:
                run("pull", "-q", "--rebase", "origin", cwd=tmp)
        raise RuntimeError("git push 3번 실패")
    except subprocess.CalledProcessError as e:
        raise RuntimeError(f"git 업로드 실패: {(e.stderr or '')[-300:]}")
    finally:
        shutil.rmtree(tmp, onerror=lambda f, q, _: (os.chmod(q, 0o666), f(q)))


_BOT_TOKEN = []


def _gh_head(env):
    """ascii-bot 저장소용. MEDIA_TOKEN 은 gugak-media 전용이라, 이 PC의 GitHub CLI 로그인 권한을 빌린다."""
    if not _BOT_TOKEN:
        import subprocess
        gh = r"C:\Program Files\GitHub CLI\gh.exe"
        r = subprocess.run([gh if os.path.exists(gh) else "gh", "auth", "token"], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0 or not r.stdout.strip():
            raise RuntimeError("GitHub CLI 로그인이 필요해요 (gh auth login)")
        _BOT_TOKEN.append(r.stdout.strip())
    return {"Authorization": f"Bearer {_BOT_TOKEN[0]}", "Accept": "application/vnd.github+json",
            "User-Agent": "ascii-art-insta"}


def gh_get_json(env, path):
    """ascii-bot 저장소의 JSON 파일(없으면 None). 디렉터리면 목록."""
    url = f"https://api.github.com/repos/{BOT_REPO}/contents/{path}"
    try:
        with _urlopen(urllib.request.Request(url, headers=_gh_head(env)), timeout=30) as r:
            d = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise RuntimeError(f"ascii-bot 읽기 실패 HTTP {e.code}")
    if isinstance(d, list):
        return d
    return json.loads(base64.b64decode(d["content"]).decode())


def wake_cloud(env):
    """PC가 켜져 있을 때 클라우드 승인 확인을 바로 깨운다 (GitHub 예약 실행이 늦거나 빠질 때 대비)."""
    req = urllib.request.Request(f"https://api.github.com/repos/{BOT_REPO}/actions/workflows/poll.yml/dispatches",
                                 data=b'{"ref":"main"}', method="POST", headers=_gh_head(env))
    with _urlopen(req, timeout=30):
        pass


def put_record(env, name, rec, folder="posts"):
    """기록을 ascii-bot 저장소 <folder>/이름.json 에 쓴다 (클라우드 poll 이 읽음)."""
    url = f"https://api.github.com/repos/{BOT_REPO}/contents/{folder}/{name}.json"
    head = _gh_head(env)
    body = {"message": f"{folder} {name}",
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
        p = st["posts"].get(name)
        if p and p.get("status") != "hosting":
            continue
        d = os.path.join(OUT, name)
        cap = caption_of(name)
        if not p:  # 승인은 클라우드에서 하므로 공개 주소를 먼저 만든다 — 한 번만 올리고 주소를 기억
            stamp = time.strftime("%Y%m%d%H%M")
            try:
                p = {"status": "hosting",
                     "video_url": upload(env, os.path.join(d, "reel.mp4"), f"ascii/{name}-{stamp}/reel.mp4"),
                     "cover_url": upload(env, os.path.join(d, "cover.png"), f"ascii/{name}-{stamp}/cover.png")}
            except Exception as e:  # 한 번만 알리고 멈춤 — 다시 하려면 state.json 에서 이 이름을 지움
                st["posts"][name] = {"status": "upload_failed", "error": str(e)[:300]}
                save_state(st)
                say(env, f"{TAG} {name} 영상 올리기 실패 ❌ (텔레그램 승인 요청은 안 보냈어요)\n{e}")
                continue
            st["posts"][name] = p
            save_state(st)
        video, cover = wait_public(p["video_url"], tries=120), wait_public(p["cover_url"], tries=60)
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
    try:
        tg(env, "answerCallbackQuery", {"callback_query_id": q["id"]})
    except Exception:
        pass  # 몇 분 지난 버튼은 응답 기한이 지나 실패한다 — 무시
    if act in ("mk", "sk", "gv"):
        gift_button(env, root, act, name)
        return
    path = os.path.join(root, "posts", os.path.basename(name) + ".json")
    post = _read(path, None)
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
    for step in (scan_comments, check_receipts, announce_renders):
        try:
            step(env, root)
        except Exception as e:  # 선물 쪽 실패가 게시 승인을 막지 않게
            print(step.__name__, "실패:", e)


# ---------- 댓글 선물: 댓글 단 사람에게 이름 나무 영상 (12-08 형 결정: 팔로우 조건 없음) ----------
# 기록: 클라우드가 gifts/<댓글id>.json, PC가 gifts/<댓글id>.render.json (서로 다른 파일 — 커밋이 안 부딪히게)
# 상태: new → asked([나무 만들기], 받기 DM 보냄) → sent([보내기]) / skipped
REPLY_DAYS = 7      # 댓글 뒤 비공개 답장 가능 기간
WINDOW_H = 24       # [받기] 누른 뒤 후속 메시지 가능 시간
NAME_MAX = 20
GIFT_PAYLOAD = "GIFT_GET"


def clean_name(text):
    """남이 쓴 댓글 → 글자·숫자·공백만, 20자 (렌더 명령에도 그대로 들어가므로 양쪽에서 거른다)."""
    s = "".join(ch for ch in (text or "") if ch.isalnum() or ch == " ")
    return " ".join(s.split())[:NAME_MAX].strip()


def _ts(iso):  # 인스타 시각 "2026-12-07T15:08:42+0000" → 초
    import datetime
    return datetime.datetime.strptime(iso, "%Y-%m-%dT%H:%M:%S%z").timestamp()


def _gift_path(root, cid):
    return os.path.join(root, "gifts", os.path.basename(cid) + ".json")


def gift_buttons(cid):
    return {"inline_keyboard": [[{"text": "🌱 나무 만들기", "callback_data": f"mk:{cid}"},
                                 {"text": "건너뛰기", "callback_data": f"sk:{cid}"}]]}


def scan_comments(env, root, now=None):
    """클라우드: 우리 릴스의 새 댓글 → 기록 + 텔레그램 [나무 만들기]."""
    tok = env["IG_ACCESS_TOKEN"]
    ig, _ = ig_account(env)
    now = now or time.time()
    new = 0
    for m in fb("GET", f"{ig}/media", {"fields": "id,permalink", "limit": 25, "access_token": tok}).get("data", []):
        for c in fb("GET", f"{m['id']}/comments", {"fields": "id,text,username,from,timestamp", "limit": 50,
                                                   "access_token": tok}).get("data", []):
            who = c.get("from", {})
            if who.get("id") == ig or os.path.exists(_gift_path(root, c["id"])):
                continue  # 우리 계정 댓글, 이미 본 댓글
            left = REPLY_DAYS - (now - _ts(c["timestamp"])) / 86400
            if left <= 0:
                continue
            name = clean_name(c.get("text")) or clean_name(c.get("username"))
            rec = {"comment_id": c["id"], "media_link": m.get("permalink"), "username": c.get("username"),
                   "igsid": who.get("id"), "text": (c.get("text") or "")[:200], "name": name,
                   "commented_at": c["timestamp"], "status": "new"}
            _write(_gift_path(root, c["id"]), rec)
            say(env, f"{TAG} 새 댓글 💬 @{rec['username']}: {rec['text'][:80]}\n"
                     f"나무 이름: 「{name}」 · 답장 가능 {left:.0f}일 남음\n{rec['media_link']}",
                reply_markup=gift_buttons(c["id"]), disable_web_page_preview=True)
            new += 1
    print("새 댓글:", new)


def ig_send(env, recipient, message):
    ig, _ = ig_account(env)
    return fb("POST", f"{ig}/messages", {"recipient": json.dumps(recipient),
                                          "message": json.dumps(message, ensure_ascii=False),
                                          "access_token": env["IG_ACCESS_TOKEN"]})


def gift_button(env, root, act, cid, now=None):
    now = now or time.time()
    path = _gift_path(root, cid)
    g = _read(path, None)
    if not g:
        say(env, f"{TAG} 모르는 댓글이에요.")
        return
    who = f"@{g['username']} 「{g['name']}」"
    if g["status"] in ("sent", "skipped"):
        say(env, f"{TAG} {who}: 이미 처리했어요({g['status']}).")
        return
    if act == "sk":
        g["status"] = "skipped"
        _write(path, g)
        say(env, f"{TAG} {who}: 건너뛰었어요.")
    elif act == "mk":
        if g["status"] != "new":
            say(env, f"{TAG} {who}: 이미 만들기 요청했어요. 영상이 다 되면 [보내기]가 와요.")
            return
        if now - _ts(g["commented_at"]) > REPLY_DAYS * 86400:
            say(env, f"{TAG} {who}: 댓글이 {REPLY_DAYS}일 지나 답장을 보낼 수 없어요.")
            return
        try:
            ig_send(env, {"comment_id": cid}, {
                "text": f"「{g['name']}」 나무가 자라고 있어요 🌱 다 자라면 여기로 보내 드릴게요. 받으려면 아래 [받기]를 눌러 주세요.",
                "quick_replies": [{"content_type": "text", "title": "받기", "payload": GIFT_PAYLOAD}]})
        except Exception as e:
            say(env, f"{TAG} {who}: 받기 DM 실패 ❌\n{e}")
            return
        g.update(status="asked", asked_at=time.strftime("%Y-%m-%dT%H:%M:%S+0000", time.gmtime(now)))
        _write(path, g)
        say(env, f"{TAG} {who}: 받기 DM 보냈어요. PC에서 나무 영상을 만들기 시작해요(PC가 켜져 있어야 해요).")
    elif act == "gv":
        r = _read(os.path.join(root, "gifts", cid + ".render.json"), None)
        if not r or not r.get("video_url"):
            say(env, f"{TAG} {who}: 영상이 아직 없어요.")
            return
        if not g.get("got_at"):
            say(env, f"{TAG} {who}: 아직 [받기]를 안 눌렀어요. 누르면 다시 [보내기]를 눌러 주세요.")
            return
        if now - _ts(g["got_at"]) > WINDOW_H * 3600:
            say(env, f"{TAG} {who}: [받기] 뒤 {WINDOW_H}시간이 지나 보낼 수 없어요(메타 규정).")
            return
        try:
            try:
                ig_send(env, {"id": g["igsid"]}, {"attachment": {"type": "video", "payload": {"url": r["video_url"]}}})
                tail = ""
            except Exception as e:  # 영상 첨부가 안 되면 링크로
                print("영상 첨부 실패, 링크로:", e)
                tail = "\n" + r["video_url"]
            ig_send(env, {"id": g["igsid"]}, {"text": f"「{g['name']}」 나무가 다 자랐어요 🌳 고마워요!{tail}"})
        except Exception as e:
            say(env, f"{TAG} {who}: 영상 보내기 실패 ❌\n{e}")
            return
        g.update(status="sent", sent_at=time.strftime("%Y-%m-%dT%H:%M:%S+0000", time.gmtime(now)))
        _write(path, g)
        say(env, f"{TAG} {who}: 나무 영상 보냈어요 ✅")


def check_receipts(env, root):
    """클라우드: [받기] 누른 사람 찾기 (대화에 '받기' 답장이 생겼는지)."""
    ig, _ = ig_account(env)
    gdir = os.path.join(root, "gifts")
    for fn in sorted(os.listdir(gdir)) if os.path.isdir(gdir) else []:
        if fn.endswith(".render.json") or not fn.endswith(".json"):
            continue
        g = _read(os.path.join(gdir, fn), {})
        if g.get("status") != "asked" or g.get("got_at"):
            continue
        conv = fb("GET", f"{ig}/conversations", {"platform": "instagram", "user_id": g["igsid"],
                                                  "fields": "messages.limit(20){from,message,created_time}",
                                                  "access_token": env["IG_ACCESS_TOKEN"]}).get("data", [])
        for c in conv:
            for msg in c.get("messages", {}).get("data", []):
                if msg.get("from", {}).get("id") == g["igsid"] and msg.get("message", "").strip() == "받기" \
                        and _ts(msg["created_time"]) >= _ts(g["asked_at"]):
                    g["got_at"] = msg["created_time"]
        if g.get("got_at"):
            _write(os.path.join(gdir, fn), g)
            say(env, f"{TAG} @{g['username']} 「{g['name']}」: [받기]를 눌렀어요 👍 "
                     f"{WINDOW_H}시간 안에 [보내기]를 눌러야 해요.")


def announce_renders(env, root):
    """클라우드: PC가 만든 영상(render.json)이 생겼는데 아직 안 알렸으면 [보내기] 버튼."""
    gdir = os.path.join(root, "gifts")
    for fn in sorted(os.listdir(gdir)) if os.path.isdir(gdir) else []:
        if not fn.endswith(".render.json"):
            continue
        cid = fn[:-len(".render.json")]
        g = _read(_gift_path(root, cid), {})
        if g.get("status") != "asked" or g.get("render_announced"):
            continue
        r = _read(os.path.join(gdir, fn), {})
        if r.get("ok"):
            note = "[받기] 누름 ✅" if g.get("got_at") else "아직 [받기] 안 누름 — 누르면 보낼 수 있어요"
            say(env, f"{TAG} @{g['username']} 「{g['name']}」 나무 영상 완성 🌳\n{r['video_url']}\n{note}",
                reply_markup={"inline_keyboard": [[{"text": "📨 보내기", "callback_data": f"gv:{cid}"},
                                                    {"text": "건너뛰기", "callback_data": f"sk:{cid}"}]]})
        else:
            say(env, f"{TAG} @{g['username']} 「{g['name']}」 나무 영상 만들기 실패 ❌\n{r.get('error', '')[:300]}")
        g["render_announced"] = True
        _write(_gift_path(root, cid), g)


def render_gifts(env, tool=None, out_root=None):
    """PC: [나무 만들기] 된 댓글을 name_tree.py 로 렌더 → 공개 주소 → gifts/<id>.render.json."""
    import subprocess
    tool = tool or os.path.join(HERE, "tools", "name_tree.py")
    out_root = out_root or os.path.join(HERE, "out_gift")
    if not os.path.exists(tool):
        return 0
    done = 0
    for item in gh_get_json(env, "gifts") or []:
        fn = item["name"]
        if fn.endswith(".render.json") or not fn.endswith(".json"):
            continue
        cid = fn[:-5]
        out = os.path.join(out_root, os.path.basename(cid))
        if os.path.exists(os.path.join(out, "reported")):
            continue
        g = gh_get_json(env, f"gifts/{fn}") or {}
        if g.get("status") != "asked":
            continue
        os.makedirs(out, exist_ok=True)
        name = clean_name(g.get("name"))
        try:  # 인자 목록으로 넘긴다 (셸을 거치지 않음)
            subprocess.run([sys.executable, tool, "--name", name, "--out", out + os.sep],
                           cwd=HERE, timeout=1800, stdin=subprocess.DEVNULL, capture_output=True)
            res = _read(os.path.join(out, "done.json"), {"ok": False, "error": "done.json 없음"})
            if res.get("ok"):
                stamp = time.strftime("%Y%m%d%H%M")
                res["video_url"] = upload(env, os.path.join(out, "reel.mp4"), f"ascii/gift/{cid}-{stamp}/reel.mp4")
                res["cover_url"] = upload(env, os.path.join(out, "cover.png"), f"ascii/gift/{cid}-{stamp}/cover.png")
        except Exception as e:
            res = {"ok": False, "error": str(e)[:300]}
        put_record(env, cid + ".render", res, folder="gifts")
        open(os.path.join(out, "reported"), "w").close()
        done += 1
    return done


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
        for step, label in ((lambda: send_new(env, load_state()), "새 릴스 보내기"),
                            (lambda: render_gifts(env), "나무 영상 만들기")):
            try:
                print(label, step())
            except Exception as e:  # 작업 스케줄러로 창 없이 도니, 실패는 텔레그램으로 알린다
                say(env, f"{TAG} {label} 실패 ❌\n{e}")
        try:
            wake_cloud(env)
        except Exception as e:
            print("클라우드 깨우기 실패:", e)
    elif cmd == "poll":
        poll(env, argv[2] if len(argv) > 2 else ".")
    elif cmd == "stats":
        stats(env, argv[2] if len(argv) > 2 else ".")
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv)
