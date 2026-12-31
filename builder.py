# -*- coding: utf-8 -*-
"""pSEO 정적 HTML 사이트 생성기 (builder.py).

품질 게이트를 통과한 마크다운(output/*.md)을 그대로 받아, 외부 라이브러리 없이
배포 가능한 정적 사이트(site/)를 만든다. Node.js/npm/Astro가 필요 없다.

만들어지는 것
  site/index.html              메인(전국 하이라이트·TOP10·지역 그리드·분야 뱃지)
  site/bids/{slug}.html        상세 리포트(표·지표 카드·FAQ·출처·JSON-LD)
  site/tools/bid-calculator.html  투찰금액·낙찰하한율·보증금 계산기(calcpage.py)
  site/tools/bid-lower-limit.html 복수예가·낙찰하한가 계산기(limitpage.py)
  site/tools/bid-search.html      입찰공고 검색 페이지(searchpage.py)
  site/tools/bid-search-data.js   검색용 공고 데이터(경량 JSON)
  site/assets/style.css        공통 스타일(외부 CDN 없음, 다크모드·모바일 대응)
  site/assets/favicon.svg      파비콘
  site/sitemap.xml             사이트맵
  site/robots.txt              robots
  site/404.html                오류 페이지
  site/build.json              빌드 메타데이터

실행 예
  python3 builder.py
  python3 builder.py --site-url https://my-domain.com
  python3 builder.py --exclude-sim          # 시뮬레이션 표본을 빌드에서 제외(실서비스용)

내부 링크 규칙
  마크다운은 /bids/{slug}/ 형태를 쓰지만, 이 빌더는 {slug}.html 파일을 만든다.
  (GitHub Pages·Cloudflare Pages·python3 -m http.server 어디서든 바로 열리도록)
  따라서 렌더링 시 링크를 상대 경로 {slug}.html 로 다시 쓴다.
"""
from __future__ import annotations

import argparse
import email.utils
import html
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import quote, urlparse

import calcpage
import limitpage
import searchpage
from config import (
    BASE_DIR, KST, REGIONS, SITE_NAME, SITE_URL, SOURCE, log,
)

DOW = ["월", "화", "수", "목", "금", "토", "일"]
BUILD_MARKER = ".pseo-site"

# 검색·통계 연동 (2026-11-16)
#   GOOGLE_SITE_VERIFICATION: Google Search Console URL 접두어 속성 소유확인 메타태그 값
#   GA_MEASUREMENT_ID: Google Analytics 4 웹 스트림 측정 ID
GOOGLE_SITE_VERIFICATION = os.environ.get(
    "PSEO_GSC_VERIFICATION", "7C0MgbH_cVhMlOo1iZmqfOOvE4cN2hqTyoHaV2kJU3c")
GA_MEASUREMENT_ID = os.environ.get("PSEO_GA_ID", "G-QCGG6NJ6RD")

# 네이버 서치어드바이저 소유확인 토큰 (쉼표로 여러 개 가능).
#   1) 0cf1e5c1… : lys353525.github.io 등록 때 받은 토큰
#   2) 3f091c1d… : 커스텀 도메인 g2bbriefing.kr 등록 때 받은 토큰 (2026-12-05)
#   .env 는 gitignore 대상이라 환경이 새로 만들어져도 유지되도록 여기 기본값에 둔다.
NAVER_SITE_VERIFICATIONS = [
    v.strip() for v in os.environ.get(
        "PSEO_NAVER_VERIFICATION",
        "0cf1e5c1dc15b03c73c6ce85bd37d8e81e3bb8e0,"
        "3f091c1d3a1db9332cd28a24774b94c1e508b6ba").split(",") if v.strip()
]
NAVER_META = "".join(
    f'<meta name="naver-site-verification" content="{html.escape(v, quote=True)}">\n'
    for v in NAVER_SITE_VERIFICATIONS)


