# DESIGN.md — 「토스·뱅크샐러드형 실용 프로덕트」 디자인 시스템

> 콘셉트: **Living Public-Bid Product** — 부드러운 쿨 라이트그레이 캔버스(`#F2F4F6`) 위에
> 흰 둥근 카드(`border-radius: 20px`)를 얹고, 선명한 토스 블루(`#3182F6`) 하나로 길을 안내하는
> 「매일 쓰는 실용 프로덕트」. 첫 화면에서 설명 대신 **검색창·미니 계산기·분포 차트가 실제로
> 작동**한다.
>
> 단일 진실 원천은 `builder.py`의 `CSS` + `calcpage.CALC_CSS` + `limitpage.LIMIT_CSS` +
> `searchpage.SEARCH_CSS`이며, 빌드가 이를 합쳐 `site/assets/style.css`를 만든다.
> (루트 `assets/style.css`는 참고용 사본 — 배포되지 않는다.)

## 1. 디자인 토큰

| 토큰 | 값 | 쓰임 |
|---|---|---|
| `--bg` | `#F2F4F6` | 페이지 캔버스(부드러운 쿨 라이트그레이) |
| `--surface` | `#FFFFFF` | 카드·입력면·헤더 |
| `--surface-2` | `#F9FAFB` | 카드 안 보조 박스(출처·표 머리) |
| `--ink` | `#191F28` | 제목·본문 핵심 잉크 |
| `--ink-2` | `#4E5968` | 본문 보조 |
| `--muted` | `#8B95A1` | 캡션·메타 |
| `--line` | `#E5E8EB` | 은은한 구분선·카드 테두리 |
| `--line-strong` | `#D1D6DB` | 강조 구분선 |
| `--brand` | `#3182F6` | 토스 결 블루 — 주요 버튼·활성 상태·막대 |
| `--brand-hover` | `#1B64DA` | 블루 버튼 hover·눌림 |
| `--brand-weak` | `#EBF3FE` | 연한 블루 틴트 — 결과 박스·선택 상태·배지 |
| `--brand-ink` | `#1B64DA` | 흰 바탕 위 블루 **텍스트**(링크·강조 숫자, WCAG AA) |
| `--up` / `--down` / `--flat` | `#F04452` / `#3182F6` / `#8B95A1` | 등락(상승=붉음, 하락=푸름) |
| `--accent` / `--accent-weak` | `#B25E09` / `#FFF4E0` | 시뮬레이션 표본·경고 |
| `--mint` `#00B8A9` · `--purple` `#7C5CFC` · `--amber` `#F59E0B` · `--pink` `#F66570` · `--teal` `#22B8CF` (+ 각 `-weak` 틴트) | | 아이콘 배지·차트 막대의 절제된 소프트 컬러 |
| `--radius` | `20px` | 카드 모서리 (`--radius-sm:12px` 입력·버튼, `--radius-xs:8px`) |
| `--shadow` | `0 2px 12px rgba(0,0,0,.04)` | 카드 미세 elevation |
| `--shadow-hover` | `0 8px 24px rgba(0,0,0,.08)` | 카드 hover |
| `--max` | `1120px` | 지면 폭 |

- 그림자는 `--shadow` / `--shadow-hover` 두 단계만. 그라디언트 **0개**, `backdrop-filter` **0개**.
- 캔버스는 항상 `--bg`. 섹션 교차 배경으로 리듬을 만들지 않고, **흰 카드가 캔버스 위에 뜨는**
  방식으로만 계층을 만든다.
- 색은 토큰만 쓴다. 새 색을 추가하기 전에 이 표를 먼저 고친다.

## 2. 타이포그래피

- 서체: `Pretendard Variable` → `Pretendard` → 시스템 산세리프 폴백. 외부 CDN 없음.
- 숫자: 모든 금액·건수·비율·순위·표 셀·KPI에 `font-variant-numeric: tabular-nums`.
- 줄바꿈: 제목·리드·카드 제목에 `word-break: keep-all` (+ 긴 값은 `overflow-wrap:anywhere`).
- 스케일(데스크톱 → 모바일):
  - 히어로 제목(h1): `clamp(30px, 4.4vw, 52px)` → 27~30px, weight 800, letter-spacing −0.04em
  - 섹션 제목(h2): 20~25px, weight 800, letter-spacing −0.03em
  - 카드 제목: 19px weight 800
  - 미니 계산기 결과: 24~32px weight 800, letter-spacing −0.035em
  - 상세 기사 제목(h1): 25~36px weight 800
  - 리드: 17px → 15.5px, weight 600
  - 본문: 16px, line-height 1.85
  - 캡션·메타: 12.5px, `--muted`

