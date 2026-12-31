# DESIGN.md — 「경제지·공공데이터 입찰 브리핑 지면」 디자인 시스템

> 콘셉트: **High-trust Public Data Broadsheet** — 신문 경제면처럼 차분한 흰 종이 위에
> 1px 헤어라인으로 칸을 나누고, 숫자는 표(table)처럼 정렬해 보여 주는 공공데이터 지면.
> 단일 진실 원천은 `builder.py`의 `CSS` + `calcpage.CALC_CSS` + `limitpage.LIMIT_CSS` +
> `searchpage.SEARCH_CSS`이며, 빌드가 이를 합쳐 `site/assets/style.css`를 만든다.
> (루트 `assets/style.css`는 참고용 사본 — 배포되지 않는다.)

## 1. 디자인 토큰

| 토큰 | 값 | 쓰임 |
|---|---|---|
| `--bg` | `#FFFFFF` | 페이지 바탕(종이) |
| `--surface` | `#FFFFFF` | 칸·표·입력면 |
| `--surface-2` | `#F6F7F9` | 쿨그레이 종이 면 — 섹션 교차, 표 헤더, 보조 상자 |
| `--ink` | `#0F172A` | 제목·본문 핵심 잉크 |
| `--ink-2` | `#475569` | 본문 보조 |
| `--muted` | `#64748B` | 캡션·메타 |
| `--line` | `#E2E6EC` | 1px 헤어라인 (모든 구분의 기본) |
| `--line-strong` | `#C3CBD8` | 강조 구분선·입력 테두리 hover |
| `--brand` | `#102A5C` | 딥 네이비 — 사이트의 유일한 포인트 색 |
| `--brand-hover` | `#1D428A` | 링크·버튼 hover |
| `--brand-weak` | `#EEF2F7` | 선택 상태·안내 상자의 연한 틴트 |
| `--up` / `--down` / `--flat` | `#B91C1C` / `#1D4ED8` / `#64748B` | 등락 표시 전용 (상승=붉음, 하락=푸름 — 한국 금융 관행) |
| `--accent` | `#8A3B12` | 경고·시뮬레이션 표본 표시에만 절제 사용 |
| `--radius` | `2px` | 기본 모서리 — 신문 지면처럼 거의 각지게 |
| `--max` | `1160px` | 지면 폭 |

- 그림자(`box-shadow`)는 **0개**. 깊이 표현은 헤어라인·면 색 차이·굵기로만 한다.
- 그라디언트는 **0개**. `backdrop-filter`, 격자 오버레이, 글로우, 네온 없음.
- 색은 `--brand` 1색 + 등락 2색만. 새 색을 추가하기 전에 토큰 표를 먼저 고친다.

## 2. 타이포그래피

- 서체: `Pretendard Variable` → `Pretendard` → 시스템 산세리프 폴백. 외부 CDN 없음.
- 숫자: 모든 금액·건수·비율·순위·표 셀·KPI에 `font-variant-numeric: tabular-nums`.
- 줄바꿈: 제목·리드·카드 제목에 `word-break: keep-all` (+ 긴 값은 `overflow-wrap:anywhere`).
- 본문 줄 길이: `max-width: 72ch` (≤ 72~80자). 리드 `max-width: 60ch`.
- 스케일(데스크톱 → 모바일):
  - 1면 제목(h1): 40px → 27px, weight 800, letter-spacing −0.03em
  - 지면 섹션 제목(h2): 24px → 20px, weight 800
  - 상세 기사 제목(h1): 36px → 26px
  - 도구 페이지 제목(h1): 34px → 26px
  - 리드: 17px → 15.5px, line-height 1.75
  - 본문: 16.5px → 16px, line-height 1.85
  - 캡션·메타: 12.5px, `--muted`

## 3. 레이아웃 규칙

- `.wrap`: `max-width:1160px`, 좌우 `20px`(모바일 `16px`).
- 1px 헤어라인으로 칸을 나눈다. 카드에 둥근 모서리·그림자를 다시 넣지 않는다.
- 1면 순서(Above the Fold): 헤더 → 지면 머리(kicker·h1·lead) → **KPI 4칸 헤어라인 스트립**
  → **빠른 업무 도구 3종 런처**. 1440×900과 390×844 첫 화면 안에 도구 런처 3개가 들어와야 한다.
- KPI 스트립: 4열, 칸 사이 1px 세로 헤어라인, 위아래 1px 가로선. 카드가 아니다.
- 도구 런처: 3열(모바일 1열). 번호(01·02·03) + 이름 + 한 줄 설명 + 화살표. 박스 전체가 링크.
- 표: `overflow-x:auto` 래퍼 안에서만 가로 스크롤. 숫자 열은 오른쪽 정렬·`tabular-nums`.
- 섹션 교차 배경: 흰색 ↔ `--surface-2`로 리듬을 만든다.
- 푸터: `--surface-2` 면 + 위쪽 2px 네이비 선.

## 4. 컴포넌트