# ==========================================================================
# 1. 유틸
# ==========================================================================
def esc(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def fmt_date(value: str) -> str:
    try:
        d = datetime.strptime(str(value)[:10], "%Y-%m-%d")
    except (ValueError, TypeError):
        return str(value or "")
    return f"{d.year}년 {d.month}월 {d.day}일 ({DOW[d.weekday()]})"


def fmt_dt(value: str) -> str:
    try:
        dt = datetime.fromisoformat(str(value))
    except (ValueError, TypeError):
        return fmt_date(value)
    return f"{dt.year}년 {dt.month}월 {dt.day}일 ({DOW[dt.weekday()]}) {dt:%H:%M}"


_AMOUNT_RE = re.compile(r"([\d,]+(?:\.\d+)?)\s*(억|만|원)")


def parse_amount(text: str) -> int:
    """'630억 9,834만 원' → 63098340000 (정렬·막대그래프 계산용, 표시는 원문 유지)."""
    if not text:
        return 0
    total = 0.0
    found = False
    for number, unit in _AMOUNT_RE.findall(str(text)):
        try:
            n = float(number.replace(",", ""))
        except ValueError:
            continue
        found = True
        if unit == "억":
            total += n * 100_000_000
        elif unit == "만":
            total += n * 10_000
        elif unit == "원":
            total += n
    return int(total) if found else 0


# 주차 키: 슬러그 앞부분('2026-w47-region-seoul' → '2026-w47')
_WEEK_RE = re.compile(r"^(\d{4}-w\d{2})-")


def page_week(page: "Page") -> str:
    """페이지 슬러그에서 주차 키를 뽑는다. 없으면 빈 문자열."""
    m = _WEEK_RE.match(page.slug or "")
    return m.group(1) if m else ""


def week_label(week_key: str) -> str:
    """'2026-w47' → '2026년 47주차'."""
    m = re.fullmatch(r"(\d{4})-w(\d{2})", week_key or "")
    return f"{m.group(1)}년 {int(m.group(2))}주차" if m else (week_key or "")


def latest_per_group(pages: list["Page"], key) -> dict:
    """그룹(지역명·분야명 등)마다 가장 최신 주차 1건만 남긴다.

    같은 지역의 w45·w46·w47 리포트가 모두 있어도 메인 카드에는 하나만 노출되도록,
    (주차, 갱신시각)이 가장 큰 페이지를 고른다. 과거 주차 HTML 파일 자체는 그대로 둔다.
    """
    best: dict = {}
    for p in pages:
        k = key(p)
        cur = best.get(k)
        if cur is None or (page_week(p), p.updated or "") > (page_week(cur), cur.updated or ""):
            best[k] = p
    return best


def parse_percent(text: str) -> Optional[float]:
    m = re.search(r"([+-]?\d+(?:\.\d+)?)\s*%", str(text or ""))
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def delta_chip(text: str, extra_class: str = "") -> str:
    """증감 문자열을 색이 있는 칩으로. 상승=붉은색, 하락=푸른색(한국 금융 관행)."""
    raw = (text or "").strip()
    if not raw or raw in ("—", "-", "비교 불가"):
        return f'<span class="delta flat{extra_class}">—</span>'
    pct = parse_percent(raw)
    tone = "flat"
    if pct is not None:
        tone = "up" if pct > 0 else ("down" if pct < 0 else "flat")
    return f'<span class="delta {tone}{extra_class}">{esc(raw)}</span>'


def _num_class(text: str, first_col: bool = False) -> str:
    """표 셀 정렬용. 숫자로 읽히는 값만 오른쪽 정렬한다.

    첫 열은 순위(1, 2, 3…)일 때만 숫자로 본다 — 금액 구간 라벨('1억 원 미만')이나
    날짜('11월 3일')는 왼쪽 정렬을 유지해야 읽기 쉽다.
    """
    s = (text or "").strip()
    if not s or not re.match(r"^[+-]?\d", s):
        return ""
    if first_col:
        return "num rank-cell" if re.fullmatch(r"\d{1,3}", s) else ""
    if "월" in s and "일" in s:
        return ""
    return "num"


# ==========================================================================
# 2. Frontmatter / 마크다운 파서
# ==========================================================================
def _scalar(raw: str):
    raw = raw.strip()
    if raw.startswith('"') and raw.endswith('"'):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return raw.strip('"')
    if raw.startswith("'") and raw.endswith("'"):
        return raw[1:-1]
    if raw in ("null", "~", ""):
        return None
    if raw == "true":
        return True
    if raw == "false":
        return False
    return raw


def parse_frontmatter(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    raw = text[3:end]
    data: dict = {}
    key: Optional[str] = None
    for line in raw.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        stripped = line.strip()
        if stripped.startswith("- ") and key:
            data.setdefault(key, [])
            if isinstance(data[key], list):
                data[key].append(_scalar(stripped[2:]))
            continue
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        k = k.strip()
        v = v.strip()
        if v == "":
            key = k
            data[k] = []
        else:
            key = None
            data[k] = _scalar(v)
    body = text[end + 4:]
    return data, body.lstrip("\n")


_BLOCK_START = re.compile(r"^(#{2,6}\s|>\s?|\||[-*]\s|\d+\.\s|<script|<div|<table|```|---\s*$)")


def _split_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def parse_blocks(body: str) -> list[tuple[str, object]]:
    """마크다운 본문 → 블록 리스트.

    블록 종류: ('h2'|'h3'|'h4'|'p'|'quote'|'ul'|'ol'|'table'|'html'|'hr', 값)
    표 값은 dict(headers=[...], rows=[[...]]) 이다.
    """
    lines = body.split("\n")
    blocks: list[tuple[str, object]] = []
    i, n = 0, len(lines)

    while i < n:
        line = lines[i]
        if not line.strip():
            i += 1
            continue

        m = re.match(r"^(#{2,6})\s+(.*)$", line)
        if m:
            level = len(m.group(1))
            kind = {2: "h2", 3: "h3", 4: "h4"}.get(level, "h4")
            blocks.append((kind, m.group(2).strip()))
            i += 1
            continue

        if line.lstrip().startswith("<script"):
            buf = [line]
            while "</script>" not in buf[-1] and i + 1 < n:
                i += 1
                buf.append(lines[i])
            blocks.append(("html", "\n".join(buf)))
            i += 1
            continue

        if line.lstrip().startswith(("<div", "<table", "<figure", "<p class")):
            buf = [line]
            while i + 1 < n and lines[i + 1].strip():
                i += 1
                buf.append(lines[i])
            blocks.append(("html", "\n".join(buf)))
            i += 1
            continue

        if line.strip() in ("---", "***", "___"):
            blocks.append(("hr", ""))
            i += 1
            continue

        if line.lstrip().startswith(">"):
            buf = []
            while i < n and lines[i].lstrip().startswith(">"):
                buf.append(lines[i].lstrip()[1:].strip())
                i += 1
            blocks.append(("quote", " ".join(x for x in buf if x)))
            continue

        if line.lstrip().startswith("|"):
            rows = []
            while i < n and lines[i].lstrip().startswith("|"):
                rows.append(_split_row(lines[i]))
                i += 1
            if len(rows) >= 2 and all(re.fullmatch(r":?-{3,}:?", c or "-") for c in rows[1]):
                headers = rows[0]
                body_rows = [r for r in rows[2:] if any(c.strip() for c in r)]
                width = len(headers)
                body_rows = [r + [""] * (width - len(r)) if len(r) < width else r[:width]
                             for r in body_rows]
                blocks.append(("table", {"headers": headers, "rows": body_rows}))
            else:
                for r in rows:
                    blocks.append(("p", " | ".join(r)))
            continue

        if re.match(r"^\s*[-*]\s+", line):
            items = []
            while i < n and re.match(r"^\s*[-*]\s+", lines[i]):
                items.append(re.sub(r"^\s*[-*]\s+", "", lines[i]).strip())
                i += 1
            blocks.append(("ul", items))
            continue

        if re.match(r"^\s*\d+\.\s+", line):
            items = []
            while i < n and re.match(r"^\s*\d+\.\s+", lines[i]):
                items.append(re.sub(r"^\s*\d+\.\s+", "", lines[i]).strip())
                i += 1
            blocks.append(("ol", items))
            continue

        buf = [line.strip()]
        i += 1
        while i < n and lines[i].strip() and not _BLOCK_START.match(lines[i].strip()):
            buf.append(lines[i].strip())
            i += 1
        blocks.append(("p", " ".join(buf)))

    return blocks


# ---- 인라인 -----------------------------------------------------------------
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_CODE_RE = re.compile(r"`([^`]+)`")


def rewrite_url(url: str, page: Optional["Page"], for_index: bool = False) -> str:
    """/bids/{slug}/ → 상대 .html 경로(배포·로컬 어디서나 동작)."""
    if url.startswith("/bids/"):
        slug = url[len("/bids/"):].strip("/")
        if slug:
            return f"bids/{slug}.html" if for_index else f"{slug}.html"
    if url == "/":
        return "index.html" if not for_index else "index.html"
    return url


def inline(text: str, page: Optional["Page"] = None, for_index: bool = False) -> str:
    """마크다운 인라인(링크·굵게·코드) → HTML. 먼저 이스케이프한 뒤 변환한다."""
    out = html.escape(text, quote=False)

    def link(m: re.Match) -> str:
        label, url = m.group(1), m.group(2)
        url = html.unescape(url)
        target = rewrite_url(url, page, for_index)
        if re.match(r"^https?:", target):
            return (f'<a href="{esc(target)}" rel="noopener noreferrer" '
                    f'target="_blank">{label}</a>')
        return f'<a href="{esc(target)}">{label}</a>'

    out = _LINK_RE.sub(link, out)
    out = _BOLD_RE.sub(r"<strong>\1</strong>", out)
    out = _CODE_RE.sub(r"<code>\1</code>", out)
    return out


# ==========================================================================
# 3. 페이지 모델
# ==========================================================================
@dataclass
class Page:
    slug: str
    title: str
    description: str
    pub: str
    updated: str
    tags: list
    category: str
    scope: str
    region: str
    field_name: Optional[str]
    as_of: str
    window_start: str
    window_end: str
    source: str
    source_url: str
    data_mode: str
    blocks: list = field(default_factory=list)
    ld_json: str = ""
    body_chars: int = 0

    @property
    def is_sim(self) -> bool:
        return self.data_mode != "live"

    @property
    def window_label(self) -> str:
        if not (self.window_start and self.window_end):
            return ""
        try:
            s = datetime.strptime(self.window_start[:10], "%Y-%m-%d")
            e = datetime.strptime(self.window_end[:10], "%Y-%m-%d")
        except ValueError:
            return ""
        if s.year == e.year and s.month == e.month:
            return f"{s.year}년 {s.month}월 {s.day}일 ~ {e.day}일 ({DOW[e.weekday()]})"
        if s.year == e.year:
            return (f"{s.year}년 {s.month}월 {s.day}일 ~ "
                    f"{e.month}월 {e.day}일 ({DOW[e.weekday()]})")
        return f"{fmt_date(self.window_start)} ~ {fmt_date(self.window_end)}"

    def metrics(self) -> dict:
        """'핵심 지표 요약' 표를 {지표: {value, prev, delta}} 로."""
        for kind, val in self.blocks:
            if kind == "table" and val["headers"] and "지표" in val["headers"][0]:
                out = {}
                for row in val["rows"]:
                    if len(row) >= 4:
                        out[row[0]] = {"value": row[1], "prev": row[2], "delta": row[3]}
                    elif len(row) >= 2:
                        out[row[0]] = {"value": row[1], "prev": "", "delta": ""}
                return out
        return {}

    def table_in_section(self, section_needle: str) -> Optional[dict]:
        inside = False
        for kind, val in self.blocks:
            if kind == "h2":
                inside = section_needle in val
                continue
            if inside and kind == "table":
                return val
        return None


def load_pages(output_dir: Path, verbose: bool = False) -> tuple[list[Page], list[str]]:
    pages: list[Page] = []
    problems: list[str] = []
    for md in sorted(output_dir.glob("*.md")):
        text = md.read_text(encoding="utf-8")
        fm, body = parse_frontmatter(text)
        if not fm.get("title") or not fm.get("slug"):
            problems.append(f"{md.name}: frontmatter(title/slug) 없음 — 건너뜀")
            continue
        blocks = parse_blocks(body)
        ld_json = ""
        clean_blocks = []
        for kind, val in blocks:
            if kind == "html" and "application/ld+json" in str(val):
                raw = str(val)
                start = raw.find(">", raw.find("<script")) + 1
                end = raw.rfind("</script>")
                ld_json = raw[start:end].strip() if end > start else ""
                continue
            clean_blocks.append((kind, val))
        page = Page(
            slug=str(fm.get("slug")),
            title=str(fm.get("title")),
            description=str(fm.get("description") or ""),
            pub=str(fm.get("pubDate") or fm.get("updated") or ""),
            updated=str(fm.get("updated") or fm.get("pubDate") or ""),
            tags=[str(t) for t in (fm.get("tags") or [])],
            category=str(fm.get("category") or ""),
            scope=str(fm.get("scope") or "page"),
            region=str(fm.get("region") or "전국"),
            field_name=(str(fm["field"]) if fm.get("field") else None),
            as_of=str(fm.get("asOf") or ""),
            window_start=str(fm.get("windowStart") or ""),
            window_end=str(fm.get("windowEnd") or ""),
            source=str(fm.get("source") or SOURCE["name"]),
            source_url=str(fm.get("sourceUrl") or SOURCE["url"]),
            data_mode=str(fm.get("dataMode") or "sim"),
            blocks=clean_blocks,
            ld_json=ld_json,
            body_chars=len(body),
        )
        pages.append(page)
        if verbose:
            print(f"  · {md.name} → {page.slug} ({len(clean_blocks)} blocks)")

    order = {"national": 0, "top": 1, "region": 2, "field": 3}
    pages.sort(key=lambda p: (order.get(p.scope, 9), -parse_amount(
        (p.metrics().get("총 배정예산") or {}).get("value", "")), p.slug))
    return pages, problems


# ==========================================================================
# 4. 공통 조각
# ==========================================================================
def brand_mark(size: int = 34) -> str:
    return (
        f'<svg class="brand-mark" width="{size}" height="{size}" viewBox="0 0 64 64" '
        f'aria-hidden="true" focusable="false"><rect width="64" height="64" rx="16" fill="#3182F6"/>'
        '<rect x="15" y="35" width="8" height="16" rx="4" fill="#ffffff"/>'
        '<rect x="28" y="25" width="8" height="26" rx="4" fill="#CFE1FD"/>'
        '<rect x="41" y="15" width="8" height="36" rx="4" fill="#ffffff"/></svg>'
    )


def head_html(*, title: str, description: str, canonical: str, root: str,
              is_article: bool = False, extra: str = "", ld: str = "") -> str:
    og_type = "article" if is_article else "website"
    parsed = urlparse(canonical)
    feed_url = (f"{parsed.scheme}://{parsed.netloc}/feed.xml" if parsed.scheme
                else f"{SITE_URL}/feed.xml")
    return f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{NAVER_META}<meta name="google-site-verification" content="{GOOGLE_SITE_VERIFICATION}">
<link rel="alternate" type="application/rss+xml" title="{esc(SITE_NAME)} RSS" href="{esc(feed_url)}">
<title>{esc(title)}</title>
<meta name="description" content="{esc(description)}">
<link rel="canonical" href="{esc(canonical)}">
<meta name="robots" content="index,follow,max-image-preview:large">
<meta name="theme-color" content="#3182F6">
<meta property="og:type" content="{og_type}">
<meta property="og:site_name" content="{esc(SITE_NAME)}">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(description)}">
<meta property="og:url" content="{esc(canonical)}">
<meta property="og:locale" content="ko_KR">
<meta name="twitter:card" content="summary">
<meta name="twitter:title" content="{esc(title)}">
<meta name="twitter:description" content="{esc(description)}">
<link rel="icon" href="{root}assets/favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="{root}assets/style.css">
<script async src="https://www.googletagmanager.com/gtag/js?id={GA_MEASUREMENT_ID}"></script>
<script>
window.dataLayer = window.dataLayer || [];
function gtag(){{dataLayer.push(arguments);}}
gtag('js', new Date());
gtag('config', '{GA_MEASUREMENT_ID}');
</script>
{extra}{ld}
</head>"""


def site_header(root: str, active: str = "") -> str:
    def cls(key: str) -> str:
        return ' class="on"' if key == active else ""

    return f"""<a class="skip" href="#main">본문 바로가기</a>
<header class="site-head">
  <div class="wrap head-inner">
    <a class="brand" href="{root}index.html">
      {brand_mark()}
      <span class="brand-text"><strong>{esc(SITE_NAME)}</strong><small>나라장터 입찰공고 주간 동향</small></span>
    </a>
    <nav class="site-nav" aria-label="주요 메뉴">
      <a href="{root}index.html#highlight"{cls('national')}>전국 브리핑</a>
      <a href="{root}{searchpage.TOOL_PATH}"{cls('search')}>공고 검색</a>
      <a href="{root}index.html#top10"{cls('top')}>예산 TOP 10</a>
      <a href="{root}index.html#regions"{cls('region')}>지역별</a>
      <a href="{root}index.html#fields"{cls('field')}>분야별</a>
      <a href="{root}{calcpage.TOOL_PATH}"{cls('calc')}>입찰 계산기</a>
      <a href="{root}{limitpage.TOOL_PATH}"{cls('lower')}>복수예가 계산기</a>
      <a href="{root}index.html#about">자동화</a>
    </nav>
  </div>
</header>"""


def site_footer(root: str, built_at: str, pages: int, sim: bool) -> str:
    note = ("이 사이트의 현재 데이터는 API 키 없이 생성한 <b>시뮬레이션 표본</b>입니다. "
            "실제 입찰공고가 아닙니다." if sim else
            "수치는 공공데이터 원본 필드에서 코드로 계산했습니다. 투자·입찰 판단의 최종 근거는 "
            "나라장터 원문 공고를 확인하세요.")
    return f"""<footer class="site-foot">
  <div class="wrap foot-inner">
    <div class="foot-brand">
      {brand_mark(28)}
      <div><strong>{esc(SITE_NAME)}</strong>
      <p>지역·분야별 나라장터 입찰공고 동향을 매일 자동으로 정리합니다.</p></div>
    </div>
    <div class="foot-meta">
      <p>데이터 출처: <a href="{esc(SOURCE['url'])}" rel="noopener" target="_blank">{esc(SOURCE['name'])}</a></p>
      <p>리포트 {pages}장 · 최근 빌드 {esc(fmt_dt(built_at))}</p>
      <p><a href="{root}sitemap.xml">사이트맵</a> · <a href="{root}index.html#archive">지난 주차</a> · <a href="{root}index.html">홈</a></p>
    </div>
  </div>
  <div class="wrap foot-note"><p>{note}</p></div>
</footer>"""


# ==========================================================================
# 5. 상세 페이지
# ==========================================================================
STAT_SECTIONS = ("핵심 지표 요약", "상위 공고 한눈에")


def render_table(table: dict, page: Page, for_index: bool = False) -> str:
    headers = table["headers"]
    rows = table["rows"]
    head = "".join(f'<th scope="col">{inline(h, page, for_index)}</th>' for h in headers)
    body = []
    for row in rows:
        cells = []
        for idx, cell in enumerate(row):
            klass = _num_class(cell, first_col=(idx == 0))
            attr = f' class="{klass}"' if klass else ""
            cells.append(f"<td{attr}>{inline(cell, page, for_index)}</td>")
        body.append("<tr>" + "".join(cells) + "</tr>")
    return (f'<div class="table-wrap"><table class="data-table"><thead><tr>{head}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div>')


def stat_cards(table: dict, page: Page) -> str:
    headers = table["headers"]
    wide = len(headers) >= 4
    cards = []
    for row in table["rows"]:
        if wide:
            label, value, prev, delta = row[0], row[1], row[2], row[3]
            sub = (f'<span class="stat-prev">지난 기간 {esc(prev)}</span>'
                   if prev and prev not in ("—", "-") else "")
            cards.append(f"""<div class="stat">
  <p class="stat-label">{esc(label)}</p>
  <p class="stat-value">{inline(value)}</p>
  <p class="stat-sub">{sub}{delta_chip(delta)}</p>
</div>""")
        else:
            label, value = row[0], row[1]
            cards.append(f"""<div class="stat">
  <p class="stat-label">{esc(label)}</p>
  <p class="stat-value">{inline(value)}</p>
</div>""")
    return f'<div class="stat-grid">{"".join(cards)}</div>'


def render_faq(section: list[tuple[str, object]], page: Page) -> str:
    items = []
    question = None
    answer: list[str] = []

    def flush():
        nonlocal question, answer
        if question is None:
            return
        body = "".join(answer)
        items.append(f"""<details class="faq-item">
  <summary><span class="q">{inline(question, page)}</span></summary>
  <div class="a">{body}</div>
</details>""")
        question, answer = None, []

    for kind, val in section:
        if kind == "h3":
            flush()
            question = str(val)
        elif kind == "p":
            answer.append(f"<p>{inline(str(val), page)}</p>")
        elif kind == "ul":
            answer.append("<ul>" + "".join(f"<li>{inline(v, page)}</li>" for v in val) + "</ul>")
        elif kind == "table":
            answer.append(render_table(val, page))
        elif kind == "h4":
            answer.append(f"<h4>{inline(str(val), page)}</h4>")
    flush()
    return "".join(items)


def render_source(section: list[tuple[str, object]], page: Page) -> str:
    blocks = []
    for kind, val in section:
        if kind == "ul":
            items = []
            for item in val:
                text = str(item)
                if "시뮬레이션" in text or "표본" in text:
                    items.append(f'<li class="warn">{inline(text, page)}</li>')
                else:
                    items.append(f"<li>{inline(text, page)}</li>")
            blocks.append('<ul class="source-list">' + "".join(items) + "</ul>")
        elif kind == "p":
            blocks.append(f"<p>{inline(str(val), page)}</p>")
        elif kind == "table":
            blocks.append(render_table(val, page))
    return f'<div class="source-box">{"".join(blocks)}</div>'


def render_related(section: list[tuple[str, object]], page: Page) -> str:
    cards = []
    for kind, val in section:
        if kind != "ul":
            continue
        for item in val:
            text = str(item)
            m = re.fullmatch(r"\[([^\]]+)\]\(([^)\s]+)\)", text.strip())
            if m:
                cards.append(f'<a class="rel-card" href="{esc(rewrite_url(m.group(2), page))}">'
                             f'<span>{esc(m.group(1))}</span><i aria-hidden="true">→</i></a>')
            else:
                cards.append(f'<span class="rel-card">{inline(text, page)}</span>')
    return f'<div class="rel-grid">{"".join(cards)}</div>'


def render_section(sid: str, title: str, section: list[tuple[str, object]], page: Page) -> str:
    inner: list[str] = []
    toc_title = title

    if any(key in title for key in STAT_SECTIONS):
        table = next((v for k, v in section if k == "table"), None)
        if table:
            inner.append(stat_cards(table, page))
        for kind, val in section:
            if kind == "table":
                continue
            inner.append(render_block(kind, val, page))
    elif "자주 묻는 질문" in title:
        inner.append(render_faq(section, page))
    elif "출처" in title:
        inner.append(render_source(section, page))
    elif "함께 보면" in title:
        inner.append(render_related(section, page))
    elif "산출 방법" in title:
        inner.append('<div class="method-box">')
        for kind, val in section:
            inner.append(render_block(kind, val, page))
        inner.append("</div>")
    else:
        for kind, val in section:
            inner.append(render_block(kind, val, page))

    return (f'<section class="prose-sec" id="{sid}" aria-labelledby="{sid}-t">'
            f'<h2 id="{sid}-t">{inline(toc_title, page)}</h2>{"".join(inner)}</section>')


def render_block(kind: str, val, page: Page) -> str:
    if kind == "p":
        return f"<p>{inline(str(val), page)}</p>"
    if kind == "quote":
        return f'<blockquote class="callout">{inline(str(val), page)}</blockquote>'
    if kind == "ul":
        return "<ul>" + "".join(f"<li>{inline(str(v), page)}</li>" for v in val) + "</ul>"
    if kind == "ol":
        return "<ol>" + "".join(f"<li>{inline(str(v), page)}</li>" for v in val) + "</ol>"
    if kind == "table":
        return render_table(val, page)
    if kind == "h3":
        return f"<h3>{inline(str(val), page)}</h3>"
    if kind == "h4":
        return f"<h4>{inline(str(val), page)}</h4>"
    if kind == "hr":
        return "<hr>"
    if kind == "html":
        return str(val)
    return ""


def abs_url(site_url: str, rel: str) -> str:
    """'index.html#regions' → '{site_url}/#regions' (사이트 루트 기준 절대 URL)."""
    rel = rel.replace("../", "")
    if rel.startswith("index.html"):
        rel = rel[len("index.html"):]
        return f"{site_url}/{rel.lstrip('/')}"
    return f"{site_url}/{rel.lstrip('/')}"


def breadcrumb(page: Page, root: str) -> list[tuple[str, str]]:
    home = ("홈", f"{root}index.html")
    if page.scope == "region":
        return [home, ("지역별", f"{root}index.html#regions"), (page.region, "")]
    if page.scope == "field":
        return [home, ("분야별", f"{root}index.html#fields"), (page.field_name or page.region, "")]
    if page.scope == "top":
        return [home, ("예산 순위", f"{root}index.html#top10"), ("상위 10선", "")]
    return [home, ("전국 브리핑", "")]


def render_detail(page: Page, site_url: str, built_at: str, total_pages: int = 0) -> str:
    root = "../"
    canonical = f"{site_url}/bids/{page.slug}.html"
    crumbs = breadcrumb(page, root)
    crumb_html = "".join(
        (f'<a href="{esc(url)}">{esc(label)}</a><span aria-hidden="true">/</span>'
         if url else f'<span aria-current="page">{esc(label)}</span>')
        for label, url in crumbs
    )

    lead = ""
    body_blocks: list[tuple[str, object]] = []
    for kind, val in page.blocks:
        if kind == "quote" and not lead:
            lead = str(val)
            continue
        body_blocks.append((kind, val))

    # 목차 + 본문
    sections: list[str] = []
    toc: list[tuple[str, str]] = []
    sec_idx = 0
    i = 0
    pre_blocks: list[str] = []
    while i < len(body_blocks):
        kind, val = body_blocks[i]
        if kind == "h2":
            j = i + 1
            section: list[tuple[str, object]] = []
            while j < len(body_blocks) and body_blocks[j][0] != "h2":
                section.append(body_blocks[j])
                j += 1
            if "함께 보면" not in str(val):
                sec_idx += 1
                sid = f"s{sec_idx}"
                toc.append((sid, str(val)))
                sections.append(render_section(sid, str(val), section, page))
            else:
                sec_idx += 1
                sections.append(render_section(f"s{sec_idx}", str(val), section, page))
            i = j
            continue
        pre_blocks.append(render_block(kind, val, page))
        i += 1

    toc_html = "".join(f'<li><a href="#{sid}">{esc(t)}</a></li>' for sid, t in toc)
    toc_block = (f'<aside class="toc" aria-label="목차"><p class="toc-title">목차</p>'
                 f'<ol>{toc_html}</ol></aside>' if len(toc) >= 3 else "")

    sim_badge = ('<span class="badge badge-sim">시뮬레이션 표본</span>'
                 if page.is_sim else '<span class="badge badge-live">실데이터</span>')
    scopes = {"national": "전국 브리핑", "top": "예산 순위",
              "region": f"지역별 · {page.region}",
              "field": f"분야별 · {page.field_name or page.region}"}
    scope_label = scopes.get(page.scope, page.category or "리포트")

    reading = max(2, round(page.body_chars / 850))

    crumb_ld = {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": idx + 1, "name": label,
             **({"item": abs_url(site_url, url)} if url else {})}
            for idx, (label, url) in enumerate(crumbs)
        ],
    }
    ld_blocks = ""
    if page.ld_json:
        ld_blocks += f'<script type="application/ld+json">\n{page.ld_json}\n</script>\n'
    ld_blocks += (f'<script type="application/ld+json">'
                  f'{json.dumps(crumb_ld, ensure_ascii=False)}</script>\n')

    extra = (f'<meta property="article:published_time" content="{esc(page.pub)}">\n'
             f'<meta property="article:modified_time" content="{esc(page.updated)}">\n'
             f'<meta property="article:section" content="{esc(page.category)}">\n')

    head = head_html(title=f"{page.title} — {SITE_NAME}", description=page.description,
                     canonical=canonical, root=root, is_article=True, extra=extra, ld=ld_blocks)

    tags_html = "".join(f'<span class="tag">{esc(t)}</span>' for t in page.tags[:6])

    return f"""{head}
<body class="detail">
{site_header(root, page.scope)}
<main id="main">
  <div class="wrap">
    <nav class="crumbs" aria-label="위치">{crumb_html}</nav>

    <article class="article">
      <header class="article-head">
        <p class="kicker">{esc(scope_label)}</p>
        <h1>{esc(page.title)}</h1>
        <p class="article-meta">
          <span>{esc(fmt_date(page.as_of or page.updated))} 기준</span>
          <span class="dot" aria-hidden="true">·</span>
          <span>약 {reading}분</span>
          <span class="dot" aria-hidden="true">·</span>
          {sim_badge}
        </p>
        <div class="actions">
          <button type="button" class="btn" data-copy>링크 복사</button>
          <button type="button" class="btn" data-share>공유하기</button>
          <button type="button" class="btn btn-ghost" data-print>인쇄</button>
        </div>
      </header>

      {f'<p class="lead">{inline(lead, page)}</p>' if lead else ''}
      <div class="pre-blocks">{''.join(pre_blocks)}</div>

      <div class="layout{' with-toc' if toc_block else ''}">
        <div class="article-body">{''.join(sections)}</div>
        {toc_block}
      </div>

      <footer class="article-foot">
        <p class="tags">{tags_html}</p>
        <p class="article-note">이 리포트는 {esc(page.source)} 데이터를 코드로 집계해 자동 생성했습니다.
        원문 공고와 금액이 다를 수 있으니 입찰 전 나라장터 공고문을 확인하세요.</p>
        <div class="actions">
          <button type="button" class="btn" data-copy>링크 복사</button>
          <button type="button" class="btn" data-share>공유하기</button>
        </div>
      </footer>
    </article>
  </div>
</main>
{site_footer(root, built_at, total_pages, page.is_sim)}
<div class="toast" id="toast" role="status" aria-live="polite"></div>
<script>
{SHARE_JS}
</script>
</body>
</html>
"""


SHARE_JS = r"""(function () {
  var toast = document.getElementById('toast'), timer;
  function show(msg) {
    if (!toast) return;
    toast.textContent = msg; toast.classList.add('on');
    clearTimeout(timer); timer = setTimeout(function () { toast.classList.remove('on'); }, 2000);
  }
  function fallback(text) {
    var ta = document.createElement('textarea');
    ta.value = text; ta.setAttribute('readonly', '');
    ta.style.position = 'fixed'; ta.style.top = '-1000px';
    document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); show('링크를 복사했습니다'); }
    catch (e) { show('복사가 막혔습니다. 주소창의 주소를 복사해 주세요'); }
    document.body.removeChild(ta);
  }
  function copy(text) {
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(function () { show('링크를 복사했습니다'); },
                                              function () { fallback(text); });
    } else { fallback(text); }
  }
  document.addEventListener('click', function (e) {
    var el = e.target;
    while (el && el !== document.body && !(el.dataset && (el.dataset.copy !== undefined ||
           el.dataset.share !== undefined || el.dataset.print !== undefined))) { el = el.parentElement; }
    if (!el || el === document.body) return;
    if (el.dataset.copy !== undefined) { copy(window.location.href); return; }
    if (el.dataset.print !== undefined) { window.print(); return; }
    if (el.dataset.share !== undefined) {
      if (navigator.share) {
        navigator.share({ title: document.title, url: window.location.href }).catch(function () {});
      } else { copy(window.location.href); }
    }
  });
})();"""


# ==========================================================================
# 6. 메인 페이지
# ==========================================================================
def _scope_latest(pages: list[Page], scope: str) -> Optional[Page]:
    """해당 범위에서 가장 최신 주차 페이지 1건."""
    cand = [p for p in pages if p.scope == scope]
    if not cand:
        return None
    return max(cand, key=lambda p: (page_week(p), p.updated or ""))


def archive_html(pages: list[Page], latest_week: str) -> str:
    """지난 주차 리포트를 접이식 목록으로 정리한다(검색 색인·내부 링크 유지)."""
    week_keys = sorted({page_week(p) for p in pages if page_week(p)})
    old_weeks = [w for w in week_keys if not latest_week or w < latest_week]
    if not old_weeks:
        return ""

    items = []
    for wk in reversed(old_weeks):
        group = [p for p in pages if page_week(p) == wk]
        a_nat = next((p for p in group if p.scope == "national"), None)
        a_top = next((p for p in group if p.scope == "top"), None)
        a_regions = sorted((p for p in group if p.scope == "region"),
                           key=lambda p: -parse_amount(
                               (p.metrics().get("총 배정예산") or {}).get("value", "")))
        a_fields = sorted((p for p in group if p.scope == "field"),
                          key=lambda p: -parse_amount(
                              (p.metrics().get("총 배정예산") or {}).get("value", "")))

        head_links = []
        if a_nat:
            head_links.append(f'<a class="archive-link" href="bids/{esc(a_nat.slug)}.html">전국 브리핑</a>')
        if a_top:
            head_links.append(f'<a class="archive-link" href="bids/{esc(a_top.slug)}.html">예산 TOP 10</a>')

        def row(label: str, links: list[str]) -> str:
            if not links:
                return ""
            return (f'<p class="archive-row"><span class="archive-label">{label}</span>'
                    f'{"".join(links)}</p>')

        links_html = "".join([
            (f'<p class="archive-row"><span class="archive-label">요약</span>{"".join(head_links)}</p>'
             if head_links else ""),
            row("지역", [f'<a class="archive-link" href="bids/{esc(p.slug)}.html">{esc(p.region)}</a>'
                        for p in a_regions]),
            row("분야", [f'<a class="archive-link" href="bids/{esc(p.slug)}.html">'
                        f'{esc(p.field_name or p.region)}</a>' for p in a_fields]),
        ])
        counts = f"지역 {len(a_regions)} · 분야 {len(a_fields)}"
        items.append(f"""<details class="archive-item">
  <summary>
    <span class="archive-week">{esc(week_label(wk))}</span>
    <span class="archive-window">{esc(a_nat.window_label if a_nat else "")}</span>
    <span class="archive-count">{esc(counts)}</span>
  </summary>
  <div class="archive-body">{links_html}</div>
