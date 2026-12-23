#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
테일즈 업데이트 · 공지사항 · 개발자노트 · 이벤트 · 시간제 숙제 오프라인 저장 & 공식 홈페이지 자동 동기화 (tw_info_snapshot.py v3.3)
--------------------------------------------------------------------------------------------------------------------------------
1) 기존 저장본(`원본/tw_info/`)을 불러와 유지한다. (테일즈DB 폐쇄 후에도 656개 패치 · 515개 이벤트 영구 보존)
2) --nexon 이 없으면 테일즈DB(talesdb.xyz)에서 빠진 글·이벤트·배경(night/day.webp)을 보충한다.
3) 넥슨 공식 홈페이지(tales.nexon.com)에서
   - 업데이트   (/News/Update 목록 + 이전글 링크 보강): 새 글 및 제목 수정 글 자동 반영
   - 공지사항   (/News/Notice): 최초 4페이지(약 40건), 이후 1페이지에서 새 글·수정 글만 추가
   - 개발자노트 (/News/DevNote): 최초 3페이지(약 60건), 이후 1페이지에서 새 글·수정 글만 추가
   - 이벤트     (/News/Event): 진행 중·최근 종료 이벤트 및 썸네일 자동 반영
   - 시간제 숙제 (timed_events.js): 진행 중 이벤트 본문에서 매시·매일 시간제 참여 이벤트를 자동 추출해
     `★MM월 DD일까지 이벤트★ ㅇㅇㅇ이벤트/축제` 형태로 저장하고, 기간 종료 시 자동 삭제
4) 일반 글은 <div> 줄바꿈을 보존해 깔끔한 <p> 본문으로 정제하고, 리치 디자인 공지/개발자노트는
   스크립트 제거 후 안전한 원본 레이아웃(richHtml)까지 함께 저장한다.
5) 변경 사항이 있으면 `원본/tw_info/meta.js` 의 seq 를 올려 열려 있는 HTML 이 F5 없이 자동 갱신·토스트 알림!

사용:
  python tw_info_snapshot.py            # 테일즈DB + 넥슨 공홈 전체 확인
  python tw_info_snapshot.py --nexon    # 넥슨 공홈에서만 빠르게 확인 (1시간 자동 스케줄러용)