## 3. 레이아웃 규칙

- `.wrap`: `max-width:1120px`, 좌우 `20px`(모바일 `16px`).
- **첫 화면(Above the Fold)**: 헤더 → 히어로(친근한 헤드라인 + 오늘 집계 한 줄 요약 →
  **진짜 작동하는 통합 검색창** → 원클릭 인기 필터 칩) → **2열 대시보드 카드**(즉석 미니
  낙찰하한가 계산기 · 이번 주 분야별 입찰 분포 막대 차트 + 공고 많은 지역 칩).
  설명용 런처 격자·`01/02/03` 번호는 두지 않는다.
- 이어서 예산 TOP 10(흰 카드 안 랭킹 리스트, 순위 원형 배지 + 금액 `tabular-nums`),
  지역별 카드 그리드, 분야별 칩, 도구 3종(둥근 카드 3열, 아이콘 배지), 지난 주차 아카이브,
  자동화 소개(2열 카드), 푸터.
- 카드: `background: var(--surface); border-radius: 20px; border: 1px solid rgba(229,232,235,.7);
  box-shadow: var(--shadow)`.
- 표: `overflow-x:auto` 래퍼 안에서만 가로 스크롤. 숫자 열은 오른쪽 정렬·`tabular-nums`.
- 아이콘은 **소프트 컬러 아이콘 배지**(`.icon-badge.icon-blue|mint|purple|amber…`, 44px 둥근
  사각형 + 22px 인라인 선 SVG)로 도구·차트에만 절제해 붙인다. 장식 일러스트·이모지는 금지.

## 4. 컴포넌트

- **검색창** `.search-box`: 흰 둥근 카드(22px) + 미세 그림자, 안에 52px 입력 + 토스 블루
  `검색하기` 버튼. `action="tools/bid-search.html" method="get"`으로 제출해
  `/tools/bid-search.html?q=...` 결과로 이동한다.
- **인기 필터 칩** `.quick-chip`: 흰 알약(pill) 40px(모바일 44px), 첫 칩 `마감 임박`은
  `--brand-weak` 틴트. `?cat=시설공사`, `?region=경남`, `?sort=close`로 바로 연결.
- **미니 계산기** `.mini-calc`: `.mini-input`은 캔버스색 입력면(14px), `1억·3억·5억` 칩,
  `--brand-weak` 결과 박스에 낙찰하한가(공사 10억 미만 2026 개정 89.745%, 사정률 100% 기준)를
  실시간 표시. 가짜 목업이 아니라 실제 JS 계산(`MINI_CALC_JS`).
- **분포 차트** `.dist-card`: 서버(빌더)가 이번 주 DB 집계값으로 그리는 수평 막대
  (`.dist-track` 10px 라운드 트랙 + 소프트 컬러 막대, 상위 6개 분야 건수·비중)와 `.region-pill`.
- 버튼 `.btn`: 흰 바탕 + `--line` 1px + 12px 모서리 + 40px 높이(모바일 44px). 주요 버튼
  `.btn-primary`·`.btn-bid`는 `#3182F6` 바탕 + 흰 글자, hover `#1B64DA`.
- 입력 `.input-money`, 검색 필터 입력·셀렉트: `--bg` 바탕 + 14px 모서리, focus 시
  `border-color: var(--brand)` + 3px 블루 링(또는 `box-shadow`).
- 선택 칩·세그먼트(`.preset`, `.chip-btn`, `.seg-btn`, `.fcat`, `.sort`): 둥근 알약/12px.
  선택 상태(`.on`, `aria-pressed="true"`)는 `--brand` 바탕 + 흰 글자 또는 `--brand-weak` 틴트.
- 결과 박스 `.rc-main`: 단색 `--brand` 바탕 + 흰 글자 + 블루 그림자. `.rc`는 흰 카드.
- 표 머리: `--surface-2` 바탕, 12.5px weight 750, 아래 `--line`.
- FAQ: `<details>` 한 줄 구분, `+`/`−`는 `--bg` 원형 배지.
- 등락 `.delta`: 색 글자 + 기호, 배경 없음.
- 토스트: `#191F28` 바탕, 14px 모서리.

## 5. 모바일 390px 규칙