</details>""")

    return f"""  <section class="section" id="archive">
    <div class="wrap">
      <div class="section-head">
        <div>
          <h2>지난 주차 아카이브</h2>
          <p class="section-sub">이전 주차 리포트도 계속 열람할 수 있습니다. 주차를 펼치면 그 주의 지역·분야별 리포트로 이동합니다.</p>
        </div>
        <span class="section-count">{len(old_weeks)}개 주차</span>
      </div>
      <div class="archive-list">{''.join(items)}</div>
    </div>
  </section>

"""


# 아이콘 — 소프트 컬러 배지 안에 들어가는 단순 선 SVG (장식용 일러스트가 아니라 기능 표시)
_ICON_PATHS = {
    "search": '<circle cx="11" cy="11" r="7"/><path d="M20 20l-4.3-4.3"/>',
    "calculator": ('<rect x="4.5" y="3" width="15" height="18" rx="3"/><path d="M8.5 7.5h7"/>'
                   '<path d="M8.5 12h1.5M14 12h1.5M8.5 16.5h1.5M14 16.5h1.5"/>'),
    "chart": '<path d="M5 20v-8"/><path d="M12 20V4"/><path d="M19 20v-5"/><path d="M3 20h18"/>',
    "layers": ('<path d="M12 3l9 5-9 5-9-5 9-5z"/><path d="M3 13l9 5 9-5"/>'
               '<path d="M3 17.5l9 5 9-5"/>'),
}


def icon_badge(name: str, tone: str = "blue") -> str:
    """둥근 소프트 컬러 배지 + 인라인 SVG 아이콘."""
    paths = _ICON_PATHS.get(name, "")
    return (f'<span class="icon-badge icon-{tone}" aria-hidden="true">'
            f'<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" focusable="false">'
            f'{paths}</svg></span>')


def _parse_count(text: str) -> int:
    """'1,736건' → 1736 (건수 정렬·비율 계산용)."""
    m = re.search(r"[\d,]+", str(text or ""))
    return int(m.group(0).replace(",", "")) if m else 0


def index_body(pages: list[Page], site_url: str, built_at: str) -> str:
    # 메인 카드는 최신 주차 1건씩만 노출한다(과거 주차 페이지는 상세 URL로 남겨 둔다).
    week_keys = sorted({page_week(p) for p in pages if page_week(p)})
    latest_week = week_keys[-1] if week_keys else ""
    nat = _scope_latest(pages, "national")
    top = _scope_latest(pages, "top")
    # 카드는 최신 주차 페이지만. 같은 지역·분야의 과거 주차 페이지는 상세 URL·아카이브로 남긴다.
    region_all = [p for p in pages if p.scope == "region"]
    field_all = [p for p in pages if p.scope == "field"]
    region_latest = latest_per_group(region_all, lambda p: p.region)
    field_latest = latest_per_group(field_all, lambda p: p.field_name or p.region)
    regions = [p for p in region_all if page_week(p) == latest_week] or list(region_latest.values())
    fields = [p for p in field_all if page_week(p) == latest_week] or list(field_latest.values())
    week_tag = week_label(latest_week)
    sim = any(p.is_sim for p in pages)

    # --- 히어로: 핵심 한 줄 요약 -------------------------------------------
    if nat:
        m = nat.metrics()
        count = m.get("공고 건수", {})
        total = m.get("총 배정예산", {})
        soon = m.get("마감 3일 이내", {})
        hero_window = nat.window_label
        count_delta = delta_chip(count.get("delta", "")) if count.get("delta") else ""
        when_html = (f'<span class="hero-when">{esc(hero_window)} 기준</span>'
                     if hero_window else "")
        hero_summary = (
            f'<p class="hero-summary">'
            f'{when_html}'
            f'<span>공고 <b>{esc(count.get("value", ""))}</b> {count_delta}</span>'
            f'<span class="sep" aria-hidden="true">·</span>'
            f'<span>총 배정예산 <b>{esc(total.get("value", ""))}</b></span>'
            f'<span class="sep" aria-hidden="true">·</span>'
            f'<span>마감 3일 이내 <b>{esc(soon.get("value", ""))}</b></span>'
            f'</p>'
        )
    else:
        hero_summary = '<p class="hero-summary"><span>지역·분야별 나라장터 입찰공고 동향을 매일 정리해요.</span></p>'

    # --- 원클릭 인기 필터 칩 -------------------------------------------------
    quick_filters = [
        ("마감 임박", "sort=close", "hot"),
        ("시설공사", "cat=" + quote("시설공사"), ""),
        ("전기·통신", "cat=" + quote("전기·통신"), ""),
        ("정보통신·SW", "cat=" + quote("정보통신·SW"), ""),
        ("교육·행사", "cat=" + quote("교육·행사"), ""),
        ("물품·구매", "cat=" + quote("물품·구매"), ""),
        ("경남", "region=" + quote("경남"), ""),
        ("서울", "region=" + quote("서울"), ""),
    ]
    quick_chips = "".join(
        f'<a class="quick-chip{" " + cls if cls else ""}" href="tools/bid-search.html?{query}">{esc(label)}</a>'
        for label, query, cls in quick_filters)

    # --- 이번 주 분야별 입찰 분포 (실데이터 막대 차트) -------------------------
    fstats: list[tuple[int, str, str]] = []
    field_total = 0
    for p in fields:
        fm = p.metrics()
        cnt = _parse_count((fm.get("공고 건수") or {}).get("value", ""))
        field_total += cnt
        fstats.append((cnt, p.field_name or p.region, p.slug))
    fstats.sort(key=lambda t: -t[0])
    top_fields = fstats[:6]
    peak = top_fields[0][0] if top_fields else 0
    dist_colors = ["#3182F6", "#00C7AE", "#7C5CFC", "#F59E0B", "#F66570", "#22B8CF"]
    dist_rows = []
    for idx, (cnt, name, slug) in enumerate(top_fields):
        width = round(cnt / peak * 100, 1) if peak else 0
        share = (cnt / field_total * 100) if field_total else 0
        color = dist_colors[idx % len(dist_colors)]
        dist_rows.append(
            f'<li class="dist-row"><div class="dist-top">'
            f'<span class="dist-name">{esc(name)}</span>'
            f'<span class="dist-val"><b>{cnt:,}건</b> {share:.1f}%</span></div>'
            f'<div class="dist-track" aria-hidden="true"><i style="width:{width}%;background:{color}"></i></div></li>')
    top6_sum = sum(cnt for cnt, _name, _slug in top_fields)

    # 공고가 많은 지역 칩
    rstats: list[tuple[int, str]] = []
    for p in regions:
        rm = p.metrics()
        cnt = _parse_count((rm.get("공고 건수") or {}).get("value", ""))
        rstats.append((cnt, p.region))
    rstats.sort(key=lambda t: -t[0])
    region_pills = "".join(
        f'<a class="region-pill" href="tools/bid-search.html?region={quote(name)}">'
        f'<b>{esc(name)}</b> {cnt:,}건</a>'
        for cnt, name in rstats[:5])

    # --- TOP 10 ------------------------------------------------------------
    rank_cards = []
    top_section = top.table_in_section("배정예산 상위 공고") if top else None
    if top_section:
        rows = top_section["rows"][:10]
        amounts = [parse_amount(r[6] if len(r) > 6 else "") for r in rows]
        peak_amount = max(amounts) if amounts else 0
        for idx, row in enumerate(rows):
            rank = row[0] if len(row) > 0 else str(idx + 1)
            name = row[1] if len(row) > 1 else ""
            org = row[2] if len(row) > 2 else ""
            cat = row[3] if len(row) > 3 else ""
            close = row[5] if len(row) > 5 else ""
            budget = row[6] if len(row) > 6 else ""
            width = int(amounts[idx] / peak_amount * 100) if peak_amount and idx < len(amounts) else 0
            rank_cards.append(f"""<li class="rank-card">
  <span class="rank-no">{esc(rank)}</span>
  <div class="rank-body">
    <p class="rank-name">{esc(name)}</p>
    <p class="rank-meta">{esc(org)} <span class="sep" aria-hidden="true">·</span> <span class="tag">{esc(cat)}</span> <span class="sep" aria-hidden="true">·</span> 마감 {esc(close)}</p>
  </div>
  <div class="rank-amount">
    <b>{esc(budget)}</b>
    <span class="bar" aria-hidden="true"><i style="width:{width}%"></i></span>
  </div>