- 버튼 `.btn`: 흰 바탕, 1px `--line`, 각진 모서리(2px), weight 650. hover는 테두리·글자 네이비.
  주요 버튼 `.btn-bid`, `.btn-primary`는 네이비 바탕 + 흰 글자.
- 입력: 1px `--line`, 흰 바탕, focus 시 `outline: 2px solid var(--brand)` + `outline-offset: 1px`.
- 선택 칩·프리셋(`.preset`, `.chip-btn`, `.seg-btn`, `.fcat`, `.sort`): 2px 모서리, 1px 테두리.
  선택 상태(`.on`, `aria-pressed="true"`)는 `--brand-weak` 바탕 + `--brand` 테두리·글자.
- 결과 박스 `.rc-main`: 그라디언트 대신 **단색 `--brand` 바탕 + 흰 글자**.
- 표 머리: `--surface-2` 바탕, 12.5px weight 700, 아래 1px `--line-strong`.
- FAQ: `<details>` 한 줄 구분 헤어라인, 카드·그림자 없음.
- 등락 `.delta`: 알약 배지 없이 색 글자 + ▲/▼. 배경 없음.
- 토스트: 잉크색(`#0F172A`) 바탕, 각진 모서리.

## 5. 모바일 390px 규칙

- 모든 버튼·탭·칩·정렬·링크(`.btn`, `.preset`, `.chip-btn`, `.seg-btn`, `.fcat`, `.sort`,
  `.jump`, `.site-nav a`, `.archive-link`, `.rel-card`, 푸터 링크) **최소 높이 44px**.
- 본문 가로 넘침 0 (`document.documentElement.scrollWidth <= innerWidth`).
- 넓은 표는 `.table-wrap` 안에서만 가로 스크롤. 계산기 표(`.calc-table`)는 ≤560px에서
  글자 크기를 줄여 스크롤 없이 한 화면에 들어오게 한다.
- 헤더 높이 최소화: 브랜드 한 줄 + 가로 스크롤 내비게이션 한 줄(스크롤바 숨김).

## 6. 접근성

- 글자 대비 WCAG AA 이상: `--ink` 17.4:1, `--ink-2` 7.6:1, `--muted` 4.8:1, `--brand` 13.9:1 (흰 바탕).
- 포커스 표시를 지우지 않는다. `:focus-visible`에 2px 네이비 아웃라인.
- `prefers-reduced-motion`에서는 전환·스크롤 부드러움을 끈다.
- 아이콘은 텍스트 기호(→ · ▲ ▼)만. 이모지·스톡 일러스트·장식 SVG 없음.

## 7. 금지 패턴 (Impeccable 63룰 — AI 슬롭 회피)

1. 보라·파랑 그라디언트 히어로, 그라디언트 텍스트, 그라디언트 블롭.
2. 글래스모피즘(`backdrop-filter: blur`), 반투명 카드, 격자 오버레이.
3. 네온·글로우, `box-shadow`로 띄운 카드 더미.
4. 16px 이상 둥근 모서리 카드·알약 배지 남발.
5. 의미 없는 3열 아이콘 기능 카드, 장식용 목업(mini-calc) 일러스트.
6. 이모지 아이콘, 스톡 일러스트, 장식용 랜딩 카피("혁신적인", "지금 시작하세요").
7. "AI가 만든 듯한" 보라-인디고-시안 팔레트, 어두운 네이비 그라디언트 배경.
8. 히어로 가운데 정렬 + 거대한 여백 + 스크롤 유도 화살표.
9. 자동 다크 모드 반전(종이 지면 정체성을 깬다). — 단일 라이트 테마만 둔다.
10. 애니메이션 남발(hover 등장, 패럴랙스, 바운스). 전환은 120~150ms 색·테두리 변화만.
11. 모바일에서 44px 미만 탭 타깃, 가로 넘침, `word-break: break-all`로 한글이 쪼개지는 줄바꿈.
12. 표 숫자 왼쪽 정렬·비례폭 숫자(숫자 폭이 흔들리는 것), `tabular-nums` 누락.
13. 정보 없는 장식 구분선·라운드 아이콘 배경. 구분은 1px 헤어라인으로만.
14. 기존 URL·JSON-LD·계산 로직을 바꾸는 "개선".

## 8. 검수 체크리스트 (배포 후 실브라우저)

- [ ] `/`, `/tools/bid-search.html`, `/tools/bid-calculator.html`, `/tools/bid-lower-limit.html`,
      최근 `/bids/` 1편을 1440px·390px에서 연다.
- [ ] `scrollWidth <= innerWidth` (양쪽 너비 모두).
- [ ] 390px에서 버튼·탭·링크 높이 ≥ 44px (주요 컨트롤 전수).
- [ ] 첫 화면(1440×900, 390×844) 안에 도구 런처 3개가 보인다.
- [ ] 표 숫자 오른쪽 정렬 + `tabular-nums`.
- [ ] 스크린샷 저장: `browser/g2b-redesign-*.png`.