"""
import argparse
import datetime
import hashlib
import html as html_lib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "원본", "tw_info")
TDB_BASE = "https://talesdb.xyz/data/"
NEXON_SITE = "https://tales.nexon.com"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
GAP = 0.25


def http_get_urllib(url, referer="https://talesdb.xyz/", tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": referer})
            with urllib.request.urlopen(req, timeout=25) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            code = getattr(e, "code", 0)
            if code in (403, 404):
                return None
            time.sleep(1.5 * (i + 1))
    return None


def http_get_curl(url, timeout=25, tries=3):
    curl_bin = "curl.exe" if os.name == "nt" else "curl"
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW (스케줄러 숨김 실행 시 깜빡임 0)
    for attempt in range(tries):
        try:
            r = subprocess.run(
                [curl_bin, "-sS", "-L", "--max-time", str(timeout), "-A", UA, "-w", "\n__HTTP__:%{http_code}", url],
                capture_output=True,
                timeout=timeout + 5,
                **kwargs,
            )
            if r.returncode == 0:
                raw = r.stdout
                marker = b"\n__HTTP__:"
                idx = raw.rfind(marker)
                if idx >= 0:
                    code = int(raw[idx + len(marker):].decode("ascii", "ignore").strip() or "0")
                    if code == 200:
                        return raw[:idx]
                    if code == 404:
                        return None
        except Exception:  # noqa: BLE001
            pass
        if attempt + 1 < tries:
            time.sleep(2.5 * (attempt + 1))
    return None


def write_js(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # OneDrive 동기화 폴더에서 연속 .part 생성+os.replace 시 cldflt 지연이 발생할 수 있어 직접 UTF-8 쓰기 사용
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def js_encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def js_assign(var, obj):
    return f"window.{var} = {js_encode(obj)};\n"


def read_js_var(path, var):
    if not os.path.isfile(path):
        return None
    try:
        raw = open(path, encoding="utf-8").read().strip()
        prefix = f"window.{var} = "
        if raw.startswith(prefix):
            raw = raw[len(prefix):]
        if raw.endswith(";"):
            raw = raw[:-1]
        return json.loads(raw)
    except Exception:  # noqa: BLE001
        return None


def norm_title(raw):
    s = html_lib.unescape(re.sub(r"<[^>]+>", "", str(raw or "")))
    return re.sub(r"\s*새글$", "", re.sub(r"\s+", " ", s).strip())


def fix_nexon_urls(html_str):
    s = html_str
    # 같은 글 안의 lwi/ssl 기준 디렉터리 추출 (예: 1203_board/frame.png 같은 상대 이미지 보정)
    m_base = re.search(r'(https?://(?:lwi|ssl)\.nexon\.com/(?:tales|s2/game/Tales/event)/\d{4}/)', s, re.I)
    cdn_base = m_base.group(1) if m_base else ""

    def _fix_src(m):
        attr, q, val = m.group(1), m.group(2), m.group(3).strip()
        if not val or val.lower().startswith("data:"):
            return m.group(0)
        v = val.replace("\\", "/")
        if v.startswith("//"):
            v = "https:" + v
        elif v.lower().startswith("http://storage.nexon.com/"):
            v = "https://" + v[7:]
        elif v.lower().startswith("http://tales.vod.nexoncdn.co.kr/"):
            v = "https://" + v[7:]
        elif v.lower().startswith("http://file.nexon.com/"):
            v = "https://" + v[7:]
        elif v.startswith("/"):
            v = NEXON_SITE + v
        elif not re.match(r"^[a-z][a-z0-9+.-]*:", v, re.I) and cdn_base:
            v = cdn_base + v.lstrip("./")
        return f"{attr}={q}{v}{q}"

    s = re.sub(r'(?i)\b(src)\s*=\s*(["\'])([^"\']*)\2', _fix_src, s)

    def _fix_href(m):
        q, val = m.group(1), m.group(2).strip()
        if not val or val.startswith("#") or val.lower().startswith("mailto:"):
            return m.group(0)
        if val.lower().startswith("javascript:"):
            return 'href="#"'
        v = val.replace("\\", "/")
        if v.startswith("//"):
            v = "https:" + v
        elif v.startswith("/"):
            v = NEXON_SITE + v
        return f"href={q}{v}{q}"

    s = re.sub(r'(?i)\bhref\s*=\s*(["\'])([^"\']*)\1', _fix_href, s)

    def _fix_anchor(m):
        attrs = m.group(1)
        mh = re.search(r'(?i)\bhref\s*=\s*(["\'])([^"\']*)\1', attrs)
        href = mh.group(2).strip() if mh else ""
        if href.lower().startswith(("http://", "https://")):
            if not re.search(r'(?i)\btarget\s*=', attrs):
                attrs += ' target="_blank"'
            if not re.search(r'(?i)\brel\s*=', attrs):
                attrs += ' rel="noopener noreferrer"'
        return f"<a{attrs}>"

    s = re.sub(r"(?is)<a(\b[^>]*)>", _fix_anchor, s)
    return s


def is_rich_nexon_html(raw_html):
    low = raw_html.lower()
    if any(k in low for k in ('class="board_event_wrap', "class='board_event_wrap", 'class="evt940_wrap', "class='evt940_wrap", 'class="event_wrap', "class='event_wrap")):
        return True
    if "<style" in low and ("background-color" in low or "border-radius" in low or "clamp(" in low):
        return True
    return False


def sanitize_rich_nexon_html(raw_html):
    s = re.sub(r"(?is)<script\b[^>]*>.*?</script>", "", raw_html)
    s = re.sub(r"(?s)<!--.*?-->", "", s)
    s = re.sub(r"(?is)</?(?:form|input|o:p)\b[^>]*>", "", s)

    # 넥슨 공식 리치 공지의 안전한 버튼 동작(섹션 스크롤 · 팝업 열기/닫기)을 선언형 data 속성으로 변환
    def _conv_onclick(m):
        body = m.group(2)
        m_scr = re.search(r"getElementById\(['\"]([^'\"]+)['\"]\).*?scrollIntoView", body, re.S)
        if m_scr:
            return f' data-tw-scroll="{html_lib.escape(m_scr.group(1), quote=True)}"'
        m_pop = re.search(r"overlay\s*=\s*document\.getElementById\(['\"]([^'\"]+)['\"]\)", body, re.S)
        if m_pop:
            return f' data-tw-open-pop="{html_lib.escape(m_pop.group(1), quote=True)}"'
        if "closest('.evt_pop')" in body or 'closest(".evt_pop")' in body:
            return ' data-tw-close-pop="1"'
        if "event.target === this" in body and "display" in body and "none" in body:
            return ' data-tw-backdrop-close="1"'
        return ""

    s = re.sub(r'(?is)\s+onclick\s*=\s*(["\'])(.*?)\1', _conv_onclick, s)
    # 나머지 모든 on* 핸들러 제거
    s = re.sub(r'(?is)\s+on[a-z]+\s*=\s*(?:"[^"]*"|\'[^\']*\'|[^\s>]+)', "", s)
    s = re.sub(r'(?is)\s+contenteditable\s*=\s*(?:"[^"]*"|\'[^\']*\'|[^\s>]+)', "", s)
    # iframe 은 유튜브 embed 만 허용
    def _check_iframe(m):
        tag = m.group(0)
        ms = re.search(r'(?i)\bsrc\s*=\s*["\']([^"\']+)["\']', tag)
        src = ms.group(1) if ms else ""
        if re.match(r"^https://(?:www\.)?(?:youtube\.com|youtube-nocookie\.com)/embed/", src, re.I):
            return tag
        return ""
    s = re.sub(r"(?is)<iframe\b[^>]*>.*?</iframe>", _check_iframe, s)
    s = fix_nexon_urls(s)
    s = re.sub(r'(?i)<img\b(?![^>]*\bloading\s*=)', '<img loading="lazy"', s)
    return s.strip()


def clean_nexon_post_html(raw_html):
    s = re.sub(r"(?is)<script\b[^>]*>.*?</script>", "", raw_html)
    s = re.sub(r"(?is)<style\b[^>]*>.*?</style>", "", s)
    s = re.sub(r"(?s)<!--.*?-->", "", s)
    # 리치 팝업 레이어(.evt_pop)나 닫기 버튼 등 텍스트 모드에 불필요한 UI 요소 정리
    s = re.sub(r"(?is)<button\b[^>]*>.*?</button>", "", s)
    s = re.sub(r"(?is)</?(?:form|input|o:p)\b[^>]*>", "", s)
    s = re.sub(r'(?is)\s(?:on\w+|style|class|id|role|contenteditable|data-[\w-]+|width|height)\s*=\s*("[^"]*"|\'[^\']*\'|[^\s>]+)', "", s)
    # 인라인 래퍼(span, font)만 제거하고 <div>는 줄바꿈을 보존하며 <p>로 승격
    s = re.sub(r"(?is)</?(?:span|font)\b[^>]*>", "", s)
    s = re.sub(r"(?is)<div\b[^>]*>\s*(?:&nbsp;|\s|<br\s*/?>)*\s*</div>", '<p class="gap"></p>', s)
    # 블록 자식이 없는 말단 <div>...</div> 를 <p>...</p> 로 반복 변환 (기존 div 줄바꿈 100% 보존)
    block_pat = re.compile(r"(?is)<div\b[^>]*>((?:(?!</?div\b|<table\b|<p\b|<ul\b|<ol\b|<h[1-6]\b|<blockquote\b).)*?)</div>")
    for _ in range(12):
        ns = block_pat.sub(lambda m: f"<p>{m.group(1).strip()}</p>" if m.group(1).strip() else "", s)
        if ns == s:
            break
        s = ns
    # 남은 바깥쪽 컨테이너 <div> 래퍼만 해제
    s = re.sub(r"(?is)</?div\b[^>]*>", "", s)
    # iframe 은 유튜브 embed 만 허용
    def _check_iframe(m):
        tag = m.group(0)
        ms = re.search(r'(?i)\bsrc\s*=\s*["\']([^"\']+)["\']', tag)
        src = ms.group(1) if ms else ""
        if re.match(r"^https://(?:www\.)?(?:youtube\.com|youtube-nocookie\.com)/embed/", src, re.I):
            return tag
        return ""
    s = re.sub(r"(?is)<iframe\b[^>]*>.*?</iframe>", _check_iframe, s)
    s = fix_nexon_urls(s)
    s = re.sub(r"(?is)<p>\s*(?:&nbsp;|\s|<br\s*/?>)*\s*</p>", '<p class="gap"></p>', s)
    s = re.sub(r'(?is)(?:<p class="gap"></p>\s*){3,}', '<p class="gap"></p>\n<p class="gap"></p>\n', s)
    s = re.sub(r'(?i)<img\b(?![^>]*\bloading\s*=)', '<img loading="lazy"', s)
    return s.strip()


def html_to_plain_lines(cleaned_html):
    s = re.sub(r"(?is)<style\b[^>]*>.*?</style>|<script\b[^>]*>.*?</script>", "", cleaned_html)
    s = re.sub(r"(?is)<br\s*/?>|</p>|</li>|</tr>|</h[1-6]>|</div>", "\n", s)
    s = re.sub(r"(?is)<[^>]+>", " ", s)
    s = html_lib.unescape(s)
    lines = [re.sub(r"[ \t\u00a0]+", " ", ln).strip() for ln in s.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def parse_nexon_detail(page_html, default_kind="live"):
    m_title = re.search(r'(?is)<div class="view_header">\s*<div class="title">.*?<h3>(.*?)</h3>', page_html)
    m_time = re.search(r'(?is)<span class="icon time">([^<]+)</span>', page_html)
    m_cat = re.search(r'(?is)<div class="view_header">.*?<span class="category\s+([^"]+)">([^<]+)</span>', page_html)
    b_start = page_html.find('<div class="view_content">')
    b_end = page_html.find('<div class="view_btn">')
    if b_end < b_start:
        b_end = page_html.find('<div class="board_btn')
    if not m_title or b_start < 0:
        return None
    if b_end < b_start:
        b_end = min(len(page_html), b_start + 700000)
    title = norm_title(m_title.group(1))
    posted = m_time.group(1).strip() if m_time else time.strftime("%Y-%m-%d %H:%M")
    cat_key = m_cat.group(1).strip().split()[0] if m_cat else default_kind
    cat_label = norm_title(m_cat.group(2)) if m_cat else ""
    raw_body = page_html[b_start + len('<div class="view_content">'):b_end]
    rich_html = sanitize_rich_nexon_html(raw_body) if is_rich_nexon_html(raw_body) else ""
    cleaned = clean_nexon_post_html(raw_body)
    return {
        "title": title,
        "posted": posted,
        "cat": cat_key,
        "catLabel": cat_label,
        "html": cleaned,
        "richHtml": rich_html,
        "plain": html_to_plain_lines(cleaned),
    }


def sync_from_talesdb(posts_by_id, search_map, events_by_id):
    pidx = http_get_urllib(TDB_BASE + "patch/index.json")
    eidx = http_get_urllib(TDB_BASE + "event/index.json")
    if not pidx or not eidx:
        print("[테일즈DB] 접속 불가 — 공식 홈페이지 동기화로 넘어갑니다.")
        return 0
    p_data = json.loads(pidx.decode("utf-8"))
    e_data = json.loads(eidx.decode("utf-8"))
    post_dir = os.path.join(OUT, "patch")
    os.makedirs(post_dir, exist_ok=True)
    changed = 0
    for p in p_data.get("posts", []):
        pid = int(p["id"])
        old = posts_by_id.get(pid)
        posts_by_id[pid] = p
        dst = os.path.join(post_dir, f"{pid}.js")
        need = not (os.path.isfile(dst) and os.path.getsize(dst) > 0)
        if not need and p.get("edited") and (not old or old.get("edited") != p.get("edited")):
            need = True
        if not need:
            continue
        raw = http_get_urllib(TDB_BASE + f"patch/posts/{pid}.json")
        time.sleep(GAP)
        if not raw:
            continue
        post = json.loads(raw.decode("utf-8"))
        post["edited"] = p.get("edited", "")
        write_js(dst, f"(window.__TW_INFO_PATCH_POSTS__ = window.__TW_INFO_PATCH_POSTS__ || {{}})[{pid}] = {js_encode(post)};\n")
        changed += 1

    if not search_map or changed > 0:
        sraw = http_get_urllib(TDB_BASE + "patch/search.json")
        if sraw:
            search_map.update(json.loads(sraw.decode("utf-8")))

    th_dir = os.path.join(OUT, "event_thumbs")
    os.makedirs(th_dir, exist_ok=True)
    for e in e_data.get("events", []):
        eid = int(e["id"])
        if eid not in events_by_id:
            changed += 1
        events_by_id[eid] = e
        img = str(e.get("img") or "")
        if img.startswith("thumbs/") and "/" not in img[7:] and ".." not in img:
            dst = os.path.join(th_dir, img[7:])
            if not (os.path.isfile(dst) and os.path.getsize(dst) > 0):
                raw = http_get_urllib(TDB_BASE + "event/" + img)
                time.sleep(GAP)
                if raw:
                    open(dst, "wb").write(raw)

    for name in ("night.webp", "day.webp"):
        dst = os.path.join(OUT, name)
        if not os.path.isfile(dst):
            raw = http_get_urllib(f"https://talesdb.xyz/assets/scene/{name}")
            if raw:
                open(dst, "wb").write(raw)
    return changed


def save_patch_post(post_dir, pid, det, posts_by_id, search_map, edited_at=""):
    title = det["title"]
    posted = det["posted"]
    dm = re.search(r"(\d{1,2})/(\d{1,2})\s*\(", title)
    pdate = f"{posted[:4]}-{int(dm.group(1)):02d}-{int(dm.group(2)):02d}" if dm and len(posted) >= 4 else posted[:10]
    kind = "test" if "테스트" in title else "live"
    vm = re.search(r"(?:ver\.?|v)\s*(\d+\.\d+)", title, re.I)
    ver = f"v{vm.group(1)}" if vm else ""
    posts_by_id[pid] = {
        "id": pid, "title": title, "posted": posted, "date": pdate,
        "kind": kind, "ver": ver, "edited": edited_at, "src": "nexon",
    }
    search_map[str(pid)] = det["plain"]
    post_obj = {"id": pid, "title": title, "posted": posted, "edited": edited_at, "html": det["html"]}
    if det.get("richHtml"):
        post_obj["richHtml"] = det["richHtml"]
    write_js(os.path.join(post_dir, f"{pid}.js"), f"(window.__TW_INFO_PATCH_POSTS__ = window.__TW_INFO_PATCH_POSTS__ || {{}})[{pid}] = {js_encode(post_obj)};\n")


def sync_nexon_updates(posts_by_id, search_map):
    post_dir = os.path.join(OUT, "patch")
    os.makedirs(post_dir, exist_ok=True)
    added = updated = 0

    # 1) 목록 페이지(/News/Update)에서 신규 + 제목 수정 글 탐지
    list_raw = http_get_curl(f"{NEXON_SITE}/News/Update")
    if list_raw:
        list_html = list_raw.decode("utf-8", "replace")
        seen = set()
        for m in re.finditer(r'(?is)<li[^>]*>(.*?)</li>', list_html):
            blk = m.group(1)
            m_id = re.search(r'href="/News/Update/(\d+)', blk)
            m_txt = re.search(r'(?is)<span class="text">(.*?)</span>', blk)
            if not (m_id and m_txt):
                continue
            pid = int(m_id.group(1))
            if pid in seen:
                continue
            seen.add(pid)
            title = norm_title(m_txt.group(1))
            old = posts_by_id.get(pid)
            is_new = old is None
            is_edited = (old is not None) and (norm_title(old.get("title", "")) != title)
            if not (is_new or is_edited):
                continue
            time.sleep(1.1)
            d_raw = http_get_curl(f"{NEXON_SITE}/News/Update/{pid}")
            if not d_raw:
                continue
            det = parse_nexon_detail(d_raw.decode("utf-8", "replace"))
            if not det:
                continue
            save_patch_post(post_dir, pid, det, posts_by_id, search_map, edited_at=(time.strftime("%Y-%m-%d %H:%M") if is_edited else ""))
            if is_new:
                added += 1
                print(f"  + [공홈 업데이트] #{pid} {det['title']}")
            else:
                updated += 1
                print(f"  ~ [공홈 업데이트 수정] #{pid} {det['title']}")
    elif posts_by_id:
        # 목록 페이지 일시 불가 시 마지막 글의 '이전글(link_prev)' 링크로 이어받기
        cur_id = max(posts_by_id.keys())
        raw = http_get_curl(f"{NEXON_SITE}/News/Update/{cur_id}")
        page_html = raw.decode("utf-8", "replace") if raw else ""
        for _ in range(15):
            if not page_html:
                break
            m_next = re.search(r'(?is)<a\s+href="/News/Update/(\d+)"\s+class="link_prev"', page_html)
            if not m_next:
                break
            nxt = int(m_next.group(1))
            if nxt <= cur_id:
                break
            cur_id = nxt
            time.sleep(0.3)
            raw = http_get_curl(f"{NEXON_SITE}/News/Update/{cur_id}")
            page_html = raw.decode("utf-8", "replace") if raw else ""
            if not page_html or cur_id in posts_by_id:
                continue
            det = parse_nexon_detail(page_html)
            if not det:
                continue
            save_patch_post(post_dir, cur_id, det, posts_by_id, search_map)
            added += 1
            print(f"  + [공홈 업데이트] #{cur_id} {det['title']}")
    return added, updated


def sync_nexon_notices(notices_by_id, notice_search):
    n_dir = os.path.join(OUT, "notice")
    os.makedirs(n_dir, exist_ok=True)
    # 최초 실행(30건 미만)은 4페이지(약 40건), 이후 정기 동기화는 1페이지만 확인
    pages = (1, 2, 3, 4) if len(notices_by_id) < 30 else (1,)
    added = updated = 0
    seen = set()
    for pg in pages:
        url = f"{NEXON_SITE}/News/Notice" if pg == 1 else f"{NEXON_SITE}/News/Notice?page={pg}&pageSize=10"
        raw = http_get_curl(url)
        if not raw:
            break
        html = raw.decode("utf-8", "replace")
        for m in re.finditer(r"(?is)<li([^>]*)>(.*?)</li>", html):
            attr, blk = m.group(1), m.group(2)
            m_id = re.search(r'href="/News/Notice/(\d+)', blk)
            m_txt = re.search(r'(?is)<span class="text">(.*?)</span>', blk)
            if not (m_id and m_txt):
                continue
            nid = int(m_id.group(1))
            if nid in seen:
                continue
            seen.add(nid)
            title = norm_title(m_txt.group(1))
            m_cat = re.search(r'(?is)<span class="category\s+([^"]+)">([^<]+)</span>', blk)
            cat_key = m_cat.group(1).strip().split()[0] if m_cat else "notice"
            cat_label = norm_title(m_cat.group(2)) if m_cat else "공지"
            m_dt = re.search(r'<span class="date">(\d{4}\.\d{2}\.\d{2})</span>', blk)
            date_str = m_dt.group(1).replace(".", "-") if m_dt else ""
            is_pin = "pin" in attr.lower()

            old = notices_by_id.get(nid)
            dst = os.path.join(n_dir, f"{nid}.js")
            file_ok = os.path.isfile(dst) and os.path.getsize(dst) > 0
            is_new = old is None
            is_edited = (old is not None) and (norm_title(old.get("title", "")) != title)
            if not (is_new or is_edited or not file_ok):
                # 고정 여부만 최신화
                if old and bool(old.get("pin")) != is_pin:
                    old["pin"] = is_pin
                continue

            time.sleep(1.1)
            d_raw = http_get_curl(f"{NEXON_SITE}/News/Notice/{nid}")
            if not d_raw:
                continue
            det = parse_nexon_detail(d_raw.decode("utf-8", "replace"), default_kind=cat_key)
            if not det:
                continue
            posted = det["posted"]
            if not date_str and len(posted) >= 10:
                date_str = posted[:10]
            notices_by_id[nid] = {
                "id": nid, "title": det["title"], "posted": posted, "date": date_str,
                "cat": det["cat"] or cat_key, "catLabel": det["catLabel"] or cat_label,
                "pin": is_pin, "edited": (time.strftime("%Y-%m-%d %H:%M") if is_edited else ""),
            }
            notice_search[str(nid)] = det["plain"]
            post_obj = {
                "id": nid, "title": det["title"], "posted": posted,
                "cat": det["cat"] or cat_key, "catLabel": det["catLabel"] or cat_label,
                "html": det["html"],
            }
            if det.get("richHtml"):
                post_obj["richHtml"] = det["richHtml"]
            write_js(dst, f"(window.__TW_INFO_NOTICE_POSTS__ = window.__TW_INFO_NOTICE_POSTS__ || {{}})[{nid}] = {js_encode(post_obj)};\n")
            if is_new:
                added += 1
                print(f"  + [공홈 공지] #{nid} [{cat_label}] {det['title']}")
            else:
                updated += 1
                print(f"  ~ [공홈 공지 수정] #{nid} {det['title']}")
        if len(pages) > 1:
            time.sleep(0.25)
    return added, updated


def sync_nexon_devnotes(devnotes_by_id, devnote_search):
    d_dir = os.path.join(OUT, "devnote")
    os.makedirs(d_dir, exist_ok=True)
    # 최초 실행(58건 미만)은 3페이지(약 60건), 이후 정기 동기화는 1페이지만 확인
    pages = (1, 2, 3) if len(devnotes_by_id) < 58 else (1,)
    added = updated = 0
    seen = set()
    for pg in pages:
        url = f"{NEXON_SITE}/News/DevNote" if pg == 1 else f"{NEXON_SITE}/News/DevNote?page={pg}&pageSize=20"
        raw = http_get_curl(url)
        if not raw:
            break
        html = raw.decode("utf-8", "replace")
        for m in re.finditer(r"(?is)<li([^>]*)>(.*?)</li>", html):
            blk = m.group(2)
            m_id = re.search(r'href="/News/DevNote/(\d+)', blk)
            m_txt = re.search(r'(?is)<span class="text">(.*?)</span>', blk)
            if not (m_id and m_txt):
                continue
            did = int(m_id.group(1))
            if did in seen:
                continue
            seen.add(did)
            title = norm_title(m_txt.group(1))
            m_cat = re.search(r'(?is)<span class="category\s+([^"]+)">([^<]+)</span>', blk)
            cat_key = m_cat.group(1).strip().split()[0] if m_cat else "developer"
            cat_label = norm_title(m_cat.group(2)) if m_cat else "개발노트"
            m_dt = re.search(r'<span class="icon time">(\d{4}\.\d{2}\.\d{2})</span>', blk)
            date_str = m_dt.group(1).replace(".", "-") if m_dt else ""

            old = devnotes_by_id.get(did)
            dst = os.path.join(d_dir, f"{did}.js")
            file_ok = os.path.isfile(dst) and os.path.getsize(dst) > 0
            is_new = old is None
            is_edited = (old is not None) and (norm_title(old.get("title", "")) != title)
            if not (is_new or is_edited or not file_ok):
                continue

            time.sleep(1.1)
            d_raw = http_get_curl(f"{NEXON_SITE}/News/DevNote/{did}")
            if not d_raw:
                continue
            det = parse_nexon_detail(d_raw.decode("utf-8", "replace"), default_kind=cat_key)
            if not det:
                continue
            posted = det["posted"]
            if not date_str and len(posted) >= 10:
                date_str = posted[:10]
            devnotes_by_id[did] = {
                "id": did, "title": det["title"], "posted": posted, "date": date_str,
                "cat": det["cat"] or cat_key, "catLabel": det["catLabel"] or cat_label,
                "edited": (time.strftime("%Y-%m-%d %H:%M") if is_edited else ""),
            }
            devnote_search[str(did)] = det["plain"]
            post_obj = {
                "id": did, "title": det["title"], "posted": posted,
                "cat": det["cat"] or cat_key, "catLabel": det["catLabel"] or cat_label,
                "html": det["html"],
            }
            if det.get("richHtml"):
                post_obj["richHtml"] = det["richHtml"]
            write_js(dst, f"(window.__TW_INFO_DEVNOTE_POSTS__ = window.__TW_INFO_DEVNOTE_POSTS__ || {{}})[{did}] = {js_encode(post_obj)};\n")
            if is_new:
                added += 1
                print(f"  + [공홈 개발자노트] #{did} [{cat_label}] {det['title']}")
            else:
                updated += 1
                print(f"  ~ [공홈 개발자노트 수정] #{did} {det['title']}")
        if len(pages) > 1:
            time.sleep(0.25)
    return added, updated


def sync_nexon_events(events_by_id):
    th_dir = os.path.join(OUT, "event_thumbs")
    os.makedirs(th_dir, exist_ok=True)
    added = updated = 0
    for q in ("", "?search=cg%3d2"):
        raw = http_get_curl(f"{NEXON_SITE}/News/Event{q}")
        if not raw:
            continue
        html = raw.decode("utf-8", "replace")
        for m in re.finditer(r"(?is)<li[^>]*>(.*?)</li>", html):
            blk = m.group(1)
            if 'class="thumbnail"' not in blk or 'class="icon time"' not in blk:
                continue
            m_href = re.search(r'href="([^"]+)"', blk)
            m_dt = re.search(r"(\d{4}-\d{2}-\d{2})\s*~\s*(\d{4}-\d{2}-\d{2})", blk)
            m_tit = re.search(r'(?is)<span class="text">(.*?)</span>', blk)
            m_img = re.search(r'(?is)<span class="thumbnail">.*?<img[^>]+src="([^"]+)"', blk)
            if not (m_href and m_dt and m_tit):
                continue
            href = m_href.group(1).strip()
            m_id = re.search(r"/News/Event/(\d+)", href, re.I)
            if not m_id:
                continue
            eid = int(m_id.group(1))
            title = norm_title(m_tit.group(1))
            start, end = m_dt.group(1), m_dt.group(2)
            thumb = m_img.group(1).strip() if m_img else ""
            if thumb.startswith("//"):
                thumb = "https:" + thumb
            if eid in events_by_id:
                old = events_by_id[eid]
                if old.get("title") != title or old.get("end") != end:
                    old["title"] = title
                    old["end"] = end
                    updated += 1
                continue
            img_rel = ""
            if thumb:
                th_raw = http_get_curl(thumb, timeout=15)
                if th_raw:
                    ext = ".png" if th_raw[:4] == b"\x89PNG" else ".jpg"
                    fname = f"{eid}{ext}"
                    open(os.path.join(th_dir, fname), "wb").write(th_raw)
                    img_rel = f"thumbs/{fname}"
            events_by_id[eid] = {"id": eid, "title": title, "start": start, "end": end, "thumb": thumb, "img": img_rel}
            added += 1
            print(f"  + [공홈 이벤트] #{eid} {title} ({start} ~ {end})")
        time.sleep(0.25)
    return added, updated


def kst_now():
    return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9)))


def normalize_event_display_name(raw_title):
    s = norm_title(raw_title)
    # 앞쪽 (수정), (수정2), (추가), [이벤트], [진행중] 등 표식 정리
    while True:
        ns = re.sub(r"^(?:\(\s*(?:수정\d*|추가\d*|안내|재안내|긴급|완료)\s*\)|\[\s*(?:이벤트|진행중|공지|안내)\s*\])\s*", "", s).strip()
        if ns == s:
            break
        s = ns
    if not s:
        return "공식 이벤트"
    if re.search(r"(?:이벤트|축제)$", s):
        return s
    return f"{s} 이벤트"


def format_star_event_header(end_date, parent_title):
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", str(end_date or "").strip())
    tag = f"★{m.group(2)}월 {m.group(3)}일까지 이벤트★" if m else "★기간 한정 이벤트★"
    name = normalize_event_display_name(parent_title)
    return f"{tag} {name}"


def parse_end_timestamp_ms(end_date, is_maint_end=False):
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", str(end_date or "").strip())
    if not m:
        return 0, ""
    yy, mm, dd = int(m.group(1)), int(m.group(2)), int(m.group(3))
    hh, mi, sc = (8, 0, 0) if is_maint_end else (23, 59, 59)
    tz = datetime.timezone(datetime.timedelta(hours=9))
    dt = datetime.datetime(yy, mm, dd, hh, mi, sc, tzinfo=tz)
    iso = f"{yy:04d}-{mm:02d}-{dd:02d}T{hh:02d}:{mi:02d}:{sc:02d}+09:00"
    return int(dt.timestamp() * 1000), iso


def _extract_days_of_week(context_text):
    if re.search(r"주말|토\s*[·,/]\s*일|매주\s*토요일\s*[,/·및]\s*일요일", context_text):
        return [0, 6]
    m = re.search(r"매주\s*((?:[월화수목금토일]\s*(?:요일)?\s*[·,/\s및]*)+)", context_text)
    if m:
        day_map = {"일": 0, "월": 1, "화": 2, "수": 3, "목": 4, "금": 5, "토": 6}
        days = sorted({day_map[ch] for ch in re.findall(r"[월화수목금토일]", m.group(1))})
        if 0 < len(days) < 7:
            return days
    return []


def _extract_quest_context(lines, idx, parent_title):
    q_name = ""
    npc_loc = ""
    reward = ""
    reset_type = "daily"
    max_cnt = 1
    win_prev = lines[max(0, idx - 10):idx + 1]
    win_near = lines[max(0, idx - 6):min(len(lines), idx + 6)]
    near_txt = "\n".join(win_near)

    for ln in reversed(win_prev):
        if not q_name:
            mq = re.search(r"퀘스트\s*명\s*[:：]?\s*(\[[^\]]+\]\s*[^\(\n]{2,36})", ln)
            if mq:
                q_name = re.sub(r"\s*\(반복\)\s*$", "", mq.group(1)).strip()
            else:
                mq2 = re.search(r"(\[[^\]]+\]\s*[^\(\n]{2,34})", ln)
                if mq2 and not re.search(r"이벤트|공지|안내|주의|참고", mq2.group(1)):
                    q_name = re.sub(r"\s*\(반복\)\s*$", "", mq2.group(1)).strip()
        if not npc_loc:
            mn = re.search(r"([가-힣]{2,10})에\s*있는\s*NPC\s*<([^>]{1,22})>", ln)
            if mn:
                npc_loc = f"{mn.group(1)} <{mn.group(2).strip()}>"
            else:
                mn2 = re.search(r"NPC\s*<([^>]{1,22})>", ln)
                if mn2:
                    npc_loc = f"<{mn2.group(1).strip()}>"

    if re.search(r"주간\s*1회|매주\s*\d+회|주\s*\d+회", near_txt) and not re.search(r"일일|1일|매일|회차당", near_txt):
        reset_type = "weekly"
    mc = re.search(r"(?:1일|일일|하루)\s*(?:최대\s*)?(\d{1,2})\s*회", near_txt)
    if mc:
        val = int(mc.group(1))
        if 1 <= val <= 20:
            max_cnt = val

    for ln in win_near:
        if re.search(r"보상|획득\s*가능|지급", ln) and 6 <= len(ln) <= 75 and not re.search(r"매시|입장|참여", ln):
            reward = ln
            break

    return q_name, npc_loc, reward, reset_type, max_cnt


def extract_timed_events_from_text(ev_key, raw_title, url, start_date, end_date, plain_text):
    if not plain_text or not re.match(r"^\d{4}-\d{2}-\d{2}$", str(end_date or "")):
        return []
    if int(end_date[:4]) >= 2029:
        return []
    now_dt = kst_now()
    now_ms = int(now_dt.timestamp() * 1000)
    mm_num = int(end_date[5:7])
    dd_num = int(end_date[8:10])
    is_maint_end = bool(re.search(rf"{mm_num}월\s*{dd_num}일[^\n]{{0,24}}점검\s*전", plain_text))
    end_at_ms, end_at_iso = parse_end_timestamp_ms(end_date, is_maint_end=is_maint_end)
    if end_at_ms <= now_ms:
        return []

    parent_title = normalize_event_display_name(raw_title)
    clean_url = re.sub(r"\?pageSize=\d+$", "", str(url or "").strip(), flags=re.I)
    lines = [re.sub(r"[ \t\u00a0]+", " ", ln).strip() for ln in plain_text.splitlines()]
    lines = [ln for ln in lines if ln]

    found = []
    seen_ids = set()
    captured_hourly_slots = set()  # 이미 잡힌 매시 분(입장/시작) 중복 방지

    for i, ln in enumerate(lines):
        if re.search(r"점검\s*일정|정기점검|고객상담실|휴무|쿠폰\s*입력|유의사항|주의사항", ln):
            continue

        # 1) 매시 분~분 범위 입장 (예: 매시 10분~15분, 40~45분에 입장 / 매시 정각~5분 참여)
        ln_norm = ln.replace("매시 정각", "매시 00분")
        if "매시" in ln_norm and re.search(r"입장|참여|시작|진행|개최|신청|오픈", ln_norm):
            ranges = re.findall(r"(\d{1,2})\s*분?\s*[~\-]\s*(\d{1,2})\s*분?", ln_norm)
            valid_ranges = [(int(a), int(b)) for a, b in ranges if 0 <= int(a) < 60 and 0 < int(b) <= 60 and int(b) > int(a)]
            if valid_ranges:
                mins = []
                for a, _ in valid_ranges:
                    if a not in mins:
                        mins.append(a)
                win = max(1, valid_ranges[0][1] - valid_ranges[0][0])
                ev_id = f"{ev_key}-m{'_'.join(str(x) for x in mins)}"
                if ev_id not in seen_ids:
                    seen_ids.add(ev_id)
                    for a, b in valid_ranges:
                        captured_hourly_slots.add(a)
                        captured_hourly_slots.add(b % 60)
                    q_name, npc_loc, reward, reset_type, max_cnt = _extract_quest_context(lines, i, parent_title)
                    if not q_name:
                        q_name = f"{parent_title} 시간제 미션"
                    days_of_week = _extract_days_of_week("\n".join(lines[max(0, i - 2):i + 1]))
                    slot_lbl = " · ".join(f"{a}~{b}분" for a, b in valid_ranges)
                    found.append({
                        "id": ev_id,
                        "name": q_name,
                        "parentTitle": parent_title,
                        "category": "이벤트",
                        "url": clean_url,
                        "startDate": start_date,
                        "endDate": end_date,
                        "endAtIso": end_at_iso,
                        "endAtMs": end_at_ms,
                        "isMaintEnd": is_maint_end,
                        "isOfficialTimedEvent": True,
                        "scheduleKind": "hourly",
                        "entryMinutes": mins,
                        "daysOfWeek": days_of_week,
                        "windowMin": win,
                        "scheduleLabel": f"매시 {slot_lbl} 입장",
                        "npcLocation": npc_loc,
                        "rewardSummary": reward,
                        "resetRule": {"type": reset_type, "hour": 0} if reset_type == "daily" else {"type": "weekly", "dayOfWeek": 1, "hour": 0},
                        "maxCount": max_cnt,
                        "auto": False,
                        "autoTriggers": [],
                    })
                continue

        # 2) 매시 N분 시작 + M분 전 사전 참여/입장 (예: 매시 20분/50분에 시작, 시작 5분전부터 참여)
        m_pre = re.search(r"매시\s*(\d{1,2})\s*분?(?:\s*[/,·]\s*(\d{1,2})\s*분?)?(?:\s*[/,·]\s*(\d{1,2})\s*분?)?에[^\n]{0,48}시작[^\n]{0,40}시작\s*(\d{1,2})\s*분\s*전", ln_norm)
        if m_pre:
            pre_m = max(1, int(m_pre.group(4)))
            s_mins = [int(x) for x in (m_pre.group(1), m_pre.group(2), m_pre.group(3)) if x is not None and 0 <= int(x) < 60]
            e_mins = [((x - pre_m) + 60) % 60 for x in s_mins]
            ev_id = f"{ev_key}-pre{'_'.join(str(x) for x in e_mins)}"
            if s_mins and ev_id not in seen_ids:
                seen_ids.add(ev_id)
                for x in s_mins + e_mins:
                    captured_hourly_slots.add(x)
                q_name, npc_loc, reward, reset_type, max_cnt = _extract_quest_context(lines, i, parent_title)
                if not q_name:
                    q_name = f"{parent_title} 정시 참여"
                days_of_week = _extract_days_of_week("\n".join(lines[max(0, i - 2):i + 1]))
                s_lbl = "·".join(f"{x}분" for x in s_mins)
                e_lbl = "·".join(f"{x}~{(x + pre_m) % 60}분" for x in e_mins)
                found.append({
                    "id": ev_id,
                    "name": q_name,
                    "parentTitle": parent_title,
                    "category": "이벤트",
                    "url": clean_url,
                    "startDate": start_date,
                    "endDate": end_date,
                    "endAtIso": end_at_iso,
                    "endAtMs": end_at_ms,
                    "isMaintEnd": is_maint_end,
                    "isOfficialTimedEvent": True,
                    "scheduleKind": "hourly",
                    "entryMinutes": e_mins,
                    "eventStartMinutes": s_mins,
                    "daysOfWeek": days_of_week,
                    "windowMin": pre_m,
                    "scheduleLabel": f"매시 {s_lbl} 시작 ({pre_m}분 전 {e_lbl} 사전 참여 필수)",
                    "npcLocation": npc_loc,
                    "rewardSummary": reward,
                    "resetRule": {"type": reset_type, "hour": 0} if reset_type == "daily" else {"type": "weekly", "dayOfWeek": 1, "hour": 0},
                    "maxCount": max_cnt,
                    "auto": False,
                    "autoTriggers": [],
                })
            continue

        # 3) 매시 정각/특정 분 단일 시작 (위 1·2에서 이미 잡힌 분 제외)
        m_single = re.search(r"매시\s*(\d{1,2})\s*분(?:\s*[/,·]\s*(\d{1,2})\s*분)?에[^\n]{0,35}(?:입장|참여|시작|출현|개최|진행|오픈)", ln_norm)
        if m_single:
            mins = [int(x) for x in (m_single.group(1), m_single.group(2)) if x is not None and 0 <= int(x) < 60]
            if mins and not any(x in captured_hourly_slots for x in mins):
                ev_id = f"{ev_key}-h{'_'.join(str(x) for x in mins)}"
                if ev_id not in seen_ids:
                    seen_ids.add(ev_id)
                    for x in mins:
                        captured_hourly_slots.add(x)
                    q_name, npc_loc, reward, reset_type, max_cnt = _extract_quest_context(lines, i, parent_title)
                    if not q_name:
                        q_name = f"{parent_title} 정시 참여"
                    days_of_week = _extract_days_of_week("\n".join(lines[max(0, i - 2):i + 1]))
                    s_lbl = "·".join(f"{x}분" for x in mins)
                    found.append({
                        "id": ev_id,
                        "name": q_name,
                        "parentTitle": parent_title,
                        "category": "이벤트",
                        "url": clean_url,
                        "startDate": start_date,
                        "endDate": end_date,
                        "endAtIso": end_at_iso,
                        "endAtMs": end_at_ms,
                        "isMaintEnd": is_maint_end,
                        "isOfficialTimedEvent": True,
                        "scheduleKind": "hourly",
                        "entryMinutes": mins,
                        "daysOfWeek": days_of_week,
                        "windowMin": 5,
                        "scheduleLabel": f"매시 {s_lbl} 시작",
                        "npcLocation": npc_loc,
                        "rewardSummary": reward,
                        "resetRule": {"type": reset_type, "hour": 0} if reset_type == "daily" else {"type": "weekly", "dayOfWeek": 1, "hour": 0},
                        "maxCount": max_cnt,
                        "auto": False,
                        "autoTriggers": [],
                    })
            continue

        # 4) 매일 / 특정 요일 시각 지정 (HH:MM ~ HH:MM 또는 오후 N시 ~ M시)
        if re.search(r"매일|매주|주말|해피아워|핫타임|출현|입장|참여|시작|진행|퀴즈|보스|개최", ln):
            m_clk = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\s*[~\-]\s*([01]?\d|2[0-3]):([0-5]\d)\b", ln)
            if m_clk:
                hh1, mm1, hh2, mm2 = int(m_clk.group(1)), int(m_clk.group(2)), int(m_clk.group(3)), int(m_clk.group(4))
                # 00:00~23:59 같은 종일 기간 표기는 시간제 이벤트가 아니므로 제외
                dur = (hh2 * 60 + mm2) - (hh1 * 60 + mm1)
                if 5 <= dur <= 480:
                    t1 = f"{hh1:02d}:{mm1:02d}"
                    t2 = f"{hh2:02d}:{mm2:02d}"
                    ev_id = f"{ev_key}-clk{hh1:02d}{mm1:02d}"
                    if ev_id not in seen_ids:
                        seen_ids.add(ev_id)
                        q_name, npc_loc, reward, reset_type, max_cnt = _extract_quest_context(lines, i, parent_title)
                        if not q_name:
                            q_name = f"{parent_title} ({t1}~{t2})"
                        days_of_week = _extract_days_of_week("\n".join(lines[max(0, i - 2):i + 1]))
                        day_pfx = "주말 " if days_of_week == [0, 6] else "매일 "
                        found.append({
                            "id": ev_id,
                            "name": q_name,
                            "parentTitle": parent_title,
                            "category": "이벤트",
                            "url": clean_url,
                            "startDate": start_date,
                            "endDate": end_date,
                            "endAtIso": end_at_iso,
                            "endAtMs": end_at_ms,
                            "isMaintEnd": is_maint_end,
                            "isOfficialTimedEvent": True,
                            "scheduleKind": "dailyClock",
                            "dailyTimes": [t1],
                            "daysOfWeek": days_of_week,
                            "windowMin": dur,
                            "scheduleLabel": f"{day_pfx}{t1} ~ {t2}",
                            "npcLocation": npc_loc,
                            "rewardSummary": reward,
                            "resetRule": {"type": reset_type, "hour": 0} if reset_type == "daily" else {"type": "weekly", "dayOfWeek": 1, "hour": 0},
                            "maxCount": max_cnt,
                            "auto": False,
                            "autoTriggers": [],
                        })
                    continue

            # 오후 8시 ~ 오후 9시 / 오전 11시 ~ 오후 1시 형태
            m_kr_clk = re.search(r"(오전|오후)\s*(\d{1,2})시(?:\s*(\d{1,2})분)?\s*[~\-]\s*(오전|오후)?\s*(\d{1,2})시(?:\s*(\d{1,2})분)?", ln)
            if m_kr_clk:
                ap1, h1, m1 = m_kr_clk.group(1), int(m_kr_clk.group(2)), int(m_kr_clk.group(3) or 0)
                ap2, h2, m2 = m_kr_clk.group(4) or ap1, int(m_kr_clk.group(5)), int(m_kr_clk.group(6) or 0)
                if ap1 == "오후" and h1 < 12:
                    h1 += 12
                elif ap1 == "오전" and h1 == 12:
                    h1 = 0
                if ap2 == "오후" and h2 < 12:
                    h2 += 12
                elif ap2 == "오전" and h2 == 12:
                    h2 = 0
                dur = (h2 * 60 + m2) - (h1 * 60 + m1)
                if 5 <= dur <= 480 and 0 <= h1 < 24 and 0 <= h2 < 24:
                    t1 = f"{h1:02d}:{m1:02d}"
                    t2 = f"{h2:02d}:{m2:02d}"
                    ev_id = f"{ev_key}-clk{h1:02d}{m1:02d}"
                    if ev_id not in seen_ids:
                        seen_ids.add(ev_id)
                        q_name, npc_loc, reward, reset_type, max_cnt = _extract_quest_context(lines, i, parent_title)
                        if not q_name:
                            q_name = f"{parent_title} ({t1}~{t2})"
                        days_of_week = _extract_days_of_week("\n".join(lines[max(0, i - 2):i + 1]))
                        day_pfx = "주말 " if days_of_week == [0, 6] else "매일 "
                        found.append({
                            "id": ev_id,
                            "name": q_name,
                            "parentTitle": parent_title,
                            "category": "이벤트",
                            "url": clean_url,
                            "startDate": start_date,
                            "endDate": end_date,
                            "endAtIso": end_at_iso,
                            "endAtMs": end_at_ms,
                            "isMaintEnd": is_maint_end,
                            "isOfficialTimedEvent": True,
                            "scheduleKind": "dailyClock",
                            "dailyTimes": [t1],
                            "daysOfWeek": days_of_week,
                            "windowMin": dur,
                            "scheduleLabel": f"{day_pfx}{t1} ~ {t2}",
                            "npcLocation": npc_loc,
                            "rewardSummary": reward,
                            "resetRule": {"type": reset_type, "hour": 0} if reset_type == "daily" else {"type": "weekly", "dayOfWeek": 1, "hour": 0},
                            "maxCount": max_cnt,
                            "auto": False,
                            "autoTriggers": [],
                        })
                    continue

    return found


def sync_nexon_timed_events(events_by_id, old_timed):
    now_dt = kst_now()
    today_key = now_dt.strftime("%Y-%m-%d")
    now_ms = int(now_dt.timestamp() * 1000)
    cycle_dt = now_dt - datetime.timedelta(days=1) if now_dt.hour < 9 else now_dt
    cycle_key = f"{cycle_dt.strftime('%Y-%m-%d')}@09"

    old_events = [x for x in (old_timed.get("events") or []) if isinstance(x, dict)]
    old_scanned = dict(old_timed.get("scannedEvents") or {})
    old_by_evkey = {}
    for item in old_events:
        ek = str(item.get("_evKey") or re.sub(r"-(?:m|pre|h|clk)[0-9_]+$", "", str(item.get("id", ""))))
        old_by_evkey.setdefault(ek, []).append(item)

    # 1) 현재 진행 중인 공홈 이벤트 수집 (/News/Event class='ing' + 기존 event_index 의 진행 중 항목)
    candidates = {}  # ev_key -> (title, url, start, end)
    raw_list = http_get_curl(f"{NEXON_SITE}/News/Event")
    if raw_list:
        html = raw_list.decode("utf-8", "replace")
        for m in re.finditer(r"(?is)<li([^>]*)>(.*?)</li>", html):
            attr, blk = m.group(1), m.group(2)
            if "ing" not in attr.lower() or 'class="icon time"' not in blk:
                continue
            m_href = re.search(r'href="([^"]+)"', blk)
            m_dt = re.search(r"(\d{4}-\d{2}-\d{2})\s*~\s*(\d{4}-\d{2}-\d{2})", blk)
            m_tit = re.search(r'(?is)<span class="text">(.*?)</span>', blk)
            if not (m_href and m_dt and m_tit):
                continue
            start_d, end_d = m_dt.group(1), m_dt.group(2)
            if int(end_d[:4]) >= 2029 or end_d < today_key:
                continue
            href = m_href.group(1).strip()
            full_url = href if href.startswith(("http://", "https://")) else f"{NEXON_SITE}{href if href.startswith('/') else '/' + href}"
            m_id = re.search(r"/News/Event/(\d+)", full_url, re.I)
            ev_key = f"ev-{m_id.group(1)}" if m_id else f"ev-{hashlib.md5(full_url.encode('utf-8')).hexdigest()[:8]}"
            candidates[ev_key] = (norm_title(m_tit.group(1)), re.sub(r"\?pageSize=\d+$", "", full_url, flags=re.I), start_d, end_d)

    # event_index 에 있는 진행 중 이벤트도 보완
    for eid, e in events_by_id.items():
        end_d = str(e.get("end") or "")
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", end_d) or int(end_d[:4]) >= 2029 or end_d < today_key:
            continue
        ev_key = f"ev-{eid}"
        if ev_key not in candidates:
            candidates[ev_key] = (norm_title(e.get("title", "")), f"{NEXON_SITE}/News/Event/{eid}", str(e.get("start") or ""), end_d)

    next_events = []
    next_scanned = {}
    fetched_cnt = 0

    for ev_key, (title, url, start_d, end_d) in sorted(candidates.items(), key=lambda kv: (kv[1][3], kv[0])):
        prev_meta = old_scanned.get(ev_key)
        # 이미 같은 제목·종료일로 스캔 완료된 이벤트는 캐시 재사용 (매시간 불필요한 재요청 0회!)
        if prev_meta and prev_meta.get("title") == title and prev_meta.get("endDate") == end_d and prev_meta.get("ver") == 2:
            cached_items = [x for x in old_by_evkey.get(ev_key, []) if int(x.get("endAtMs") or 0) > now_ms]
            next_events.extend(cached_items)
            next_scanned[ev_key] = prev_meta
            continue

        time.sleep(1.0)
        d_raw = http_get_curl(url, timeout=20, tries=3)
        fetched_cnt += 1
        if not d_raw:
            # 일시 네트워크 오류 시 이전 캐시 중 미만료 항목 유지
            cached_items = [x for x in old_by_evkey.get(ev_key, []) if int(x.get("endAtMs") or 0) > now_ms]
            next_events.extend(cached_items)
            if prev_meta:
                next_scanned[ev_key] = prev_meta
            continue

        page_html = d_raw.decode("utf-8", "replace")
        b_start = page_html.find('<div class="view_content">')
        b_end = page_html.find('<div class="view_btn">')
        if b_end < b_start:
            b_end = page_html.find('<div class="board_btn')
        body_html = page_html[b_start + len('<div class="view_content">'):b_end] if b_start >= 0 and b_end > b_start else page_html
        plain = html_to_plain_lines(body_html)
        parsed = extract_timed_events_from_text(ev_key, title, url, start_d, end_d, plain)
        for item in parsed:
            item["_evKey"] = ev_key
        next_events.extend(parsed)
        next_scanned[ev_key] = {"title": title, "endDate": end_d, "url": url, "count": len(parsed), "ver": 2}
        if parsed:
            print(f"  + [시간제 숙제] {format_star_event_header(end_d, title)} ({len(parsed)}개 항목)")

    # 최종 만료 항목 자동 삭제 (endAtMs <= now_ms 즉시 제거)
    alive_events = [x for x in next_events if int(x.get("endAtMs") or 0) > now_ms]
    alive_events.sort(key=lambda x: (int(x.get("endAtMs") or 0), str(x.get("parentTitle") or ""), str(x.get("id") or "")))

    sig_basis = [(x.get("id"), x.get("endDate"), x.get("parentTitle"), x.get("scheduleLabel")) for x in alive_events]
    sig = hashlib.sha1(json.dumps(sig_basis, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]
    old_sig = str(old_timed.get("sig") or "")
    changed = (sig != old_sig) or (fetched_cnt > 0 and len(alive_events) != len(old_events))

    # 고유 ★MM월 DD일까지 이벤트★ ㅇㅇㅇ이벤트/축제 헤더 목록
    seen_hdr = set()
    headers = []
    for x in alive_events:
        hdr = format_star_event_header(x.get("endDate"), x.get("parentTitle"))
        if hdr not in seen_hdr:
            seen_hdr.add(hdr)
            headers.append(hdr)

    payload = {
        "version": 1,
        "updatedAt": now_dt.strftime("%Y-%m-%d %H:%M"),
        "cycleKey": cycle_key,
        "sig": sig,
        "headers": headers,
        "scannedEvents": next_scanned,
        "events": alive_events,
    }
    return payload, changed


def append_sync_log(line):
    log_p = os.path.join(OUT, "sync.log")
    lines = []
    if os.path.isfile(log_p):
        try:
            lines = open(log_p, encoding="utf-8").read().splitlines()[-39:]
        except OSError:
            lines = []
    lines.append(line)
    try:
        open(log_p, "w", encoding="utf-8", newline="\n").write("\n".join(lines) + "\n")
    except OSError:
        pass


def push_to_github_pages_repo_if_configured(out_dir, changed_total, summary_line):
    cfg_path = os.path.join(HERE, "tw_info_github_sync.json")
    if not os.path.isfile(cfg_path):
        return
    try:
        cfg = json.loads(open(cfg_path, encoding="utf-8").read())
        repo_dir = str(cfg.get("repoDir") or "").strip()
        git_bin = str(cfg.get("gitBin") or "git").strip()
        if not repo_dir or not os.path.isdir(os.path.join(repo_dir, ".git")):
            return
        if changed_total <= 0:
            return
        dst_info = os.path.join(repo_dir, "public", "tw_info")
        os.makedirs(dst_info, exist_ok=True)
        for root_p, _, files in os.walk(out_dir):
            rel = os.path.relpath(root_p, out_dir)
            t_dir = dst_info if rel == "." else os.path.join(dst_info, rel)
            os.makedirs(t_dir, exist_ok=True)
            for fn in files:
                if fn.endswith(".part") or fn == "sync.log":
                    continue
                src_f = os.path.join(root_p, fn)
                dst_f = os.path.join(t_dir, fn)
                if not os.path.isfile(dst_f) or os.path.getsize(src_f) != os.path.getsize(dst_f) or int(os.path.getmtime(src_f)) > int(os.path.getmtime(dst_f)):
                    shutil.copy2(src_f, dst_f)
        env = os.environ.copy()
        if os.name == "nt":
            extra = [r"C:\Program Files\Git\cmd", r"C:\Program Files\GitHub CLI"]
            env["PATH"] = os.pathsep.join(extra + [env.get("PATH", "")])
        kwargs = {"cwd": repo_dir, "capture_output": True, "timeout": 90, "env": env}
        if os.name == "nt":
            kwargs["creationflags"] = 0x08000000
        subprocess.run([git_bin, "pull", "--rebase", "--autostash"], **kwargs)
        subprocess.run([git_bin, "add", "public/tw_info"], **kwargs)
        st = subprocess.run([git_bin, "diff", "--cached", "--quiet"], **kwargs)
        if st.returncode != 0:
            subprocess.run([git_bin, "commit", "-m", f"auto-sync: {summary_line}"], **kwargs)
            subprocess.run([git_bin, "push"], **kwargs)
            print("  [GitHub Pages] 변경 사항 자동 푸시 완료")
    except Exception as e:  # noqa: BLE001
        print(f"  [GitHub Pages] 푸시 건너뜀: {e}")


def main():
    global OUT
    ap = argparse.ArgumentParser()
    ap.add_argument("--nexon", action="store_true", help="테일즈DB 건너뛰고 넥슨 공홈에서만 빠르게 확인")
    ap.add_argument("--out-dir", default="", help="출력 tw_info 폴더 경로 (기본: 원본/tw_info)")
    args = ap.parse_args()
    if args.out_dir:
        OUT = os.path.abspath(args.out_dir)
    os.makedirs(OUT, exist_ok=True)

    old_p = read_js_var(os.path.join(OUT, "patch_index.js"), "__TW_INFO_PATCH_INDEX__") or {"version": 1, "posts": []}
    old_ps = read_js_var(os.path.join(OUT, "patch_search.js"), "__TW_INFO_PATCH_SEARCH__") or {}
    old_n = read_js_var(os.path.join(OUT, "notice_index.js"), "__TW_INFO_NOTICE_INDEX__") or {"version": 1, "notices": []}
    old_ns = read_js_var(os.path.join(OUT, "notice_search.js"), "__TW_INFO_NOTICE_SEARCH__") or {}
    old_d = read_js_var(os.path.join(OUT, "devnote_index.js"), "__TW_INFO_DEVNOTE_INDEX__") or {"version": 1, "devnotes": []}
    old_ds = read_js_var(os.path.join(OUT, "devnote_search.js"), "__TW_INFO_DEVNOTE_SEARCH__") or {}
    old_e = read_js_var(os.path.join(OUT, "event_index.js"), "__TW_INFO_EVENT_INDEX__") or {"version": 1, "events": []}
    old_te = read_js_var(os.path.join(OUT, "timed_events.js"), "__TW_INFO_TIMED_EVENTS__") or {"version": 1, "events": [], "scannedEvents": {}}
    old_meta = read_js_var(os.path.join(OUT, "meta.js"), "__TW_INFO_META__") or {}

    posts_by_id = {int(p["id"]): p for p in old_p.get("posts", []) if "id" in p}
    notices_by_id = {int(n["id"]): n for n in old_n.get("notices", []) if "id" in n}
    devnotes_by_id = {int(d["id"]): d for d in old_d.get("devnotes", []) if "id" in d}
    events_by_id = {int(e["id"]): e for e in old_e.get("events", []) if "id" in e}

    tdb_chg = 0
    if not args.nexon:
        tdb_chg = sync_from_talesdb(posts_by_id, old_ps, events_by_id)

    p_add, p_upd = sync_nexon_updates(posts_by_id, old_ps)
    n_add, n_upd = sync_nexon_notices(notices_by_id, old_ns)
    d_add, d_upd = sync_nexon_devnotes(devnotes_by_id, old_ds)
    e_add, e_upd = sync_nexon_events(events_by_id)
    timed_payload, te_chg = sync_nexon_timed_events(events_by_id, old_te)

    now_str = kst_now().strftime("%Y-%m-%d %H:%M")
    posts_sorted = sorted(posts_by_id.values(), key=lambda x: int(x["id"]), reverse=True)
    notices_sorted = sorted(notices_by_id.values(), key=lambda x: (1 if x.get("pin") else 0, int(x["id"])), reverse=True)
    notices_by_newest = sorted(notices_by_id.values(), key=lambda x: int(x["id"]), reverse=True)
    devnotes_sorted = sorted(devnotes_by_id.values(), key=lambda x: int(x["id"]), reverse=True)
    events_sorted = sorted(events_by_id.values(), key=lambda x: (x.get("start", ""), int(x["id"])), reverse=True)

    changed_total = tdb_chg + p_add + p_upd + n_add + n_upd + d_add + d_upd + e_add + e_upd + (1 if te_chg else 0)
    need_write = (changed_total > 0) or (not os.path.isfile(os.path.join(OUT, "meta.js"))) or (not os.path.isfile(os.path.join(OUT, "notice_index.js"))) or (not os.path.isfile(os.path.join(OUT, "devnote_index.js"))) or (not os.path.isfile(os.path.join(OUT, "timed_events.js")))

    if need_write:
        if tdb_chg or p_add or p_upd or not os.path.isfile(os.path.join(OUT, "patch_index.js")):
            write_js(os.path.join(OUT, "patch_index.js"), js_assign("__TW_INFO_PATCH_INDEX__", {"version": 1, "snapshotAt": now_str, "posts": posts_sorted}))
            write_js(os.path.join(OUT, "patch_search.js"), js_assign("__TW_INFO_PATCH_SEARCH__", old_ps))
        if n_add or n_upd or not os.path.isfile(os.path.join(OUT, "notice_index.js")):
            write_js(os.path.join(OUT, "notice_index.js"), js_assign("__TW_INFO_NOTICE_INDEX__", {"version": 1, "snapshotAt": now_str, "notices": notices_sorted}))
            write_js(os.path.join(OUT, "notice_search.js"), js_assign("__TW_INFO_NOTICE_SEARCH__", old_ns))
        if d_add or d_upd or not os.path.isfile(os.path.join(OUT, "devnote_index.js")):
            write_js(os.path.join(OUT, "devnote_index.js"), js_assign("__TW_INFO_DEVNOTE_INDEX__", {"version": 1, "snapshotAt": now_str, "devnotes": devnotes_sorted}))
            write_js(os.path.join(OUT, "devnote_search.js"), js_assign("__TW_INFO_DEVNOTE_SEARCH__", old_ds))
        if tdb_chg or e_add or e_upd or not os.path.isfile(os.path.join(OUT, "event_index.js")):
            write_js(os.path.join(OUT, "event_index.js"), js_assign("__TW_INFO_EVENT_INDEX__", {"version": 1, "snapshotAt": now_str, "events": events_sorted}))
        if te_chg or not os.path.isfile(os.path.join(OUT, "timed_events.js")):
            write_js(os.path.join(OUT, "timed_events.js"), js_assign("__TW_INFO_TIMED_EVENTS__", timed_payload))

    prev_seq = int(old_meta.get("seq", 0) or 0)
    new_seq = int(time.time() * 1000) if (changed_total > 0 or prev_seq == 0) else prev_seq
    meta_obj = {
        "seq": new_seq,
        "checkedAt": now_str,
        "updatedAt": now_str if (changed_total > 0 or not old_meta.get("updatedAt")) else old_meta.get("updatedAt", now_str),
        "patchMaxId": int(posts_sorted[0]["id"]) if posts_sorted else 0,
        "patchCount": len(posts_sorted),
        "latestPatchTitle": posts_sorted[0]["title"] if posts_sorted else "",
        "noticeMaxId": int(notices_by_newest[0]["id"]) if notices_by_newest else 0,
        "noticeCount": len(notices_sorted),
        "latestNoticeTitle": notices_by_newest[0]["title"] if notices_by_newest else "",
        "devnoteMaxId": int(devnotes_sorted[0]["id"]) if devnotes_sorted else 0,
        "devnoteCount": len(devnotes_sorted),
        "latestDevnoteTitle": devnotes_sorted[0]["title"] if devnotes_sorted else "",
        "eventMaxId": max((int(e["id"]) for e in events_sorted), default=0),
        "eventCount": len(events_sorted),
        "latestEventTitle": max(events_sorted, key=lambda e: int(e["id"]))["title"] if events_sorted else "",
        "timedEventCount": len(timed_payload.get("events") or []),
        "timedEventSig": timed_payload.get("sig", ""),
        "timedEventHeaders": timed_payload.get("headers") or [],
    }
    write_js(os.path.join(OUT, "meta.js"), js_assign("__TW_INFO_META__", meta_obj))

    summary = f"[{now_str}] 패치 +{p_add}/~{p_upd} ({len(posts_sorted)}), 공지 +{n_add}/~{n_upd} ({len(notices_sorted)}), 개발노트 +{d_add}/~{d_upd} ({len(devnotes_sorted)}), 이벤트 +{e_add}/~{e_upd} ({len(events_sorted)}), 시간제숙제 {len(timed_payload.get('events') or [])}건"
    append_sync_log(summary)
    print(summary)
    if not args.out_dir:
        push_to_github_pages_repo_if_configured(OUT, changed_total, summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