</li>""")

    # --- 지역 --------------------------------------------------------------
    region_cards = []
    reg_sorted = sorted(regions, key=lambda p: -parse_amount(
        (p.metrics().get("총 배정예산") or {}).get("value", "")))
    for p in reg_sorted:
        m = p.metrics()
        cnt = (m.get("공고 건수") or {}).get("value", "")
        bud = (m.get("총 배정예산") or {}).get("value", "")
        dl = (m.get("공고 건수") or {}).get("delta", "")
        region_cards.append(f"""<a class="region-card" href="bids/{esc(p.slug)}.html">
  <span class="region-top"><span class="region-name">{esc(p.region)}</span>{delta_chip(dl)}</span>
  <span class="region-line"><b>{esc(cnt)}</b> <span class="sep" aria-hidden="true">·</span> {esc(bud)}</span>
</a>""")
    current_regions = {p.region for p in regions}
    missing_bits = []
    for r in REGIONS:
        if r in current_regions:
            continue
        old = region_latest.get(r)
        if old:  # 이번 주에는 없지만 과거 주차 리포트는 있다 → 그 페이지로 연결
            missing_bits.append(f'<a href="bids/{esc(old.slug)}.html">{esc(r)}</a>'
                                f' ({esc(week_label(page_week(old)))})')
        else:
            missing_bits.append(esc(r))
    missing_html = ", ".join(missing_bits)

    # --- 분야 --------------------------------------------------------------
    field_chips = []
    for p in sorted(fields, key=lambda p: -parse_amount(
            (p.metrics().get("총 배정예산") or {}).get("value", ""))):
        m = p.metrics()
        cnt = (m.get("공고 건수") or {}).get("value", "")
        bud = (m.get("총 배정예산") or {}).get("value", "")
        field_chips.append(f"""<a class="chip" href="bids/{esc(p.slug)}.html">
  <span class="chip-name">{esc(p.field_name or p.region)}</span>
  <span class="chip-num">{esc(cnt)}</span>
  <span class="chip-budget">{esc(bud)}</span>
</a>""")

    latest = max((p.updated for p in pages), default=built_at)
    sim_note = ('<p class="sim-note"><b>시뮬레이션 표본</b> — 현재 사이트의 모든 수치는 API 키 없이 만든 '
                '표본 데이터입니다. 실제 입찰공고가 아닙니다.</p>' if sim else "")

    ld = {
        "@context": "https://schema.org",
        "@graph": [
            {"@type": "WebSite", "name": SITE_NAME, "url": f"{site_url}/",
             "inLanguage": "ko-KR", "description": "지역·분야별 나라장터 입찰공고 주간 동향 리포트",
             "publisher": {"@type": "Organization", "name": SITE_NAME}},
            {"@type": "ItemList", "name": "배정예산 상위 입찰공고",
             "itemListElement": [
                 {"@type": "ListItem", "position": i + 1,
                  "name": (r[1] if len(r) > 1 else "")}
                 for i, r in enumerate((top_section or {}).get("rows", [])[:10])]},
        ],
    }
    ld_html = f'<script type="application/ld+json">{json.dumps(ld, ensure_ascii=False)}</script>'

    title = f"{SITE_NAME} — 나라장터 입찰공고 주간 동향 리포트"
    desc = (nat.description if nat else
            "지역·분야별 나라장터 입찰공고 동향을 매일 자동으로 정리한 리포트 모음입니다.")
    head = head_html(title=title, description=desc, canonical=f"{site_url}/", root="", ld=ld_html)

    nat_link = (f'<a class="card-link" href="bids/{esc(nat.slug)}.html">전국 브리핑 보기 '
                f'<span aria-hidden="true">→</span></a>' if nat else "")

    return f"""{head}
<body class="home">
{site_header('', 'national')}
<main id="main">

  <section class="hero" id="highlight">
    <div class="wrap">
      <p class="hero-kicker">나라장터 입찰공고 · 매일 아침 자동 업데이트</p>
      <h1 class="hero-title">나라장터 공고,<br><span class="hl">3초 만에</span> 찾고 계산해요</h1>
      {hero_summary}
      <form class="search-box" action="tools/bid-search.html" method="get" role="search">
        <span class="search-icon" aria-hidden="true"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" focusable="false"><circle cx="11" cy="11" r="7"/><path d="M20 20l-4.3-4.3"/></svg></span>
        <input class="search-input" type="search" name="q" placeholder="예: 양산, 급식, 전기공사, 학교" aria-label="입찰공고 검색어" autocomplete="off">
        <button class="search-btn" type="submit">검색하기</button>
      </form>
      <div class="quick-chips" aria-label="인기 검색 조건">{quick_chips}</div>
      {sim_note}
    </div>
  </section>

  <section class="dash" aria-label="바로 써보는 도구">
    <div class="wrap dash-grid">
      <article class="dash-card mini-calc" id="miniCalc">
        <div class="card-head">
          {icon_badge('calculator', 'blue')}
          <h2 class="card-title">즉석 낙찰하한가</h2>
        </div>
        <p class="card-sub">기초금액만 넣으면 2026년 개정 공사 기준(낙찰하한율 89.745%) 낙찰하한가를 바로 보여드려요.</p>
        <div class="mini-form">
          <div class="mini-input">
            <input id="miniBase" type="text" inputmode="numeric" autocomplete="off" placeholder="기초금액을 입력하세요" aria-label="기초금액(원)">
            <span class="unit">원</span>
          </div>
          <div class="mini-chips" role="group" aria-label="기초금액 빠른 입력">
            <button type="button" class="mini-chip" data-mini-amount="100000000" aria-pressed="false">1억</button>
            <button type="button" class="mini-chip" data-mini-amount="300000000" aria-pressed="false">3억</button>
            <button type="button" class="mini-chip" data-mini-amount="500000000" aria-pressed="false">5억</button>
          </div>
        </div>
        <div class="mini-result" aria-live="polite">
          <p class="mini-result-label">낙찰하한가 (사정률 100% 기준)</p>
          <p class="mini-result-value" id="miniLower">얼마일까요?</p>
          <p class="mini-result-meta" id="miniMeta">기초금액을 입력하거나 1억·3억·5억을 눌러보세요.</p>
        </div>
        <div class="mini-foot">
          <p class="mini-note">복수예가 추첨·A값 반영은 계산기에서</p>
          <a class="card-link" href="tools/bid-lower-limit.html">자세히 계산하기 <span aria-hidden="true">→</span></a>
        </div>
      </article>

      <article class="dash-card dist-card">
        <div class="card-head">
          {icon_badge('chart', 'mint')}
          <h2 class="card-title">이번 주 분야별 입찰 분포</h2>
        </div>
        <p class="card-sub">{esc(week_tag)} 기준 · 공고 건수 상위 {len(top_fields)}개 분야</p>
        <ul class="dist-list">{''.join(dist_rows) or '<li class="empty">이번 주 분야별 데이터가 없습니다.</li>'}</ul>
        <div class="dist-regions">
          <p class="dist-regions-label">공고가 많은 지역</p>
          <div class="region-pills">{region_pills or '<span class="mini-note">지역 데이터가 없습니다.</span>'}</div>
        </div>
        <div class="mini-foot">
          <p class="mini-note">전체 {field_total:,}건 중 상위 {len(top_fields)}개 분야 {top6_sum:,}건</p>
          {nat_link}
        </div>
      </article>
    </div>
  </section>

  <section class="section" id="top10">
    <div class="wrap">
      <div class="section-head">
        <div>
          <h2>이번 주 배정예산 TOP 10</h2>
          <p class="section-sub">게시일이 집계 기간에 속하는 공고 중 배정예산이 큰 순서입니다.</p>
        </div>
        {f'<a class="section-link" href="bids/{esc(top.slug)}.html">전체 목록 <span aria-hidden="true">→</span></a>' if top else ''}
      </div>
      <ol class="rank-list">{''.join(rank_cards) or '<li class="empty">이번 기간 상위 공고가 없습니다.</li>'}</ol>
    </div>
  </section>

  <section class="section" id="regions">
    <div class="wrap">
      <div class="section-head">
        <div>
          <h2>지역별 입찰 동향</h2>
          <p class="section-sub">기관 소재지 기준으로 묶은 결과입니다. 최신 {esc(week_tag)} 리포트를 예산 규모가 큰 순서로 배치했습니다.</p>
        </div>
        <span class="section-count">{len(regions)}개 시도 · {esc(week_tag)}</span>
      </div>
      <div class="region-grid">{''.join(region_cards)}</div>
      {f'<p class="grid-note">이번 주({esc(week_tag)}) 표본이 부족해 새 리포트가 없는 지역: {missing_html}</p>' if missing_bits else ''}
    </div>
  </section>

  <section class="section" id="fields">
    <div class="wrap">
      <div class="section-head">
        <div>
          <h2>분야별 입찰 동향</h2>
          <p class="section-sub">업종명과 공고명 키워드로 분류한 참고 기준입니다(공식 통계 분류 아님). 최신 {esc(week_tag)} 기준입니다.</p>
        </div>
        <span class="section-count">{len(fields)}개 분야 · {esc(week_tag)}</span>
      </div>
      <div class="field-cloud">{''.join(field_chips)}</div>
    </div>
  </section>

  <section class="section" id="tools">
    <div class="wrap">
      <div class="section-head">
        <div>
          <h2>공고 찾기부터 투찰금액 계산까지</h2>
          <p class="section-sub">설치·로그인 없이 브라우저에서 바로 쓰는 무료 입찰 도구예요.
          입력값은 서버로 보내지 않고 방문자 기기 안에서만 계산해요.</p>
        </div>
      </div>
      <div class="tool-index">
        <article class="tool-doc">
          {icon_badge('search', 'blue')}
          <h3>입찰공고 검색</h3>
          <p>공고명·발주기관 키워드, 지역 17개 시·도, 분야(공사·용역·물품)로 지금 열려 있는
          나라장터 공고를 바로 찾습니다. 기초금액·추정가격·입찰마감일을 한눈에 보고
          버튼 하나로 투찰금액 계산까지 이어지세요.</p>
          <ul>
            <li>양산시 공사 입찰, 경남 용역 공고처럼 키워드로 바로 검색</li>
            <li>마감임박순·최신순·기초금액순 정렬과 D-day 표시</li>
            <li>공고 카드에서 투찰금액 계산기로 기초금액 자동 전달</li>
          </ul>
          <a class="btn btn-primary" href="tools/bid-search.html">공고 검색 열기 <span aria-hidden="true">→</span></a>
        </article>
        <article class="tool-doc">
          {icon_badge('calculator', 'mint')}
          <h3>투찰금액·낙찰하한율·보증금 계산기</h3>
          <p>기초금액과 사정률만 넣으면 예정가격과 투찰금액(낙찰하한가)이 바로 나옵니다.
          사정률 ±2% 구간별 비교표와 입찰보증금·계약보증금, 지급각서 대체 여부까지 한 화면에서
          확인하세요.</p>
          <ul>
            <li>사정률 0.5% 간격 구간별 투찰금액 비교</li>
            <li>낙찰하한율 프리셋(공사·물품·용역 2026 기준)</li>
            <li>입찰보증금 5%·계약보증금 10%와 지급각서 안내</li>
          </ul>
          <a class="btn btn-primary" href="tools/bid-calculator.html">계산기 열기 <span aria-hidden="true">→</span></a>
        </article>
        <article class="tool-doc">
          {icon_badge('layers', 'purple')}
          <h3>복수예가·낙찰하한가 계산기</h3>
          <p>기초금액을 넣으면 복수예비가격 15개 생성과 4개 추첨을 시뮬레이션해 예정가격(사정률)을
          산출하고, 공사·용역·물품 낙찰하한율 프리셋과 A값(순공사원가) 공식으로 낙찰하한가를
          계산합니다.</p>
          <ul>
            <li>±2%(조달청)·±3%(지방) 예비가격 15개 → 4개 추첨 → 사정률</li>
            <li>낙찰하한율 프리셋(공사·용역·물품) + A값 반영 공식</li>
            <li>사정률 -2%~+2% 구간별 낙찰하한가 표 · 표 복사 · CSV</li>
          </ul>
          <a class="btn btn-primary" href="tools/bid-lower-limit.html">복수예가 계산기 열기 <span aria-hidden="true">→</span></a>
        </article>
      </div>
    </div>
  </section>

  {archive_html(pages, latest_week)}
  <section class="section" id="about">
    <div class="wrap about">
      <div class="about-copy">
        <h2>이 사이트는 이렇게 만들어집니다</h2>
        <p>공공데이터포털의 조달청 나라장터 입찰공고정보서비스를 매일 수집해, 지역·분야별로 집계한
        리포트를 자동 발행합니다. 본문의 모든 숫자는 원본 공고 필드에서 코드로 계산하며,
        문장을 다듬는 과정에서 새 숫자를 만들지 않습니다.</p>
        <ol class="steps">
          <li><b>수집</b><span>공사·용역·물품 공고를 최근 62일 범위로 수집해 SQLite에 누적합니다.</span></li>
          <li><b>계산</b><span>건수·합계·평균·중위값·증감률·구간 분포를 룰 기반으로 계산합니다.</span></li>
          <li><b>검증</b><span>9종 품질 게이트(수치 일치·교차검증·중복·출처)를 통과한 글만 발행합니다.</span></li>
          <li><b>발행</b><span>마크다운을 정적 HTML로 빌드해 사이트맵과 함께 배포합니다.</span></li>
        </ol>
      </div>
      <aside class="about-card">
        <p class="about-card-label">최근 업데이트</p>
        <p class="about-card-value">{esc(fmt_dt(latest))}</p>
        <dl class="about-list">
          <div><dt>발행 리포트</dt><dd>{len(pages)}장</dd></div>
          <div><dt>데이터 모드</dt><dd>{'시뮬레이션 표본' if sim else '실데이터'}</dd></div>
          <div><dt>갱신 주기</dt><dd>매일 1회</dd></div>
          <div><dt>데이터 출처</dt><dd><a href="{esc(SOURCE['url'])}" rel="noopener" target="_blank">공공데이터포털</a></dd></div>
        </dl>
        <p class="about-note">빌드 {esc(fmt_dt(built_at))}</p>
      </aside>
    </div>
  </section>