- 모든 버튼·탭·칩·정렬·링크(`.btn`, `.quick-chip`, `.mini-chip`, `.region-pill`, `.preset`,
  `.chip-btn`, `.seg-btn`, `.fcat`, `.sort`, `.jump`, `.site-nav a`, `.archive-link`,
  `.rel-card`, `.card-link`, `.section-link`, 푸터 링크, 문서 내 링크) **최소 높이 44px**.
- 가로 넘침 0 (`document.documentElement.scrollWidth <= innerWidth`).
- 넓은 표는 `.table-wrap` 안에서만 가로 스크롤. 계산기 표(`.calc-table`)는 ≤560px에서
  글자 크기를 줄여 스크롤 없이 한 화면에 들어오게 한다.
- 헤더: 브랜드 한 줄(높이 최소) + 가로 스크롤 내비게이션 한 줄(스크롤바 숨김).
- 대시보드 2열은 ≤960px에서 1열. 도구 3열은 ≤960px에서 1열.

## 6. 접근성

- 글자 대비: `--ink` 16.4:1, `--ink-2` 7.0:1, `--brand-ink` 5.4:1 (흰 바탕) — WCAG AA.
  `--muted`(#8B95A1)는 캡션 전용. 블루 버튼 위 흰 글자는 16px+ 굵은 라벨(큰 글자 기준).
- 포커스 표시를 지우지 않는다. `:focus-visible`에 2px `--brand` 아웃라인.
- `prefers-reduced-motion`에서는 전환·스크롤 부드러움을 끈다.
- 장식 SVG 일러스트·이모지 아이콘 없음. 아이콘은 기능 표시용 인라인 선 SVG 배지만.

## 7. 금지 패턴 (AI 슬롭 회피)

1. `01 / 02 / 03` 번호 붙은 네모 테두리 런처 격자, "빠른 업무 도구" 같은 딱딱한 문구.
2. 보라·파랑 그라디언트, 그라디언트 텍스트·블롭, 어두운 남색 그라디언트 배경.
3. 글래스모피즘(`backdrop-filter: blur`), 반투명 카드, 격자 오버레이.
4. 네온·글로우, 과한 `box-shadow` 더미(허용은 `--shadow`/`--shadow-hover` 두 단계만).
5. 의미 없는 3열 아이콘 기능 카드, 가짜 목업 일러스트(미니 계산기·차트는 실제 데이터·실제 계산).
6. 이모지 아이콘, 스톡 일러스트, 장식용 랜딩 카피("혁신적인", "지금 시작하세요").
7. 차가운 1px 와이어프레임 격자 나열(헤어라인 표는 데이터 표 안에서만).
8. 거대한 빈 여백 위 가운데 정렬 히어로 + 스크롤 유도 화살표.
9. 자동 다크 모드 반전 — 단일 라이트 테마만 둔다.
10. 애니메이션 남발(패럴랙스, 바운스, hover 등장). 전환은 150ms 색·그림자 변화만.
11. 모바일 44px 미만 탭 타깃, 가로 넘침, `word-break: break-all`로 한글이 쪼개지는 줄바꿈.
12. 표 숫자 왼쪽 정렬·비례폭 숫자, `tabular-nums` 누락.
13. 정보 없는 장식 구분선·스톡 일러스트. 구분은 카드 간격과 `--line`으로만.
14. 기존 URL·JSON-LD·계산/검색 로직을 바꾸는 "개선".

## 8. 검수 체크리스트 (배포 후 실브라우저)

- [ ] `/`, `/tools/bid-search.html`, `/tools/bid-calculator.html`, `/tools/bid-lower-limit.html`,
      최근 `/bids/` 1편을 1440px·390px에서 연다.
- [ ] 홈 검색창에 검색어 입력→`검색하기`→`/tools/bid-search.html?q=...`로 이동해 결과가 보인다.
- [ ] 홈 인기 필터 칩(시설공사·경남 등) 클릭→검색 결과가 필터된 상태로 열린다.
- [ ] 홈 미니 계산기에 기초금액 입력/1억·3억·5억 클릭→낙찰하한가가 즉시 바뀐다
      (1억 → 89,745,000원).
- [ ] `scrollWidth <= innerWidth` (양쪽 너비 모두).
- [ ] 390px에서 버튼·탭·링크 높이 ≥ 44px (주요 컨트롤 전수).
- [ ] 첫 화면(1440×900, 390×844)에 검색창·필터 칩·미니 계산기·분포 차트가 보인다.
- [ ] 표 숫자 오른쪽 정렬 + `tabular-nums`.
- [ ] 스크린샷 저장: `browser/g2b-toss-*.png`.