</main>
{site_footer('', built_at, len(pages), sim)}
<script>{MINI_CALC_JS}</script>
</body>
</html>
"""


MINI_CALC_JS = r"""(function () {
  "use strict";
  var input = document.getElementById("miniBase");
  if (!input) { return; }
  var out = document.getElementById("miniLower");
  var meta = document.getElementById("miniMeta");
  var chips = document.querySelectorAll("[data-mini-amount]");
  var nf = new Intl.NumberFormat("ko-KR");
  var RATE = 89.745; /* 2026 개정 공사 10억 미만 낙찰하한율 — limitpage.PRESETS build[0].cur */
  function digits(v) {
    return String(v === null || v === undefined ? "" : v).replace(/[^0-9]/g, "").slice(0, 15);
  }
  function ceilWon(n) { return Math.ceil(n - 1e-6); }
  function syncChips(raw) {
    for (var i = 0; i < chips.length; i++) {
      var on = raw !== "" && chips[i].getAttribute("data-mini-amount") === raw;
      chips[i].classList.toggle("on", on);
      chips[i].setAttribute("aria-pressed", on ? "true" : "false");
    }
  }
  function calc() {
    var raw = digits(input.value);
    syncChips(raw);
    if (raw === "" || parseInt(raw, 10) <= 0) {
      out.textContent = "얼마일까요?";
      meta.textContent = "기초금액을 입력하거나 1억·3억·5억을 눌러보세요.";
      return;
    }
    var base = parseInt(raw, 10);
    var lower = ceilWon(base * RATE / 100);
    out.textContent = nf.format(lower) + "원";
    meta.textContent = "예정가격 " + nf.format(base) + "원 × 낙찰하한율 89.745% · 기초금액 대비 " +
      (lower / base * 100).toFixed(3) + "%";
  }
  input.addEventListener("input", function () {
    var raw = digits(input.value);
    input.value = raw ? nf.format(parseInt(raw, 10)) : "";
    calc();
  });
  for (var i = 0; i < chips.length; i++) {
    (function (btn) {
      btn.addEventListener("click", function () {
        var raw = digits(btn.getAttribute("data-mini-amount"));
        input.value = nf.format(parseInt(raw, 10));
        calc();
      });
    })(chips[i]);
  }
  calc();
})();"""


# ==========================================================================
# 7. 사이트맵 · 로봇 · 404 · 자산
# ==========================================================================
def write_sitemap(site_dir: Path, site_url: str, pages: list[Page], built_at: str) -> int:
    items = [f"  <url><loc>{esc(site_url)}/</loc><lastmod>{built_at[:10]}</lastmod>"
             f"<changefreq>daily</changefreq><priority>1.0</priority></url>"]
    # 실무자용 공고 검색 페이지 — 키워드·지역·마감임박으로 바로 진입하는 검색 유입의 주력
    items.append(f"  <url><loc>{esc(site_url)}/{esc(searchpage.TOOL_PATH)}</loc>"
                 f"<lastmod>{built_at[:10]}</lastmod><changefreq>daily</changefreq>"
                 f"<priority>0.9</priority></url>")
    # 실무 도구(계산기)는 매일 갱신되는 데이터 페이지가 아니므로 priority만 높게 둔다.
    items.append(f"  <url><loc>{esc(site_url)}/{esc(calcpage.TOOL_PATH)}</loc>"
                 f"<lastmod>{built_at[:10]}</lastmod><changefreq>monthly</changefreq>"
                 f"<priority>0.9</priority></url>")
    items.append(f"  <url><loc>{esc(site_url)}/{esc(limitpage.TOOL_PATH)}</loc>"
                 f"<lastmod>{built_at[:10]}</lastmod><changefreq>monthly</changefreq>"
                 f"<priority>0.9</priority></url>")
    for p in pages:
        lastmod = (p.updated or built_at)[:10]
        items.append(f"  <url><loc>{esc(site_url)}/bids/{esc(p.slug)}.html</loc>"
                     f"<lastmod>{lastmod}</lastmod><changefreq>daily</changefreq>"
                     f"<priority>0.8</priority></url>")
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
           + "\n".join(items) + "\n</urlset>\n")
    (site_dir / "sitemap.xml").write_text(xml, encoding="utf-8")
    return len(items)


def write_robots(site_dir: Path, site_url: str) -> None:
    (site_dir / "robots.txt").write_text(
        "User-agent: *\n"
        "Allow: /\n"
        "\n"
        f"Sitemap: {site_url}/sitemap.xml\n",
        encoding="utf-8")


def feed_body(page: Page, site_url: str) -> str:
    """RSS item 본문(HTML). 상세 페이지와 같은 블록 렌더러를 쓰되, 내부 링크는 절대 URL로."""
    lead = ""
    parts: list[str] = []
    for kind, val in page.blocks:
        if kind == "quote" and not lead:
            lead = str(val)
            continue
        if kind == "h2":
            parts.append(f"<h2>{inline(str(val))}</h2>")
            continue
        parts.append(render_block(kind, val, None))  # page=None → /bids/ 링크 유지
    body = (f'<p class="lead">{inline(lead)}</p>' if lead else "") + "".join(parts)
    # 피드 리더가 어디서 읽든 풀리도록 사이트 내부 링크를 절대 URL로 바꾼다.
    body = body.replace('href="/bids/', f'href="{site_url}/bids/')
    body = body.replace('href="index.html', f'href="{site_url}/')
    return body


def write_feed(site_dir: Path, site_url: str, pages: list[Page], built_at: str,
               limit: int = 20) -> int:
    """네이버 서치어드바이저 'RSS 제출'용 RSS 2.0 피드(site/feed.xml)를 만든다.

    조건(네이버 가이드): item 1개 이상, 모든 URL이 소유확인한 도메인과 동일, 본문 전체 포함.
    """
    scope_rank = {"national": 0, "top": 1, "region": 2, "field": 3}
    cand = [p for p in pages if p.scope in scope_rank]
    cand.sort(key=lambda p: (p.updated or p.pub or "",
                             -scope_rank.get(p.scope, 9)), reverse=True)
    items: list[str] = []
    for page in cand[:limit]:
        link = f"{site_url}/bids/{page.slug}.html"
        stamp = page.pub or page.updated or built_at
        try:
            dt = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=KST)
            pub = email.utils.format_datetime(dt.astimezone(KST))
        except (TypeError, ValueError):
            dt = datetime.fromisoformat(built_at)
            pub = email.utils.format_datetime(dt)
        body = feed_body(page, site_url).replace("]]>", "]]&gt;")
        desc = esc(page.description).replace("]]>", "]]&gt;")
        items.append(
            "  <item>\n"
            f"    <title>{esc(page.title)}</title>\n"
            f"    <link>{esc(link)}</link>\n"
            f"    <guid isPermaLink=\"true\">{esc(link)}</guid>\n"
            f"    <pubDate>{pub}</pubDate>\n"
            f"    <description><![CDATA[{desc}]]></description>\n"
            f"    <content:encoded><![CDATA[{body}]]></content:encoded>\n"
            "  </item>")
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">\n'
           "<channel>\n"
           f"  <title>{esc(SITE_NAME)}</title>\n"
           f"  <link>{esc(site_url)}/</link>\n"
           f"  <description>{esc('나라장터 입찰공고 주간 동향 리포트 — 전국·지역별·분야별 집계와 마감 임박 공고')}</description>\n"
           "  <language>ko</language>\n"
           f"  <lastBuildDate>{email.utils.format_datetime(datetime.fromisoformat(built_at))}</lastBuildDate>\n"
           + "\n".join(items) + "\n</channel>\n</rss>\n")
    (site_dir / "feed.xml").write_text(xml, encoding="utf-8")
    return len(items)


def write_cname(site_dir: Path, site_url: str) -> str | None:
    """커스텀 도메인이면 CNAME 파일을 만든다(GitHub Pages가 이 파일로 도메인을 인식).
    github.io / pages.dev 처럼 기본 호스트를 쓰는 경우에는 만들지 않는다."""
    host = urlparse(site_url).netloc.split(":")[0].strip().lower()
    if (not host) or host.endswith("github.io") or host.endswith("pages.dev"):
        return None
    (site_dir / "CNAME").write_text(host + "\n", encoding="utf-8")
    return host


def write_404(site_dir: Path, site_url: str, built_at: str = "") -> None:
    head = head_html(title=f"페이지를 찾을 수 없습니다 — {SITE_NAME}",
                     description="요청한 페이지가 없습니다. 전국·지역별·분야별 입찰 동향 리포트로 이동하세요.",
                     canonical=f"{site_url}/404.html", root="")
    (site_dir / "404.html").write_text(f"""{head}
<body class="home">
{site_header('', '')}
<main id="main">
  <div class="wrap notfound">
    <p class="kicker">404</p>
    <h1>페이지를 찾을 수 없습니다</h1>
    <p>주소가 바뀌었거나, 아직 발행되지 않은 리포트입니다.</p>
    <p><a class="btn btn-primary" href="index.html">홈으로 이동 <span aria-hidden="true">→</span></a></p>
  </div>
</main>
{site_footer('', built_at, 0, False)}
</body>
</html>
""", encoding="utf-8")


def write_calculator(site_dir: Path, site_url: str, built_at: str,
                     pages: int = 0, sim: bool = False) -> Path:
    """실무 도구 페이지(site/tools/bid-calculator.html)를 생성한다.

    매일 파이프라인이 builder.build()를 다시 돌리기 때문에, 수동 HTML이 아니라 이 함수로
    만들어야 다음 06:00 무인 빌드에서도 페이지와 사이트맵 링크가 유지된다.
    """
    root = "../"
    out = site_dir / calcpage.TOOL_PATH
    out.parent.mkdir(parents=True, exist_ok=True)
    head = head_html(title=calcpage.TOOL_TITLE, description=calcpage.TOOL_DESC,
                     canonical=f"{site_url}/{calcpage.TOOL_PATH}", root=root,
                     ld=calcpage.ld_json(site_url, built_at))
    out.write_text(f"""{head}
<body class="tool">
{site_header(root, 'calc')}
{calcpage.body_html(root)}
{site_footer(root, built_at, pages, sim)}
</body>
</html>
""", encoding="utf-8")
    return out


def write_lower_limit(site_dir: Path, site_url: str, built_at: str,
                      pages: int = 0, sim: bool = False) -> Path:
    """복수예가·낙찰하한가 계산기(site/tools/bid-lower-limit.html)를 생성한다.

    매일 파이프라인이 builder.build()를 다시 돌리기 때문에 수동 HTML이 아니라 이 함수로
    만들어야 다음 06:00 무인 빌드에서도 페이지와 사이트맵 링크가 유지된다.
    """
    root = "../"
    out = site_dir / limitpage.TOOL_PATH
    out.parent.mkdir(parents=True, exist_ok=True)
    head = head_html(title=limitpage.TOOL_TITLE, description=limitpage.TOOL_DESC,
                     canonical=f"{site_url}/{limitpage.TOOL_PATH}", root=root,
                     ld=limitpage.ld_json(site_url, built_at))
    out.write_text(f"""{head}
<body class="tool limit-tool">
{site_header(root, 'lower')}
{limitpage.body_html(root)}
{site_footer(root, built_at, pages, sim)}
</body>
</html>
""", encoding="utf-8")
    return out


def write_search(site_dir: Path, site_url: str, built_at: str,
                 pages: int = 0, sim: bool = False) -> Path:
    """실무자용 입찰공고 검색 페이지(site/tools/bid-search.html)와 데이터 파일을 만든다.

    매일 06:00 무인 빌드에서도 다시 생성되므로 수동 HTML을 두지 않는다.
    데이터는 pseo.db 에서 읽는다(DB가 없으면 빈 검색 페이지 + 안내 문구).
    """
    root = "../"
    out = site_dir / searchpage.TOOL_PATH
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        notices = searchpage.collect_notices()
    except Exception as exc:  # noqa: BLE001 - 검색 페이지 실패가 전체 빌드를 막지 않게
        log(f"입찰공고 검색 데이터 없이 빌드합니다: {exc}", "WARN")
        notices = []
    (site_dir / searchpage.DATA_PATH).write_text(
        searchpage.data_js(notices, built_at), encoding="utf-8")
    head = head_html(title=searchpage.TOOL_TITLE, description=searchpage.TOOL_DESC,
                     canonical=f"{site_url}/{searchpage.TOOL_PATH}", root=root,
                     ld=searchpage.ld_json(site_url, built_at, notices,
                                           searchpage._epoch_ms(datetime.now(KST))))
    out.write_text(f"""{head}
<body class="tool">
{site_header(root, 'search')}
{searchpage.body_html(root, notices, built_at)}
{site_footer(root, built_at, pages, sim)}
</body>
</html>
""", encoding="utf-8")
    return out


FAVICON = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" role="img" aria-label="입찰동향 브리핑">
<rect width="64" height="64" rx="16" fill="#3182F6"/>
<rect x="15" y="35" width="8" height="16" rx="4" fill="#ffffff"/>
<rect x="28" y="25" width="8" height="26" rx="4" fill="#CFE1FD"/>
<rect x="41" y="15" width="8" height="36" rx="4" fill="#ffffff"/>
</svg>
"""


def write_assets(site_dir: Path) -> None:
    assets = site_dir / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    (assets / "style.css").write_text(
        CSS + calcpage.CALC_CSS + limitpage.LIMIT_CSS + searchpage.SEARCH_CSS,
        encoding="utf-8")
    (assets / "favicon.svg").write_text(FAVICON, encoding="utf-8")


# ==========================================================================
# 8. 스타일
# ==========================================================================
CSS = r"""
/* 입찰동향 브리핑 — 「토스·뱅크샐러드형 실용 프로덕트」 스타일 (외부 의존 없음)
   설계 원칙은 pseo-engine/DESIGN.md. #F2F4F6 캔버스 + 흰 둥근 카드 + #3182F6. */
:root{
  --bg:#F2F4F6; --surface:#FFFFFF; --surface-2:#F9FAFB;
  --ink:#191F28; --ink-2:#4E5968; --muted:#8B95A1;
  --line:#E5E8EB; --line-strong:#D1D6DB;
  --brand:#3182F6; --brand-hover:#1B64DA; --brand-weak:#EBF3FE; --brand-ink:#1B64DA;
  --accent:#B25E09; --accent-weak:#FFF4E0;
  --up:#F04452; --down:#3182F6; --flat:#8B95A1;
  --mint:#00B8A9; --mint-weak:#E5F8F5;
  --purple:#7C5CFC; --purple-weak:#F1EDFF;
  --amber:#F59E0B; --amber-weak:#FFF4E0;
  --pink:#F66570; --pink-weak:#FFEEF0;
  --teal:#22B8CF; --teal-weak:#E6F7FA;
  --radius:20px; --radius-sm:12px; --radius-xs:8px;
  --shadow:0 2px 12px rgba(0,0,0,.04);
  --shadow-hover:0 8px 24px rgba(0,0,0,.08);
  --max:1120px;
}
*,*::before,*::after{box-sizing:border-box}
html{-webkit-text-size-adjust:100%;scroll-behavior:smooth;scroll-padding-top:84px}
body{margin:0;background:var(--bg);color:var(--ink);font-size:16px;line-height:1.65;
  font-family:"Pretendard Variable",Pretendard,-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Malgun Gothic","Noto Sans KR",system-ui,sans-serif;
  -webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility}
a{color:var(--brand-ink);text-decoration:none}
a:hover{color:var(--brand-hover);text-decoration:underline;text-underline-offset:3px}
h1,h2,h3,h4{line-height:1.3;letter-spacing:-.025em;margin:0;word-break:keep-all}
p{margin:0}
img,svg{max-width:100%}
ul,ol{margin:0;padding:0;list-style:none}
button{font:inherit}
:focus-visible{outline:2px solid var(--brand);outline-offset:2px;border-radius:8px}
.wrap{width:100%;max-width:var(--max);margin:0 auto;padding:0 20px}
.sr-only{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap;border:0}
.skip{position:absolute;left:-9999px;top:0;background:#fff;color:var(--brand-ink);padding:10px 16px;z-index:200;border-radius:12px}
.skip:focus{left:8px;top:8px}

/* ---------- 헤더 ---------- */
.site-head{position:sticky;top:0;z-index:60;background:var(--surface);border-bottom:1px solid var(--line)}
.head-inner{display:flex;align-items:center;justify-content:space-between;gap:16px;min-height:64px}
.brand{display:flex;align-items:center;gap:10px;color:var(--ink);min-height:44px;flex:0 0 auto}
.brand:hover{text-decoration:none;color:var(--ink)}
.brand-mark{flex:0 0 auto;display:block;border-radius:10px}
.brand-text{display:flex;flex-direction:column;line-height:1.2}
.brand-text strong{font-size:17px;font-weight:800;letter-spacing:-.02em;white-space:nowrap;color:var(--ink)}
.brand-text small{font-size:11px;color:var(--muted);letter-spacing:.01em;white-space:nowrap}
.site-nav{display:flex;align-items:center;gap:2px;min-width:0;overflow-x:auto;scrollbar-width:none}
.site-nav::-webkit-scrollbar{display:none}
.site-nav a{display:inline-flex;align-items:center;min-height:40px;padding:0 12px;color:var(--ink-2);
  font-size:14.5px;font-weight:600;white-space:nowrap;border-radius:10px;transition:background .15s,color .15s}
.site-nav a:hover{color:var(--brand-ink);background:var(--brand-weak);text-decoration:none}
.site-nav a.on{color:var(--brand-ink);background:var(--brand-weak);font-weight:750}

/* ---------- 1면 히어로 ---------- */
.hero{padding:36px 0 4px}
.hero-kicker{display:inline-flex;align-items:center;gap:6px;min-height:32px;padding:0 13px;border-radius:999px;
  background:var(--brand-weak);color:var(--brand-ink);font-size:13px;font-weight:750;letter-spacing:-.01em}
.hero-title{margin:14px 0 0;font-size:clamp(30px,4.2vw,48px);font-weight:800;letter-spacing:-.04em;line-height:1.18;word-break:keep-all}
.hero-title .hl{color:var(--brand)}
.hero-summary{display:flex;flex-wrap:wrap;align-items:center;gap:4px 12px;margin-top:16px;
  color:var(--ink-2);font-size:16px;font-variant-numeric:tabular-nums;word-break:keep-all}
.hero-summary b{color:var(--ink);font-weight:750}
.hero-summary .sep{color:var(--line-strong)}
.hero-summary .hero-when{color:var(--muted);font-size:13.5px;font-weight:600}
.hero-summary .delta{margin-left:2px}
.sim-note{margin-top:14px;display:inline-block;padding:9px 14px;border:1px solid #F5D9A8;
  background:var(--accent-weak);color:var(--accent);font-size:13px;line-height:1.55;border-radius:12px}
.sim-note b{font-weight:800}

/* 검색창 */
.search-box{display:flex;align-items:center;gap:8px;width:100%;max-width:760px;margin-top:18px;padding:8px 8px 8px 20px;
  background:var(--surface);border-radius:22px;border:1.5px solid transparent;box-shadow:var(--shadow);
  transition:border-color .15s,box-shadow .15s}
.search-box:focus-within{border-color:var(--brand);box-shadow:0 4px 18px rgba(49,130,246,.16)}
.search-icon{flex:0 0 auto;display:flex;color:var(--muted)}
.search-input{flex:1 1 auto;min-width:0;height:52px;border:0;background:transparent;outline:none;font:inherit;
  font-size:17px;font-weight:500;color:var(--ink);letter-spacing:-.01em;padding:0}
.search-input::placeholder{color:var(--muted);font-weight:500}
.search-input::-webkit-search-cancel-button{cursor:pointer}
.search-btn{flex:0 0 auto;display:inline-flex;align-items:center;justify-content:center;min-height:52px;padding:0 26px;border:0;border-radius:15px;
  background:var(--brand);color:#fff;font-size:16px;font-weight:750;cursor:pointer;white-space:nowrap;transition:background .15s}
.search-btn:hover{background:var(--brand-hover)}
.quick-chips{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}
.quick-chip{display:inline-flex;align-items:center;gap:6px;min-height:40px;padding:0 15px;border-radius:999px;
  background:var(--surface);border:1px solid var(--line);color:var(--ink-2);font-size:14px;font-weight:600;white-space:nowrap;
  transition:border-color .15s,background .15s,color .15s}
.quick-chip:hover{border-color:var(--brand);background:var(--brand-weak);color:var(--brand-ink);text-decoration:none}
.quick-chip.hot{background:var(--brand-weak);border-color:transparent;color:var(--brand-ink);font-weight:750}
.quick-chip.hot:hover{background:#DCEAFF}

/* ---------- 실용 카드 그리드 ---------- */
.dash{padding:28px 0 6px}
.dash-grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:16px;align-items:stretch}
.card,.dash-card{background:var(--surface);border:1px solid rgba(229,232,235,.7);border-radius:var(--radius);box-shadow:var(--shadow)}
.dash-card{padding:24px 24px 20px;display:flex;flex-direction:column;min-width:0}
.card-head{display:flex;align-items:center;gap:12px}
.icon-badge{flex:0 0 auto;display:inline-grid;place-items:center;width:44px;height:44px;border-radius:14px}
.icon-badge svg{display:block}
.icon-blue{background:var(--brand-weak);color:var(--brand)}
.icon-mint{background:var(--mint-weak);color:var(--mint)}
.icon-amber{background:var(--amber-weak);color:#D97706}
.icon-purple{background:var(--purple-weak);color:var(--purple)}
.icon-pink{background:var(--pink-weak);color:var(--pink)}
.icon-teal{background:var(--teal-weak);color:#0E9BB0}
.card-title{font-size:19px;font-weight:800;letter-spacing:-.025em;line-height:1.35}
.card-sub{margin-top:7px;font-size:13.5px;color:var(--ink-2);line-height:1.55;word-break:keep-all}

/* 미니 계산기 */
.mini-form{display:flex;flex-direction:column;gap:10px;margin-top:16px}
.mini-input{display:flex;align-items:center;gap:8px;min-height:56px;padding:0 16px;border-radius:14px;
  background:var(--bg);border:1.5px solid transparent;transition:border-color .15s,background .15s,box-shadow .15s}
.mini-input:focus-within{background:var(--surface);border-color:var(--brand);box-shadow:0 0 0 3px rgba(49,130,246,.12)}
.mini-input input{flex:1;min-width:0;height:52px;border:0;background:transparent;outline:none;font:inherit;
  font-size:20px;font-weight:750;letter-spacing:-.02em;color:var(--ink);font-variant-numeric:tabular-nums;padding:0}
.mini-input input::placeholder{font-size:16px;font-weight:500;color:var(--muted)}
.mini-input .unit{font-size:14px;font-weight:650;color:var(--muted);white-space:nowrap}
.mini-chips{display:flex;flex-wrap:wrap;gap:8px}
.mini-chip{display:inline-flex;align-items:center;justify-content:center;min-height:42px;padding:0 17px;border-radius:12px;
  border:1px solid var(--line);background:var(--surface);color:var(--ink-2);font-size:14px;font-weight:700;cursor:pointer;
  transition:border-color .15s,background .15s,color .15s}
.mini-chip:hover{border-color:var(--brand);color:var(--brand-ink);background:var(--brand-weak)}
.mini-chip.on{background:var(--brand);border-color:var(--brand);color:#fff}
.mini-result{margin-top:14px;padding:16px 18px 15px;border-radius:16px;background:var(--brand-weak);min-height:104px}
.mini-result-label{font-size:12.5px;font-weight:700;color:var(--brand-ink);letter-spacing:-.01em}
.mini-result-value{margin-top:4px;font-size:clamp(24px,2.6vw,32px);font-weight:800;letter-spacing:-.035em;color:var(--ink);
  font-variant-numeric:tabular-nums;line-height:1.25;word-break:keep-all}
.mini-result-meta{margin-top:5px;font-size:12.5px;color:var(--ink-2);font-variant-numeric:tabular-nums;line-height:1.5;word-break:keep-all}
.mini-foot{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:6px 12px;margin-top:14px}
.mini-note{font-size:12px;color:var(--muted);line-height:1.5;word-break:keep-all}
.card-link{display:inline-flex;align-items:center;gap:4px;min-height:44px;font-size:14.5px;font-weight:750;
  color:var(--brand-ink);white-space:nowrap;margin-left:auto}
.card-link:hover{text-decoration:underline}
.card-link span{font-size:15px;line-height:1}

/* 분야별 분포 막대 차트 */
.dist-list{display:grid;gap:12px;margin-top:16px}
.dist-row{display:grid;gap:6px;min-width:0}
.dist-top{display:flex;align-items:baseline;justify-content:space-between;gap:10px}
.dist-name{font-size:14px;font-weight:700;color:var(--ink);word-break:keep-all}
.dist-val{font-size:12.5px;font-weight:600;color:var(--muted);font-variant-numeric:tabular-nums;white-space:nowrap}
.dist-val b{color:var(--ink);font-weight:750}
.dist-track{height:10px;border-radius:999px;background:var(--bg);overflow:hidden}
.dist-track i{display:block;height:100%;border-radius:999px}
.dist-regions{margin-top:16px;padding-top:14px;border-top:1px solid var(--line)}
.dist-regions-label{font-size:12.5px;font-weight:750;color:var(--muted)}
.region-pills{display:flex;flex-wrap:wrap;gap:8px;margin-top:9px}
.region-pill{display:inline-flex;align-items:center;gap:5px;min-height:38px;padding:0 13px;border-radius:999px;
  background:var(--bg);color:var(--ink-2);font-size:13.5px;font-weight:650;font-variant-numeric:tabular-nums;white-space:nowrap;
  transition:background .15s,color .15s}
.region-pill b{color:var(--ink);font-weight:750}
.region-pill:hover{background:var(--brand-weak);color:var(--brand-ink);text-decoration:none}
.region-pill:hover b{color:var(--brand-ink)}

/* ---------- 공통 섹션 ---------- */
.section{padding:34px 0}
.section-alt{background:transparent}
.section-head{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;margin-bottom:16px;padding:0 4px}
.section-head h2{font-size:clamp(20px,2.2vw,25px);font-weight:800;letter-spacing:-.03em}
.section-sub{margin-top:6px;color:var(--ink-2);font-size:14px;line-height:1.6;max-width:72ch;word-break:keep-all}
.section-link{display:inline-flex;align-items:center;gap:4px;min-height:40px;font-size:14px;font-weight:700;
  color:var(--brand-ink);white-space:nowrap}
.section-count{display:inline-flex;align-items:center;min-height:30px;font-size:13px;font-weight:700;color:var(--brand-ink);
  white-space:nowrap;background:var(--brand-weak);padding:0 12px;border-radius:999px;font-variant-numeric:tabular-nums}
.grid-note{margin-top:12px;font-size:12.5px;color:var(--muted);line-height:1.6;padding:0 4px;word-break:keep-all}
.empty{color:var(--muted);font-size:14px;padding:22px 0;text-align:center}

/* ---------- 델타(등락) ---------- */
.delta{display:inline-flex;align-items:center;gap:2px;font-size:12px;font-weight:700;
  font-variant-numeric:tabular-nums;white-space:nowrap}
.delta.up{color:var(--up)}
.delta.down{color:var(--down)}
.delta.flat{color:var(--flat)}

/* ---------- 예산 TOP 10 (랭킹 카드) ---------- */
.rank-list{display:grid;background:var(--surface);border-radius:var(--radius);border:1px solid rgba(229,232,235,.7);
  box-shadow:var(--shadow);padding:6px 22px;overflow:hidden}
.rank-card{display:grid;grid-template-columns:44px minmax(0,1fr) 190px;gap:14px;align-items:center;
  padding:14px 0;border-top:1px solid var(--line);background:none}
.rank-card:first-child{border-top:0}
.rank-no{display:inline-grid;place-items:center;width:36px;height:36px;border-radius:999px;background:var(--bg);
  color:var(--muted);font-size:14px;font-weight:800;font-variant-numeric:tabular-nums}
.rank-card:nth-child(-n+3) .rank-no{background:var(--brand-weak);color:var(--brand-ink)}
.rank-card:first-child .rank-no{background:var(--brand);color:#fff}
.rank-body{min-width:0}
.rank-name{font-size:15.5px;font-weight:700;letter-spacing:-.015em;line-height:1.45;word-break:keep-all}
.rank-meta{margin-top:4px;font-size:12.5px;color:var(--muted);word-break:keep-all;line-height:1.55}
.rank-amount{text-align:right;min-width:0;display:flex;flex-direction:column;align-items:flex-end}
.rank-amount b{font-size:15.5px;font-weight:750;font-variant-numeric:tabular-nums;white-space:nowrap}
.bar{display:block;margin-top:7px;width:100%;height:6px;background:var(--bg);border-radius:999px;overflow:hidden}
.bar i{display:block;height:100%;background:var(--brand);border-radius:999px}
.tag{display:inline-block;font-size:11.5px;font-weight:650;color:var(--ink-2);background:var(--bg);
  padding:2px 8px;border-radius:999px;letter-spacing:-.01em}
.sep{color:var(--line-strong)}

/* ---------- 지역 그리드 ---------- */
.region-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:12px}
.region-card{display:flex;flex-direction:column;gap:4px;background:var(--surface);padding:16px 18px;
  min-height:92px;color:var(--ink);border-radius:16px;border:1px solid rgba(229,232,235,.7);box-shadow:var(--shadow);
  transition:box-shadow .15s,transform .15s}
.region-card:hover{background:var(--surface);color:var(--ink);text-decoration:none;box-shadow:var(--shadow-hover);transform:translateY(-1px)}
.region-top{display:flex;align-items:center;justify-content:space-between;gap:8px}
.region-name{font-size:16.5px;font-weight:800;letter-spacing:-.02em}
.region-line{display:block;font-size:12.5px;color:var(--muted);line-height:1.5;font-variant-numeric:tabular-nums;word-break:keep-all}
.region-line b{color:var(--ink-2);font-size:13.5px;font-weight:750}

/* ---------- 분야 칩(둥근 카드) ---------- */
.field-cloud{display:flex;flex-wrap:wrap;gap:10px}
.chip{display:inline-flex;align-items:center;gap:8px;background:var(--surface);border:1px solid rgba(229,232,235,.7);
  padding:0 16px;min-height:48px;color:var(--ink);border-radius:14px;box-shadow:var(--shadow);
  transition:border-color .15s,background .15s}
.chip:hover{border-color:var(--brand);background:var(--brand-weak);color:var(--ink);text-decoration:none}
.chip-name{font-size:14px;font-weight:750}
.chip-num{font-size:13px;font-weight:750;color:var(--brand-ink);font-variant-numeric:tabular-nums}
.chip-budget{font-size:12px;color:var(--muted);padding-left:8px;border-left:1px solid var(--line);font-variant-numeric:tabular-nums}

/* ---------- 무료 도구 3종 (둥근 카드 3열) ---------- */
.tool-index{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}
.tool-doc{display:flex;flex-direction:column;min-width:0;padding:24px;background:var(--surface);
  border:1px solid rgba(229,232,235,.7);border-radius:var(--radius);box-shadow:var(--shadow)}
.tool-doc h3{margin:14px 0 8px;font-size:19px;font-weight:800;letter-spacing:-.025em;line-height:1.35}
.tool-doc p{font-size:14px;color:var(--ink-2);line-height:1.72;word-break:keep-all}
.tool-doc ul{margin:12px 0 18px;display:grid;gap:6px}
.tool-doc li{position:relative;padding-left:16px;font-size:13px;color:var(--ink-2);line-height:1.6;word-break:keep-all}
.tool-doc li::before{content:"";position:absolute;left:2px;top:.66em;width:6px;height:6px;border-radius:999px;background:var(--brand)}
.tool-doc .btn{margin-top:auto;align-self:flex-start}

/* ---------- 지난 주차 아카이브 ---------- */
.archive-list{display:grid;gap:10px}
.archive-item{background:var(--surface);border:1px solid rgba(229,232,235,.7);border-radius:16px;box-shadow:var(--shadow);overflow:hidden}
.archive-item summary{display:flex;flex-wrap:wrap;align-items:center;gap:4px 14px;cursor:pointer;list-style:none;
  padding:14px 20px;min-height:56px}
.archive-item summary::-webkit-details-marker{display:none}
.archive-item summary::after{content:"+";margin-left:auto;width:26px;height:26px;display:grid;place-items:center;border-radius:999px;
  background:var(--bg);color:var(--brand-ink);font-weight:700;font-size:17px;line-height:1}
.archive-item[open] summary::after{content:"−"}
.archive-item summary:hover{color:var(--brand-ink)}
.archive-week{font-size:15px;font-weight:800;font-variant-numeric:tabular-nums}
.archive-window{font-size:12.5px;color:var(--muted);font-variant-numeric:tabular-nums}
.archive-count{font-size:12.5px;color:var(--muted);font-variant-numeric:tabular-nums}
.archive-body{padding:6px 20px 16px;border-top:1px solid var(--line)}
.archive-row{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin:7px 0}
.archive-label{flex:0 0 34px;font-size:12px;font-weight:700;color:var(--muted)}
.archive-link{display:inline-flex;align-items:center;min-height:36px;padding:0 12px;border-radius:999px;
  background:var(--bg);font-size:12.5px;color:var(--ink-2);font-weight:650;transition:background .15s,color .15s}
.archive-link:hover{background:var(--brand-weak);color:var(--brand-ink);text-decoration:none}

/* ---------- 자동화 소개 ---------- */
.about{display:grid;grid-template-columns:minmax(0,1.55fr) minmax(260px,.8fr);gap:16px;align-items:start}
.about-copy{background:var(--surface);border:1px solid rgba(229,232,235,.7);border-radius:var(--radius);box-shadow:var(--shadow);padding:26px 26px 22px}
.about-copy h2{font-size:clamp(20px,2.2vw,24px);font-weight:800;margin-bottom:12px}
.about-copy p{color:var(--ink-2);font-size:15px;line-height:1.8;max-width:72ch;word-break:keep-all}
.steps{display:grid;gap:8px;margin-top:18px;counter-reset:step}
.steps li{position:relative;padding:12px 14px 12px 48px;border-radius:14px;background:var(--bg);font-size:13.5px;
  color:var(--ink-2);counter-increment:step;line-height:1.6}
.steps li::before{content:counter(step);position:absolute;left:12px;top:11px;width:24px;height:24px;display:grid;place-items:center;
  border-radius:999px;background:var(--brand-weak);color:var(--brand-ink);font-size:12px;font-weight:800;font-variant-numeric:tabular-nums}
.steps b{display:block;color:var(--ink);font-size:14.5px;margin-bottom:1px}
.about-card{background:var(--surface);border:1px solid rgba(229,232,235,.7);border-radius:var(--radius);box-shadow:var(--shadow);padding:24px}
.about-card-label{font-size:12px;font-weight:750;color:var(--muted)}
.about-card-value{margin-top:4px;font-size:19px;font-weight:800;letter-spacing:-.02em;font-variant-numeric:tabular-nums}
.about-list{margin:14px 0 0;display:grid;font-size:13.5px}
.about-list div{display:flex;justify-content:space-between;gap:12px;padding:10px 0;border-top:1px solid var(--line)}
.about-list dt{color:var(--muted)}
.about-list dd{margin:0;font-weight:700;text-align:right;font-variant-numeric:tabular-nums}
.about-note{margin-top:12px;font-size:11.5px;color:var(--muted)}

/* ---------- 푸터 ---------- */
.site-foot{background:transparent;border-top:1px solid var(--line);color:var(--ink-2);padding:30px 0 34px;font-size:13.5px;margin-top:30px}
.foot-inner{display:flex;justify-content:space-between;gap:24px;flex-wrap:wrap;padding-bottom:16px;border-bottom:1px solid var(--line)}
.foot-brand{display:flex;gap:12px;align-items:flex-start}
.foot-brand strong{color:var(--ink);font-size:15.5px;font-weight:800}
.foot-brand p{margin-top:4px;color:var(--muted);font-size:12.5px;max-width:38ch}
.foot-meta p{margin:0 0 2px;color:var(--muted);font-size:12.5px;font-variant-numeric:tabular-nums}
.foot-meta a{color:var(--ink-2);font-weight:650}
.foot-meta a:hover{color:var(--brand-ink)}
.foot-note{padding-top:12px}
.foot-note p{color:var(--muted);font-size:12px;line-height:1.7;max-width:92ch}

/* ---------- 상세 리포트 ---------- */
.crumbs{display:flex;flex-wrap:wrap;align-items:center;gap:6px;padding:16px 4px 0;font-size:13px;color:var(--muted)}
.crumbs a{color:var(--muted);display:inline-flex;align-items:center;min-height:36px}
.crumbs a:hover{color:var(--brand-ink)}
.crumbs [aria-current]{color:var(--ink-2);font-weight:700}
.article{padding:6px 0 24px}
.article-head{background:var(--surface);border:1px solid rgba(229,232,235,.7);border-radius:var(--radius);
  box-shadow:var(--shadow);padding:26px 28px 24px;margin-top:12px}
.article-head h1{margin:12px 0 12px;font-size:clamp(25px,3.3vw,36px);font-weight:800;letter-spacing:-.035em;line-height:1.26;word-break:keep-all}
.kicker{display:inline-flex;align-items:center;gap:6px;min-height:30px;padding:0 12px;border-radius:999px;
  background:var(--brand-weak);color:var(--brand-ink);font-size:12.5px;font-weight:750;letter-spacing:-.01em}
.article-meta{display:flex;flex-wrap:wrap;align-items:center;gap:6px 8px;font-size:13px;color:var(--muted);font-variant-numeric:tabular-nums}
.badge{font-size:11.5px;font-weight:750;padding:3px 9px;border-radius:999px}
.badge-sim{color:var(--accent);background:var(--accent-weak)}
.badge-live{color:var(--brand-ink);background:var(--brand-weak)}
.actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:14px}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;min-height:40px;background:var(--surface);
  border:1px solid var(--line);color:var(--ink-2);font-size:13.5px;font-weight:700;padding:8px 16px;
  border-radius:12px;cursor:pointer;transition:border-color .15s,color .15s,background .15s;
  text-decoration:none;line-height:1.3}
.btn:hover{border-color:var(--brand);color:var(--brand-ink);background:var(--brand-weak);text-decoration:none}
.btn-ghost{background:var(--bg);border-color:transparent}
.btn-ghost:hover{background:var(--brand-weak)}
.btn-primary{background:var(--brand);border-color:var(--brand);color:#fff;font-weight:750}
.btn-primary:hover{background:var(--brand-hover);border-color:var(--brand-hover);color:#fff}
.lead{margin-top:14px;padding:18px 22px;border-radius:16px;background:var(--brand-weak);color:var(--ink);
  font-size:17px;font-weight:600;line-height:1.7;word-break:keep-all}
.pre-blocks{background:var(--surface);border:1px solid rgba(229,232,235,.7);border-radius:var(--radius);box-shadow:var(--shadow);padding:6px 26px 16px;margin-top:14px}
.pre-blocks:empty{display:none}
.pre-blocks p{margin:14px 0 4px;color:var(--ink-2);font-size:15.5px;line-height:1.85;max-width:72ch;word-break:keep-all}
.pre-blocks p strong{color:var(--ink)}
.pre-blocks h3{font-size:16px;font-weight:750;margin:18px 0 6px}
.pre-blocks ul,.pre-blocks ol{display:grid;gap:5px;margin:10px 0}
.pre-blocks ul li,.pre-blocks ol li{position:relative;padding-left:16px;color:var(--ink-2);font-size:15px;line-height:1.7;max-width:72ch;word-break:keep-all}
.pre-blocks ul li::before{content:"";position:absolute;left:2px;top:.74em;width:6px;height:6px;border-radius:999px;background:var(--brand)}
.dot{color:var(--line-strong)}
.layout{display:block;margin-top:14px}
.layout.with-toc{display:grid;grid-template-columns:minmax(0,1fr) 220px;gap:16px;align-items:start}
.article-body{min-width:0}

/* 목차 */
.toc{position:sticky;top:84px;margin-top:0;padding:18px 18px 14px;background:var(--surface);border:1px solid rgba(229,232,235,.7);
  border-radius:16px;box-shadow:var(--shadow);font-size:13px}
.toc-title{margin:0 0 8px;font-size:12px;font-weight:750;letter-spacing:-.01em;color:var(--muted)}
.toc ol{display:grid}
.toc li{min-width:0}
.toc a{display:block;padding:7px 8px;margin:0 -8px;border-radius:10px;color:var(--ink-2);line-height:1.45;min-height:36px}
.toc a:hover{color:var(--brand-ink);background:var(--brand-weak);text-decoration:none}

/* 본문 타이포그래피 (섹션 = 흰 카드) */
.prose-sec{margin-top:14px;background:var(--surface);border:1px solid rgba(229,232,235,.7);border-radius:var(--radius);
  box-shadow:var(--shadow);padding:24px 26px 20px}
.prose-sec > h2{font-size:clamp(19px,2vw,22px);font-weight:800;line-height:1.35;letter-spacing:-.03em;
  padding-bottom:10px;border-bottom:1px solid var(--line);margin-bottom:14px;word-break:keep-all}
.prose-sec h3{font-size:16.5px;font-weight:750;margin:22px 0 8px;color:var(--ink);word-break:keep-all}
.prose-sec h4{font-size:15px;font-weight:700;margin:18px 0 6px}
.prose-sec p{margin:12px 0;color:var(--ink-2);font-size:16px;line-height:1.85;letter-spacing:-.005em;max-width:74ch;word-break:keep-all}
.prose-sec strong{color:var(--ink);font-weight:750}
.prose-sec code{font-family:"SFMono-Regular",Consolas,"Liberation Mono",monospace;font-size:.9em;
  background:var(--bg);border:0;border-radius:6px;padding:2px 6px}
.prose-sec ul,.prose-sec ol{margin:12px 0;display:grid;gap:6px}
.prose-sec ul li{position:relative;padding-left:16px;color:var(--ink-2);font-size:15px;line-height:1.72;max-width:74ch;word-break:keep-all}
.prose-sec ul li::before{content:"";position:absolute;left:2px;top:.72em;width:6px;height:6px;border-radius:999px;background:var(--brand)}
.prose-sec ol{counter-reset:item}
.prose-sec ol li{position:relative;padding-left:30px;counter-increment:item;color:var(--ink-2);font-size:15px;line-height:1.72;max-width:74ch;word-break:keep-all}
.prose-sec ol li::before{content:counter(item);position:absolute;left:0;top:.12em;width:22px;height:22px;
  display:grid;place-items:center;border-radius:999px;background:var(--brand-weak);color:var(--brand-ink);font-size:11px;font-weight:800;font-variant-numeric:tabular-nums}
.callout{margin:16px 0;padding:16px 20px;background:var(--brand-weak);border:0;border-radius:14px;
  color:var(--ink);font-size:15px;line-height:1.75;max-width:74ch;word-break:keep-all}
.prose-sec hr{border:0;border-top:1px solid var(--line);margin:24px 0}

/* 표 */
.table-wrap{margin:16px 0 8px;overflow-x:auto;-webkit-overflow-scrolling:touch;
  border:1px solid var(--line);border-radius:14px;background:var(--surface);max-width:100%}
.data-table{width:100%;border-collapse:collapse;font-size:13.5px;min-width:520px;font-variant-numeric:tabular-nums}
.data-table caption{text-align:left}
.data-table thead th{background:var(--surface-2);color:var(--ink-2);font-weight:750;text-align:left;
  padding:11px 14px;border-bottom:1px solid var(--line);white-space:nowrap;font-size:12.5px}
.data-table td{padding:11px 14px;border-bottom:1px solid var(--line);color:var(--ink-2);vertical-align:top;line-height:1.55}
.data-table tbody tr:hover{background:#F7FAFF}
.data-table tbody tr:last-child td{border-bottom:0}
.data-table .num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.data-table .rank-cell{color:var(--muted);font-weight:700;width:44px}
.data-table strong{color:var(--ink)}

/* 지표 카드 (부드러운 회색 박스) */
.stat-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;
  background:none;border:0;margin:4px 0 14px}
.stat{background:var(--bg);border-radius:14px;padding:14px 16px;min-width:0}
.stat-label{font-size:12px;font-weight:700;color:var(--muted)}
.stat-value{margin-top:4px;font-size:clamp(17px,1.8vw,21px);font-weight:800;letter-spacing:-.025em;
  font-variant-numeric:tabular-nums;line-height:1.3;word-break:keep-all}
.stat-sub{display:flex;flex-wrap:wrap;align-items:center;gap:3px 6px;margin-top:6px;font-size:11.5px;color:var(--muted);font-variant-numeric:tabular-nums}
.stat-prev{color:var(--muted)}

/* FAQ */
.faq-item{border-bottom:1px solid var(--line);margin:0}
.faq-item:last-of-type{border-bottom:0}
.faq-item summary{display:flex;align-items:flex-start;justify-content:space-between;gap:14px;cursor:pointer;
  padding:15px 2px;font-weight:700;font-size:15.5px;color:var(--ink);list-style:none;position:relative;
  min-height:52px;word-break:keep-all;line-height:1.55}
.faq-item summary::-webkit-details-marker{display:none}
.faq-item summary .q{flex:1}
.faq-item summary::after{content:"+";flex:0 0 auto;width:26px;height:26px;display:grid;place-items:center;border-radius:999px;
  background:var(--bg);font-size:17px;font-weight:600;color:var(--brand-ink);line-height:1}
.faq-item[open] summary::after{content:"−"}
.faq-item summary:hover{color:var(--brand-ink)}
.faq-item .a{padding:0 2px 16px}
.faq-item .a p{margin:0 0 8px;font-size:15px;color:var(--ink-2);line-height:1.8;max-width:74ch;word-break:keep-all}
.faq-item .a ul{margin:6px 0 10px;display:grid;gap:5px}
.faq-item .a ul li{position:relative;padding-left:16px;font-size:14.5px;color:var(--ink-2);line-height:1.7}
.faq-item .a ul li::before{content:"";position:absolute;left:2px;top:.72em;width:6px;height:6px;border-radius:999px;background:var(--brand)}

/* 출처 · 산출 방법 · 관련 */
.source-box{background:var(--surface-2);border:1px solid var(--line);border-radius:16px;padding:16px 18px;margin-top:16px}
.source-list{display:grid;gap:7px}
.source-list li{font-size:13.5px;color:var(--ink-2);padding-left:16px;position:relative;line-height:1.65;word-break:keep-all}
.source-list li::before{content:"";position:absolute;left:2px;top:.68em;width:6px;height:6px;border-radius:999px;background:var(--brand)}
.source-list li.warn{color:var(--accent);font-weight:600}
.source-list li.warn::before{background:var(--accent)}
.method-box{border-top:1px solid var(--line);border-bottom:1px solid var(--line);padding:8px 0;margin-top:14px}
.method-box ul li{font-size:14px;color:var(--ink-2)}
.method-box p{font-size:14px}
.rel-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px;margin-top:16px}
.rel-card{display:flex;align-items:center;justify-content:space-between;gap:12px;background:var(--surface);
  border:1px solid var(--line);border-radius:14px;padding:12px 16px;min-height:52px;color:var(--ink);font-size:14px;
  font-weight:650;word-break:keep-all;transition:border-color .15s,background .15s,color .15s}
.rel-card:hover{background:var(--brand-weak);border-color:var(--brand);color:var(--brand-ink);text-decoration:none}
.rel-card i{font-style:normal;color:var(--brand-ink)}

/* 글 하단 */
.article-foot{margin-top:14px;padding:20px 24px;background:var(--surface);border:1px solid rgba(229,232,235,.7);
  border-radius:var(--radius);box-shadow:var(--shadow)}
.tags{display:flex;flex-wrap:wrap;gap:6px}
.article-note{margin-top:12px;font-size:12.5px;color:var(--muted);line-height:1.7;max-width:80ch}

/* 토스트 */
.toast{position:fixed;left:50%;bottom:26px;transform:translate(-50%,14px);z-index:120;
  background:#191F28;color:#fff;font-size:13.5px;padding:12px 20px;border-radius:14px;
  opacity:0;pointer-events:none;transition:opacity .15s,transform .15s;max-width:88vw;text-align:center}
.toast.on{opacity:1;transform:translate(-50%,0)}

/* 404 */
.notfound{padding:56px 20px 70px;max-width:640px}
.notfound h1{margin:14px 0 10px;font-size:clamp(26px,4vw,34px);font-weight:800;letter-spacing:-.03em}
.notfound p{color:var(--ink-2);margin-bottom:16px}

/* ---------- 반응형 ---------- */
@media (max-width:960px){
  .layout.with-toc{grid-template-columns:1fr;gap:0}
  .toc{position:static;margin:0 0 4px;padding:14px 16px}
  .toc ol{grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:0 12px}
  .about{grid-template-columns:1fr;gap:14px}
  .tool-index{grid-template-columns:1fr}
  .dash-grid{grid-template-columns:1fr}
}
@media (max-width:720px){
  html{scroll-padding-top:104px}
  .wrap{padding:0 16px}
  .head-inner{flex-wrap:wrap;min-height:0;padding:8px 0 0;gap:2px}
  .site-nav{width:100%;margin:0 -8px;padding:0 4px 2px;overflow-x:auto;scrollbar-width:none}
  .site-nav::-webkit-scrollbar{display:none}
  .site-nav a{min-height:44px;padding:0 12px;font-size:14px}
  .brand-text small{display:none}
  .hero{padding:24px 0 2px}
  .hero-title{font-size:30px;margin-top:12px;line-height:1.2}
  .hero-summary{margin-top:12px;font-size:14px;gap:2px 9px}
  .hero-summary .sep{display:none}
  .hero-summary .hero-when{flex-basis:100%;font-size:12.5px}
  .search-box{margin-top:16px;padding:6px 6px 6px 15px;border-radius:18px;gap:6px}
  .search-input{height:48px;font-size:16px}
  .search-btn{min-height:48px;padding:0 18px;font-size:15px;border-radius:13px}
  .quick-chips{gap:8px;margin-top:12px}
  .quick-chip{min-height:44px;padding:0 14px;font-size:13.5px}
  .dash{padding:22px 0 2px}
  .dash-card{padding:20px 18px 16px}
  .card-title{font-size:18px}
  .card-sub{font-size:13px}
  .mini-chip{min-height:44px;padding:0 16px}
  .mini-result{padding:14px 16px;min-height:96px}
  .region-pill{min-height:44px}
  .card-link{min-height:44px}
  .section{padding:26px 0}
  .section-head{flex-direction:column;align-items:flex-start;gap:8px;margin-bottom:12px}
  .section-link{min-height:44px}
  .rank-list{padding:4px 16px}
  .rank-card{grid-template-columns:36px minmax(0,1fr);row-gap:4px;padding:12px 0;gap:4px 12px}
  .rank-no{width:32px;height:32px;font-size:13px}
  .rank-amount{grid-column:2;flex-direction:row;align-items:center;gap:10px;text-align:left}
  .rank-amount .bar{margin-top:0;flex:1}
  .region-grid{grid-template-columns:1fr 1fr;gap:10px}
  .region-card{padding:14px 15px;min-height:86px}
  .chip{min-height:48px}
  .tool-doc{padding:20px 18px}
  .archive-item summary{padding:12px 16px}
  .archive-body{padding:6px 16px 14px}
  .archive-link{min-height:44px}
  .about-copy,.about-card{padding:20px 18px}
  .btn{min-height:44px;padding:9px 16px}
  .crumbs a{min-height:44px}
  .toc a{min-height:44px}
  .text-link,.section-link{min-height:44px}
  .article-head{padding:20px 18px 18px}
  .article-head h1{font-size:25px}
  .lead{padding:16px 18px;font-size:15.5px}
  .pre-blocks{padding:4px 18px 12px}
  .prose-sec{padding:20px 18px 16px}
  .prose-sec p{font-size:15.5px}
  .faq-item summary{min-height:56px}
  .faq-item summary::after{width:28px;height:28px}
  .data-table{font-size:13px;min-width:460px}
  .data-table td,.data-table th{padding:9px 10px}
  .about-list a{display:inline-flex;align-items:center;min-height:44px}
  .foot-inner{flex-direction:column;gap:14px}
  .foot-meta a{display:inline-flex;align-items:center;min-height:44px}
  .rel-card{min-height:52px}
  .stat-grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
}
@media (max-width:420px){
  .region-grid{grid-template-columns:1fr 1fr}
  .region-line{font-size:11.5px}
  .hero-title{font-size:27px}
  .search-btn{padding:0 16px}
  .mini-result-value{font-size:24px}
}

/* ---------- 모션 최소화 ---------- */
@media (prefers-reduced-motion:reduce){
  html{scroll-behavior:auto}
  *{transition:none!important;animation:none!important}
}

/* ---------- 인쇄 ---------- */
@media print{
  .site-head,.site-foot,.toc,.actions,.toast,.skip{display:none!important}
  body{background:#fff;color:#000;font-size:11.5pt}
  .wrap{max-width:none;padding:0}
  .layout.with-toc{display:block}
  .article-head,.prose-sec,.pre-blocks,.article-foot,.stat{box-shadow:none;border:1px solid #ccc}
  .prose-sec{break-inside:avoid-page}
  .table-wrap{overflow:visible;border:1px solid #ccc}
  .data-table{min-width:0;font-size:9.5pt}
  a{color:#000;text-decoration:none}
  .faq-item{break-inside:avoid}
  .lead{background:#fff;border:1px solid #ccc}
}
"""


# ==========================================================================
# 9. 빌드
# ==========================================================================
def _reset_site(site_dir: Path, verbose: bool = False) -> None:
    """생성물만 지운다(사용자가 넣어둔 파일은 건드리지 않는다)."""
    if not site_dir.exists():
        return
    for name in ("bids", "assets", "tools"):
        target = site_dir / name
        if target.is_dir():
            shutil.rmtree(target)
            if verbose:
                print(f"  · 기존 {name}/ 정리")
    for name in ("index.html", "404.html", "sitemap.xml", "robots.txt", "build.json"):
        target = site_dir / name
        if target.exists():
            target.unlink()


def build(*, output_dir: Path | str | None = None, site_dir: Path | str | None = None,
          site_url: str | None = None, exclude_sim: bool | None = None,
          verbose: bool = False) -> dict:
    output_dir = Path(output_dir or BASE_DIR / "output")
    site_dir = Path(site_dir or BASE_DIR / "site")
    site_url = (site_url or SITE_URL).rstrip("/")
    if exclude_sim is None:
        exclude_sim = os.environ.get("PSEO_EXCLUDE_SIM", "").strip() in ("1", "true", "yes")

    if not output_dir.is_dir():
        raise FileNotFoundError(f"마크다운 출력 폴더가 없습니다: {output_dir}")

    pages, problems = load_pages(output_dir, verbose=verbose)
    dropped = [p for p in pages if exclude_sim and p.is_sim]
    if exclude_sim:
        pages = [p for p in pages if not p.is_sim]

    built_at = datetime.now(KST).isoformat(timespec="seconds")
    site_dir.mkdir(parents=True, exist_ok=True)
    _reset_site(site_dir, verbose=verbose)
    (site_dir / "bids").mkdir(parents=True, exist_ok=True)
    write_assets(site_dir)

    written: list[str] = []
    for page in pages:
        out = site_dir / "bids" / f"{page.slug}.html"
        out.write_text(render_detail(page, site_url, built_at, total_pages=len(pages)),
                       encoding="utf-8")
        written.append(out.name)
        if verbose:
            print(f"  ✔ bids/{out.name}")

    (site_dir / "index.html").write_text(index_body(pages, site_url, built_at), encoding="utf-8")
    write_calculator(site_dir, site_url, built_at, pages=len(pages),
                     sim=any(p.is_sim for p in pages))
    write_lower_limit(site_dir, site_url, built_at, pages=len(pages),
                      sim=any(p.is_sim for p in pages))
    write_search(site_dir, site_url, built_at, pages=len(pages),
                 sim=any(p.is_sim for p in pages))
    write_404(site_dir, site_url, built_at)
    sitemap_count = write_sitemap(site_dir, site_url, pages, built_at)
    write_robots(site_dir, site_url)
    try:
        feed_count = write_feed(site_dir, site_url, pages, built_at)
    except Exception as exc:  # noqa: BLE001 - 피드 실패가 전체 빌드를 막지 않게
        log(f"RSS 피드 생성 실패: {exc}", "WARN")
        feed_count = 0
    cname = write_cname(site_dir, site_url)

    sim = any(p.is_sim for p in pages)
    info = {
        "site": SITE_NAME,
        "site_url": site_url,
        "built_at": built_at,
        "pages": len(pages),
        "detail_pages": len(written),
        "excluded_sim": len(dropped),
        "data_mode": "sim" if sim else "live",
        "sitemap_urls": sitemap_count,
        "feed_items": feed_count,
        "cname": cname,
        "output_dir": str(output_dir),
        "site_dir": str(site_dir),
        "problems": problems,
        "generator": "builder.py (zero-dependency)",
    }
    (site_dir / "build.json").write_text(json.dumps(info, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
    (site_dir / BUILD_MARKER).write_text("generated by pseo-engine/builder.py\n", encoding="utf-8")

    total_bytes = sum(f.stat().st_size for f in site_dir.rglob("*") if f.is_file())
    info["total_bytes"] = total_bytes
    if verbose:
        print(f"  · {len(pages)} pages · {total_bytes/1024:.1f} KB → {site_dir}")
    return info


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="pSEO 정적 HTML 사이트 생성기 (무의존성)")
    p.add_argument("--output", help="마크다운 폴더 (기본: ./output)")
    p.add_argument("--site", help="사이트 출력 폴더 (기본: ./site)")
    p.add_argument("--site-url", help="배포 도메인 (기본: PSEO_SITE_URL 또는 https://example.com)")
    p.add_argument("--exclude-sim", action="store_true",
                   help="dataMode=sim 페이지를 빌드에서 제외 (실서비스 배포용)")
    p.add_argument("--verbose", action="store_true")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    ns = _parse_args(argv if argv is not None else sys.argv[1:])
    print("=" * 62)
    print(f" 정적 사이트 빌드 · {SITE_NAME}")
    print("=" * 62)
    try:
        info = build(output_dir=ns.output, site_dir=ns.site, site_url=ns.site_url,
                     exclude_sim=ns.exclude_sim or None, verbose=ns.verbose)
    except FileNotFoundError as exc:
        log(str(exc), "FAIL")
        return 2
    except Exception as exc:  # noqa: BLE001
        log(f"빌드 실패: {exc}", "FAIL")
        raise

    log(f"리포트 {info['pages']}장 → site/bids/*.html {info['detail_pages']}개", "OK")
    log(f"메인 site/index.html · sitemap {info['sitemap_urls']}개 URL · "
        f"{info['total_bytes']/1024:.1f} KB")
    for problem in info["problems"]:
        log(problem, "WARN")
    if info["excluded_sim"]:
        log(f"시뮬레이션 {info['excluded_sim']}장 제외(--exclude-sim)", "WARN")
    if info["data_mode"] == "sim":
        log("모든 페이지가 시뮬레이션 표본입니다. 실서비스 배포 전 --exclude-sim 또는 API 키를 사용하세요.", "WARN")
    if info["site_url"].endswith("example.com"):
        log("PSEO_SITE_URL(또는 --site-url)이 설정되지 않아 canonical/sitemap이 example.com입니다.", "WARN")
    log(f"출력: {info['site_dir']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
