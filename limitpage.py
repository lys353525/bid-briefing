# -*- coding: utf-8 -*-
"""입찰동향 브리핑 — 복수예가·낙찰하한가 계산기 페이지 (tools/bid-lower-limit.html).

builder.py 가 매일 빌드할 때 이 모듈로 `site/tools/bid-lower-limit.html` 을 만든다.
(수동 HTML 을 넣으면 다음 빌드에서 지워지므로 반드시 빌더를 통해 생성한다.)

구성
  계산 참조함수 : ceil_won / estimate_price / lower_limit / generate_evals /
                  draw_picks / average_estimate / simulate / sajung_table / to_csv
                  (화면의 자바스크립트와 같은 산식 — selftest.py 가 이 함수들을 검증)
  LIMIT_CSS     : style.css 뒤에 붙는 도구 전용 스타일(변수만 사용 → 다크모드 자동 대응)
  LIMIT_JS      : 계산 로직(순수 바닐라 JS, 외부 라이브러리 0, 입력값 서버 전송 0)
  body_html()   : <main> 안쪽 HTML + 스크립트
  ld_json()     : WebApplication + BreadcrumbList + FAQPage 구조화 데이터

숫자 기준(2026-12 확인)
  · 예정가격 = 기초금액 × 사정률(%). 복수예비가격은 기초금액 ±2%(국가·조달청) 또는
    ±3%(지방자치단체: 0~+3% 7개, 0~−3% 8개) 범위에서 서로 다른 15개를 만들고,
    그중 4개를 추첨해 산술평균한 금액이 예정가격이다. 원 미만은 절상.
  · 낙찰하한가 = 예정가격 × 낙찰하한율
    A값 반영 시 = (예정가격 − A값) × 낙찰하한율 + A값
  · 2026년 개정: 1/30 공사, 5/26 물품·일반용역·기술용역, 7/27 중소기업간 경쟁 — 주요 구간 2%p 상향.
"""
from __future__ import annotations

import json
import math
import random

from config import SITE_NAME

TOOL_PATH = "tools/bid-lower-limit.html"
TOOL_TITLE = (
    "나라장터 복수예가·낙찰하한가 계산기 (사정률·투찰금액 시뮬레이터) — 입찰동향 브리핑"
)
TOOL_DESC = (
    "기초금액과 복수예가 변동폭(±2%·±3%)을 넣으면 예비가격 15개와 4개 추첨을 시뮬레이션해 "
    "예정가격(사정률)을 산출하고, 낙찰하한율 프리셋(공사·용역·물품)과 A값(순공사원가) 반영 "
    "공식으로 낙찰하한가·투찰금액을 계산합니다. 사정률 구간별 비교표 복사와 CSV 다운로드까지 "
    "무료·설치 없음."
)

# --------------------------------------------------------------------------
# 낙찰하한율 프리셋
#   old = 종전(2025년까지) 구간별 값, cur = 2026년 개정 상향 기준 값.
#   발주기관·추정가격 구간·세부기준마다 다르므로 화면에 '기관별' 표기를 둔 값은
#   대표 예시일 뿐이다. 최종 값은 공고문의 낙찰자 결정방법을 확인해야 한다.
# --------------------------------------------------------------------------
PRESETS: dict[str, list[dict]] = {
    "build": [
        {"label": "10억 미만", "old": 87.745, "cur": 89.745},
        {"label": "10~50억", "old": 86.745, "cur": 88.745},
        {"label": "50~100억", "old": 85.495, "cur": 87.495},
        {"label": "100~300억(지방)", "old": 79.995, "cur": 81.995},
        {"label": "기타·기관별", "old": 82.995, "cur": 84.995},
        {"label": "기타·기관별", "old": 80.495, "cur": 82.495},
    ],
    "service": [
        {"label": "고시금액 미만", "old": 87.745, "cur": 89.745},
        {"label": "고시금액 이상(일반)", "old": 84.245, "cur": 86.245},
        {"label": "10억 이상(기술)", "old": 79.995, "cur": 81.995},
        {"label": "기타·기관별", "old": 82.995, "cur": 84.995},
        {"label": "기타·기관별", "old": 80.495, "cur": 82.495},
    ],
    "goods": [
        {"label": "고시금액 미만(적격)", "old": 84.245, "cur": 86.245},
        {"label": "고시금액 이상(적격)", "old": 80.495, "cur": 82.495},
        {"label": "중소기업간 경쟁", "old": 87.995, "cur": 89.995},
        {"label": "기타·기관별", "old": 87.745, "cur": 89.745},
    ],
    "direct": [],
}

BIZ_LABELS = {
    "build": "공사",
    "service": "용역",
    "goods": "물품",
    "direct": "2단계·직접입력",
}


# --------------------------------------------------------------------------
# 계산 참조함수 (LIMIT_JS 와 같은 산식 — selftest.py 단위 테스트 대상)
# --------------------------------------------------------------------------
def ceil_won(value: float) -> int:
    """원 미만 절상(올림). 부동소수점 오차는 1e-6 로 흡수한다."""
    return int(math.ceil(float(value) - 1e-6))


def estimate_price(base: int, sajung_pct: float) -> int:
    """예정가격 = 기초금액 × 사정률(%). 원 미만 절상."""
    if base <= 0:
        raise ValueError("기초금액은 0보다 커야 합니다.")
    if sajung_pct <= 0:
        raise ValueError("사정률은 0보다 커야 합니다.")
    return ceil_won(base * sajung_pct / 100.0)


def lower_limit(estimate: int, floor_rate: float, a_value: int = 0) -> int:
    """낙찰하한가.

    A값 미적용: 예정가격 × 낙찰하한율
    A값 적용  : (예정가격 − A값) × 낙찰하한율 + A값
    결과는 원 미만 절상.
    """
    if estimate <= 0:
        raise ValueError("예정가격은 0보다 커야 합니다.")
    if not (0 < floor_rate <= 100):
        raise ValueError("낙찰하한율은 0보다 크고 100 이하여야 합니다.")
    if a_value < 0:
        raise ValueError("A값은 0 이상이어야 합니다.")
    if a_value > 0:
        if a_value >= estimate:
            raise ValueError("A값은 예정가격보다 작아야 합니다.")
        return ceil_won((estimate - a_value) * floor_rate / 100.0 + a_value)
    return ceil_won(estimate * floor_rate / 100.0)


def spread_bounds(base: int, spread_pct: float = 2.0) -> tuple[int, int]:
    """기초금액 ±spread% 범위의 정수 최솟값·최댓값(포함)."""
    low = int(math.ceil(base * (1 - spread_pct / 100.0) - 1e-9))
    high = int(math.floor(base * (1 + spread_pct / 100.0) + 1e-9))
    return low, high


def generate_evals(base: int, spread_pct: float = 2.0,
                   rng: random.Random | None = None) -> list[int]:
    """서로 다른 복수예비가격 15개를 만든다.

    · ±2%(국가·조달청): 기초금액 ±2% 범위 전체에서 15개.
    · ±3%(지방자치단체): 0~+3% 범위 7개, 0~−3% 범위 8개.
    반환 목록의 순서는 무작위(번호 1~15).
    """
    if base <= 0:
        raise ValueError("기초금액은 0보다 커야 합니다.")
    rng = rng or random.Random()
    if abs(spread_pct - 3.0) < 1e-9:
        groups = [
            (int(round(base)), int(math.floor(base * 1.03 + 1e-9)), 7),
            (int(math.ceil(base * 0.97 - 1e-9)), base - 1, 8),
        ]
    else:
        low, high = spread_bounds(base, spread_pct)
        groups = [(low, high, 15)]

    seen: set[int] = set()
    out: list[int] = []
    for lo, hi, count in groups:
        pool = [v for v in range(lo, hi + 1) if v not in seen]
        if len(pool) < count:
            raise ValueError("기초금액이 너무 작아 예비가격 15개를 만들 수 없습니다.")
        for v in rng.sample(pool, count):
            seen.add(v)
            out.append(v)
    rng.shuffle(out)
    return out


def draw_picks(evals: list[int], rng: random.Random | None = None,
               count: int = 4) -> list[int]:
    """15개 중 4개 추첨(각 추첨은 독립 — 같은 번호가 두 번 뽑힐 수 있다)."""
    if len(evals) != 15:
        raise ValueError("예비가격은 15개여야 합니다.")
    rng = rng or random.Random()
    return [evals[rng.randrange(len(evals))] for _ in range(count)]


def average_estimate(values: list[int]) -> int:
    """추첨된 4개 값의 산술평균 → 예정가격(원 미만 절상)."""
    if not values:
        raise ValueError("추첨된 예비가격이 없습니다.")
    return ceil_won(sum(values) / len(values))


def simulate(base: int, spread_pct: float = 2.0,
             rng: random.Random | None = None) -> dict:
    """예비가격 15개 생성 → 4개 추첨 → 예정가격·사정률."""
    rng = rng or random.Random()
    evals = generate_evals(base, spread_pct, rng)
    picks = draw_picks(evals, rng)
    estimate = average_estimate(picks)
    return {
        "base": base,
        "spread": spread_pct,
        "evals": evals,
        "picks": picks,
        "estimate": estimate,
        "sajung": estimate / base * 100.0,
        "low": min(evals),
        "high": max(evals),
    }


def sajung_steps(spread_pct: float = 2.0, step: float = 0.5) -> list[float]:
    """사정률 구간: 100 ± spread% 를 step 간격으로."""
    if spread_pct <= 0 or step <= 0:
        raise ValueError("변동폭과 간격은 0보다 커야 합니다.")
    n = int(round(spread_pct / step))
    return [round(100.0 + i * step, 4) for i in range(-n, n + 1)]


def sajung_table(base: int, floor_rate: float, a_value: int = 0,
                 spread_pct: float = 2.0, step: float = 0.5) -> list[dict]:
    """사정률 구간별 예정가격·낙찰하한가·기초금액 대비 투찰률."""
    rows: list[dict] = []
    for sajung in sajung_steps(spread_pct, step):
        est = estimate_price(base, sajung)
        lim = lower_limit(est, floor_rate, a_value)
        rows.append({
            "sajung": sajung,
            "estimate": est,
            "limit": lim,
            "ratio": lim / base * 100.0,
        })
    return rows


def to_csv(rows: list[dict], *, base: int, floor_rate: float,
           a_value: int = 0) -> str:
    """사정률 구간표를 CSV 문자열로(엑셀용, BOM 은 붙이지 않는다 — 다운로드 시 JS가 붙임)."""
    lines = [
        "구분,값",
        f"기초금액(원),{base}",
        f"낙찰하한율(%),{floor_rate:.3f}",
        f"A값(원),{a_value}",
        "",
        "사정률(%),예정가격(원),낙찰하한가(원),기초금액 대비 투찰률(%)",
    ]
    for r in rows:
        lines.append(
            f"{r['sajung']:.1f},{r['estimate']},{r['limit']},{r['ratio']:.3f}"
        )
    return "\r\n".join(lines) + "\r\n"


# --------------------------------------------------------------------------
# 자주 묻는 질문 (화면용 HTML + 구조화 데이터용 평문)
# --------------------------------------------------------------------------
FAQ_ITEMS: list[tuple[str, str, str]] = [
    (
        "복수예비가격 15개 중 4개를 추첨하면 예정가격은 어떻게 정해지나요?",
        "<p>발주기관은 입찰서 제출 마감일 5일 전까지 <b>기초금액</b>을 공개하고, 그 ±2%(국가·조달청) "
        "또는 ±3%(지방자치단체) 범위에서 서로 다른 <b>복수예비가격 15개</b>를 만들어 둡니다. 개찰 때 "
        "입찰자가 뽑은 4개를 산술평균한 금액이 <b>예정가격</b>입니다. 4개를 평균하므로 사정률은 100% "
        "근처로 모이지만, 정확히 어디에 떨어질지는 개찰 전에는 알 수 없습니다. "
        "<b>사정률 = 예정가격 ÷ 기초금액 × 100</b>입니다. 나라장터 전자입찰에서는 입찰자가 예비가격 "
        "번호를 2개씩 고르고 가장 많이 뽑힌 4개를 평균합니다.</p>",
        "발주기관은 입찰서 마감 5일 전까지 기초금액을 공개하고, 그 ±2%(국가·조달청) 또는 "
        "±3%(지방자치단체) 범위에서 서로 다른 복수예비가격 15개를 만듭니다. 개찰 때 뽑힌 4개의 "
        "산술평균이 예정가격입니다. 사정률 = 예정가격 ÷ 기초금액 × 100입니다.",
    ),
    (
        "A값(순공사원가)은 무엇이고, 왜 빼고 곱하나요?",
        "<p><b>A값</b>은 국민연금·국민건강보험·노인장기요양보험·산업재해보상보험료·건설근로자퇴직공제부금·"
        "산업안전보건관리비·안전관리비·품질관리비의 합산액으로, 누가 시공해도 줄일 수 없는 법정 비용입니다. "
        "공사 적격심사의 입찰가격 점수는 <b>(입찰가격 − A값) ÷ (예정가격 − A값)</b> 비율로 매기므로, "
        "하한선도 <b>(예정가격 − A값) × 낙찰하한율 + A값</b>으로 계산합니다. 예를 들어 예정가격 1억 원, "
        "A값 1,000만 원, 낙찰하한율 89.745%라면 (9,000만 원 × 89.745%) + 1,000만 원 = "
        "<b>90,770,500원</b>입니다. A값을 빼지 않고 예정가격에 바로 곱하면 하한보다 낮은 금액이 나옵니다.</p>",
        "A값은 국민연금·국민건강보험·노인장기요양보험·산업재해보상보험료·건설근로자퇴직공제부금·"
        "산업안전보건관리비·안전관리비·품질관리비의 합산액입니다. 공사 적격심사 입찰가격 점수는 "
        "(입찰가격 − A값) ÷ (예정가격 − A값) 비율로 매기므로 낙찰하한가 = (예정가격 − A값) × "
        "낙찰하한율 + A값입니다. 예정가격 1억 원, A값 1,000만 원, 하한율 89.745%면 90,770,500원입니다.",
    ),
    (
        "낙찰하한율은 공사·용역·물품이 어떻게 다른가요?",
        "<p>업무구분·추정가격 구간·발주기관의 적격심사 세부기준마다 다릅니다. 2026년 개정 기준으로 "
        "공사는 10억 원 미만 89.745%, 10억~50억 원 88.745%, 50억~100억 원 87.495%(지방 100억~300억 원 "
        "81.995%)이고, 물품 적격심사는 고시금액 미만 86.245%·고시금액 이상 82.495%, 중소기업자간 "
        "경쟁물품은 89.995%입니다. 기술용역은 고시금액 미만 89.745%부터 10억 원 이상 81.995%까지 "
        "구간별로 다릅니다. 2026년 1월 30일(공사)·5월 26일(물품·일반용역·기술용역)·7월 27일(중소기업간 "
        "경쟁) 개정으로 주요 구간이 2%p 올랐으니, 공고일과 공고문의 '낙찰자 결정방법'에 적힌 값을 "
        "고르세요.</p>",
        "업무구분·추정가격 구간·발주기관의 적격심사 세부기준마다 다릅니다. 2026년 개정 기준 공사는 "
        "10억 미만 89.745%, 10~50억 88.745%, 50~100억 87.495%, 지방 100~300억 81.995%이고, 물품 "
        "적격심사는 고시금액 미만 86.245%, 이상 82.495%, 중소기업자간 경쟁물품 89.995%입니다. "
        "2026년 1월·5월·7월 개정으로 주요 구간이 2%p 올랐으니 공고문의 낙찰자 결정방법을 확인하세요.",
    ),
    (
        "원 단위(끝수)는 어떻게 처리하나요?",
        "<p>예비가격 4개를 평균한 예정가격은 1원 미만을 <b>절상</b>(올림)합니다(나라장터 전자입찰특별"
        "유의서, 지방계약 집행기준). 이 계산기의 예정가격과 낙찰하한가도 원 미만을 절상해 표시합니다. "
        "다만 발주기관의 전산 처리에 따라 1~수 원 차이가 날 수 있고, 하한선보다 1원이라도 낮으면 "
        "적격심사 입찰가격 점수가 떨어질 수 있으므로 계산값보다 여유 있게 잡으세요.</p>",
        "예비가격 4개를 평균한 예정가격과 낙찰하한가 모두 원 미만을 절상(올림)해 표시합니다. 다만 "
        "기관 전산 처리에 따라 1~수 원 차이가 날 수 있고 하한보다 1원이라도 낮으면 점수가 떨어지므로 "
        "여유 있게 잡으세요.",
    ),
    (
        "순공사원가 98% 선(저가 입찰 배제)은 무엇인가요?",
        "<p>예정가격 100억 원 미만 공사에서는 입찰금액이 <b>예정가격 중 순공사원가(재료비+노무비+경비+"
        "그 부가가치세)의 98% 미만</b>이면 적격심사 대상에서 제외됩니다(국가계약법 제10조③, 지방계약법 "
        "제13조④). 예정가격 중 순공사원가 = 기초금액 중 순공사원가 × (예정가격 ÷ 기초금액)이므로, "
        "<b>낙찰하한가</b>와 <b>순공사원가 98% 금액</b>을 둘 다 계산해 더 높은 쪽 이상으로 투찰해야 "
        "합니다. 기초금액 중 순공사원가는 공고문·기초금액 공개 자료에 있습니다.</p>",
        "예정가격 100억 원 미만 공사는 입찰금액이 예정가격 중 순공사원가의 98% 미만이면 적격심사 "
        "대상에서 제외됩니다(국가계약법 제10조③, 지방계약법 제13조④). 낙찰하한가와 순공사원가 98% "
        "금액을 모두 계산해 더 높은 쪽 이상으로 투찰해야 합니다.",
    ),
    (
        "계산 결과와 실제 투찰금액이 왜 다른가요? 입력값은 서버로 가나요?",
        "<p>① 사정률이 추첨으로 정해져 확정값이 아닌 점, ② 원 단위 처리(절상·절사), ③ A값·순공사원가 "
        "98% 선 반영 여부, ④ 발주기관별 가산·감점과 세부기준, ⑤ 부가세 포함 여부 때문에 차이가 납니다. "
        "이 계산기는 범위를 잡는 참고용 도구이고, 최종 투찰금액은 공고문과 나라장터 투찰 화면에서 "
        "정하세요. 입력값과 계산은 방문자의 브라우저 안에서만 실행되며 서버로 보내지 않습니다. "
        "회원가입·로그인도 필요 없고 새로고침하면 입력값은 사라집니다.</p>",
        "사정률이 확정값이 아니고, 원 단위 처리·A값과 순공사원가 98% 반영 여부·기관별 세부기준·"
        "부가세 포함 여부에 따라 차이가 납니다. 최종 금액은 공고문과 나라장터 투찰 화면에서 정하세요. "
        "입력값과 계산은 브라우저 안에서만 실행되고 서버로 보내지 않습니다.",
    ),
]


def _faq_html() -> str:
    parts = []
    for idx, (q, a_html, _plain) in enumerate(FAQ_ITEMS, start=1):
        parts.append(
            f'<details class="faq-item"{" open" if idx == 1 else ""}>'
            f'<summary><span class="q">{q}</span></summary>'
            f'<div class="a">{a_html}</div></details>'
        )
    return "".join(parts)


# --------------------------------------------------------------------------
# 구조화 데이터
# --------------------------------------------------------------------------
def ld_json(site_url: str, built_at: str) -> str:
    url = f"{site_url.rstrip('/')}/{TOOL_PATH}"
    home = f"{site_url.rstrip('/')}/"
    graph = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "WebApplication",
                "@id": url + "#app",
                "name": "나라장터 복수예가·낙찰하한가 계산기 (사정률·투찰금액 시뮬레이터)",
                "url": url,
                "applicationCategory": "BusinessApplication",
                "applicationSubCategory": "입찰·계약 계산",
                "operatingSystem": "Web",
                "browserRequirements": "JavaScript",
                "inLanguage": "ko-KR",
                "isAccessibleForFree": True,
                "description": TOOL_DESC,
                "featureList": [
                    "복수예비가격 15개 생성 및 4개 추첨 시뮬레이션으로 예정가격·사정률 산출",
                    "사정률(99.0%~101.0% 등) 직접 입력 모드",
                    "낙찰하한율 프리셋(공사·용역·물품·2단계/직접입력)과 A값(순공사원가) 반영 공식",
                    "사정률 구간별 낙찰하한가 비교표 · 표 복사 · CSV 다운로드",
                ],
                "offers": {"@type": "Offer", "price": "0", "priceCurrency": "KRW"},
                "dateModified": built_at,
                "publisher": {"@type": "Organization", "name": SITE_NAME, "url": home},
            },
            {
                "@type": "BreadcrumbList",
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "홈", "item": home},
                    {"@type": "ListItem", "position": 2,
                     "name": "복수예가·낙찰하한가 계산기", "item": url},
                ],
            },
            {
                "@type": "FAQPage",
                "@id": url + "#faq",
                "mainEntity": [
                    {
                        "@type": "Question",
                        "name": q,
                        "acceptedAnswer": {"@type": "Answer", "text": plain},
                    }
                    for q, _html, plain in FAQ_ITEMS
                ],
            },
        ],
    }
    return ('<script type="application/ld+json">'
            + json.dumps(graph, ensure_ascii=False) + "</script>")


# --------------------------------------------------------------------------
# 화면 조각
# --------------------------------------------------------------------------
def _preset_buttons_html() -> str:
    """업무구분별 낙찰하한율 프리셋 버튼을 서버에서 렌더한다(JS 없이도 내용이 HTML에 남는다)."""
    blocks = []
    for biz in ("build", "service", "goods"):
        items = PRESETS[biz]
        btns = []
        for idx, item in enumerate(items):
            key = f"{biz}-{idx}"
            btns.append(
                f'<button type="button" class="preset" data-key="{key}" data-old="{item["old"]}" '
                f'data-cur="{item["cur"]}" aria-pressed="false">'
                f'<span class="preset-top">{item["label"]}</span>'
                f'<span class="preset-num"><b class="pv">{item["cur"]:.3f}%</b> '
                f'<span class="po">종전 {item["old"]:.3f}</span></span></button>'
            )
        blocks.append(
            f'<div class="preset-row preset-wrap" data-biz-panel="{biz}"'
            f'{" hidden" if biz != "build" else ""}>' + "".join(btns) + "</div>"
        )
    blocks.append(
        '<div class="preset-row preset-wrap" data-biz-panel="direct" hidden>'
        '<p class="preset-note"><b>2단계 입찰(2단계 경쟁)</b>은 1단계 통과 뒤 2단계에서 예정가격 대비 '
        '투찰 비율을 공고문에서 따로 정합니다. 프리셋이 없으므로 공고문에 적힌 비율을 아래 '
        '<b>낙찰하한율 직접 입력</b> 칸에 넣으세요. 사정률과 A값 계산은 그대로 쓸 수 있습니다.</p>'
        "</div>"
    )
    return "".join(blocks)


def body_html(root: str = "../") -> str:
    amount_chips = "".join(
        f'<button type="button" class="chip-btn" data-amount="{v}">{lab}</button>'
        for v, lab in (("100000000", "1억"), ("300000000", "3억"),
                       ("500000000", "5억"), ("1000000000", "10억"))
    )
    sajung_chips = "".join(
        f'<button type="button" class="chip-btn" data-sajung="{v}">{v}%</button>'
        for v in ("99.0", "99.5", "100.0", "100.5", "101.0")
    )
    preset_html = _preset_buttons_html()

    return f"""<main id="main">
  <div class="wrap">
    <nav class="crumbs" aria-label="위치">
      <a href="{root}index.html">홈</a><span aria-hidden="true">/</span>
      <a href="{root}index.html#tools">무료 도구</a><span aria-hidden="true">/</span>
      <span aria-current="page">복수예가·낙찰하한가 계산기</span>
    </nav>
    <header class="article-head tool-head">
      <span class="kicker">무료 계산 도구 · 설치 없음</span>
      <h1>나라장터 복수예가·낙찰하한가 계산기</h1>
      <p class="tool-lead">기초금액만 넣으면 <b>복수예비가격 15개 생성 → 4개 추첨 → 예정가격(사정률)</b>을
      시뮬레이션하고, <b>낙찰하한율 프리셋</b>과 <b>A값(순공사원가)</b> 반영 공식으로
      낙찰하한가·투찰금액을 바로 계산합니다. 사정률 구간별 비교표를 복사하거나 CSV로 내려받을 수 있고,
      입력값은 서버로 보내지 않고 방문자 브라우저 안에서만 계산합니다.</p>
      <div class="calc-jump">
        <a class="jump" href="#sim">① 복수예가 추첨</a>
        <a class="jump" href="#limit">② 낙찰하한가 계산</a>
        <a class="jump" href="#table">사정률 구간표</a>
        <a class="jump" href="#faq">자주 묻는 질문</a>
      </div>
    </header>
  </div>

  <section class="section" id="sim">
    <div class="wrap">
      <div class="section-head">
        <div>
          <h2>① 복수예가 추첨 시뮬레이션 · 예정가격(사정률) 산출</h2>
          <p class="section-sub">기초금액의 ±2%(국가·조달청) 또는 ±3%(지방자치단체) 범위에서 서로 다른
          예비가격 15개를 만들고, 그중 4개를 추첨해 산술평균한 <b>예정가격</b>을 계산합니다.
          또는 사정률을 직접 입력해 예정가격을 정할 수 있습니다. 원 미만은 절상합니다.</p>
        </div>
        <span class="section-count">클릭 한 번</span>
      </div>

      <div class="calc-grid">
        <form class="calc-card" id="priceForm" autocomplete="off" onsubmit="return false">
          <div class="field">
            <label for="baseAmount">기초금액</label>
            <div class="input-money">
              <input id="baseAmount" type="text" inputmode="numeric" value="100,000,000"
                     aria-describedby="baseHint">
              <span class="unit">원</span>
            </div>
            <div class="preset-row">{amount_chips}</div>
            <p class="hint" id="baseHint">공고문에 공개된 기초금액(부가세 포함)을 넣으세요.</p>
          </div>

          <div class="field">
            <span class="label" id="modeLabel">예정가격 산정 방법</span>
            <div class="seg" role="group" aria-labelledby="modeLabel">
              <button type="button" class="seg-btn on" data-mode="sim" aria-pressed="true">복수예가 추첨</button>
              <button type="button" class="seg-btn" data-mode="sajung" aria-pressed="false">사정률 직접 입력</button>
            </div>
          </div>

          <div id="simPanel" class="calc-panel">
            <div class="field">
              <span class="label" id="spreadLabel">예가변동폭</span>
              <div class="preset-row preset-wrap" role="group" aria-labelledby="spreadLabel">
                <button type="button" class="preset on" data-spread="2" aria-pressed="true">±2%<span class="preset-num">국가·조달청·공기업</span></button>
                <button type="button" class="preset" data-spread="3" aria-pressed="false">±3%<span class="preset-num">지방자치단체·교육청</span></button>
              </div>
              <p class="hint">국가계약은 ±2% 범위에서 15개, 지방계약은 ±3% 범위에서 15개(0~+3% 7개,
              0~−3% 8개)를 만듭니다. 공고문의 '예정가격 결정방법'이 최종입니다.</p>
            </div>
            <button type="button" class="btn btn-wide btn-sim" id="simBtn">예비가격 15개 생성 · 4개 추첨 ↻</button>
          </div>

          <div id="sajungPanel" class="calc-panel" hidden>
            <div class="field">
              <label for="sajungRate">사정률</label>
              <div class="slider-row">
                <input id="sajungRange" type="range" min="96" max="104" step="0.05" value="100"
                       aria-label="사정률 슬라이더(%)">
                <div class="input-money compact slider-num">
                  <input id="sajungRate" type="number" inputmode="decimal" step="0.01" min="80" max="120"
                         value="100.00" aria-label="사정률 직접 입력(%)">
                  <span class="unit">%</span>
                </div>
              </div>
              <div class="preset-row">{sajung_chips}</div>
              <p class="hint">예정가격 = 기초금액 × 사정률. 예비가격 4개를 평균하므로 보통 99.5%~100.5%
              처럼 100% 근처에서 정해집니다.</p>
            </div>
          </div>
        </form>

        <div class="calc-result" aria-live="polite">
          <div class="rc rc-main">
            <p class="rc-label">예정가격 (추첨 4개 평균)</p>
            <p class="rc-value" id="outEstimate">—</p>
            <p class="rc-sub" id="outSajung">사정률 —</p>
          </div>
          <div class="rc">
            <p class="rc-label">추첨된 4개 예비가격</p>
            <p class="rc-text" id="outPicks">버튼을 누르면 추첨합니다.</p>
          </div>
        </div>
      </div>

      <div class="eval-box" id="evalBox">
        <p class="eval-title">복수예비가격 15개 <span class="eval-legend">추첨된 번호는 파랗게 표시됩니다</span></p>
        <ol class="eval-grid" id="evalGrid"></ol>
      </div>
      <p class="grid-note">실제 나라장터 전자입찰에서는 입찰자가 예비가격 번호를 2개씩 고른 뒤 가장 많이
      뽑힌 4개를 평균합니다. 이 도구는 같은 원리를 '4인 추첨'으로 단순화한 참고용 시뮬레이션입니다.</p>
    </div>
  </section>

  <section class="section section-alt" id="limit">
    <div class="wrap">
      <div class="section-head">
        <div>
          <h2>② 낙찰하한율·A값 반영 낙찰하한가 계산</h2>
          <p class="section-sub">예정가격에 낙찰하한율을 곱해 <b>낙찰하한가(투찰금액 하한)</b>를 구합니다.
          공사처럼 A값이 있는 공고는 <b>(예정가격 − A값) × 낙찰하한율 + A값</b>으로 계산합니다.</p>
        </div>
      </div>

      <div class="calc-grid">
        <form class="calc-card" id="limitForm" autocomplete="off" onsubmit="return false">
          <div class="field">
            <span class="label" id="bizLabel">업무구분</span>
            <div class="seg" role="group" aria-labelledby="bizLabel">
              <button type="button" class="seg-btn on" data-biztab="build" aria-pressed="true">공사</button>
              <button type="button" class="seg-btn" data-biztab="service" aria-pressed="false">용역</button>
              <button type="button" class="seg-btn" data-biztab="goods" aria-pressed="false">물품</button>
              <button type="button" class="seg-btn" data-biztab="direct" aria-pressed="false">2단계·직접입력</button>
            </div>
          </div>

          <div class="field">
            <span class="label" id="stdLabel">프리셋 기준</span>
            <div class="seg seg-sm" role="group" aria-labelledby="stdLabel">
              <button type="button" class="seg-btn on" data-std="cur" aria-pressed="true">2026 개정 기준</button>
              <button type="button" class="seg-btn" data-std="old" aria-pressed="false">종전 기준</button>
            </div>
            <p class="hint">2026년 1월 30일(공사)·5월 26일(물품·용역)·7월 27일(중소기업간 경쟁) 개정으로
            주요 구간 낙찰하한율이 2%p 올랐습니다. 공고일에 맞는 기준을 고르세요.</p>
          </div>

          <div class="field">
            <span class="label">낙찰하한율 프리셋</span>
            {preset_html}
            <p class="hint">구간 표기는 대표 예시입니다. 발주기관·추정가격 구간·세부기준마다 달라
            최종 값은 공고문의 '낙찰자 결정방법'에 있습니다.</p>
          </div>

          <div class="field">
            <label for="floorRate">낙찰하한율 직접 입력</label>
            <div class="input-money compact">
              <input id="floorRate" type="number" inputmode="decimal" step="0.001" min="0" max="100"
                     value="89.745">
              <span class="unit">%</span>
            </div>
            <div class="preset-row">
              <button type="button" class="chip-btn" id="up2Btn">2026 개정 +2%p 적용</button>
            </div>
            <p class="hint">예: 공사 10억 미만 89.745 · 10~50억 88.745 · 50~100억 87.495(2026 개정),
            물품 고시금액 미만 86.245 · 이상 82.495 · 중소기업간 경쟁 89.995.</p>
          </div>

          <div class="field">
            <label class="switch" for="useA"><input type="checkbox" id="useA"> A값(순공사원가) 반영</label>
            <div id="aPanel" class="a-panel" hidden>
              <div class="input-money compact">
                <input id="aValue" type="text" inputmode="numeric" value="10,000,000"
                       aria-label="A값(원)">
                <span class="unit">원</span>
              </div>
              <p class="hint">A값 = 국민연금·국민건강보험·노인장기요양보험·산업재해보상보험료·건설근로자
              퇴직공제부금·산업안전보건관리비·안전관리비·품질관리비의 합산액. 공고문·기초금액 공개 시
              표시됩니다.</p>
            </div>
            <p class="hint">공사 적격심사는 (입찰가격 − A값) ÷ (예정가격 − A값) 비율로 입찰가격 점수를
            매기므로 A값이 있으면 체크하세요. 일반 물품·용역은 보통 A값 없이 예정가격 × 하한율입니다.</p>
          </div>
        </form>

        <div class="calc-result" aria-live="polite">
          <div class="rc rc-main">
            <p class="rc-label">낙찰하한가 (투찰금액 하한)</p>
            <p class="rc-value" id="outLimit">—</p>
            <p class="rc-sub" id="outLimitSub">기초금액 대비 —</p>
          </div>
          <div class="rc">
            <p class="rc-label">예정가격 / 사정률</p>
            <p class="rc-value sm" id="outEstimate2">—</p>
          </div>
          <p class="calc-note" id="outFormula">예정가격과 낙찰하한율을 입력하면 낙찰하한가가 계산됩니다.</p>
        </div>
      </div>
    </div>
  </section>

  <section class="section" id="table">
    <div class="wrap">
      <div class="section-head">
        <div>
          <h2>③ 사정률 구간별 낙찰하한가 비교표</h2>
          <p class="section-sub">사정률을 −2.0% ~ +2.0%(지방 ±3%는 −3.0% ~ +3.0%) 구간, 0.5% 간격으로
          훑어 예정가격과 낙찰하한가를 한눈에 비교합니다. 현재 입력값으로 바로 다시 계산됩니다.</p>
        </div>
        <div class="table-actions">
          <button type="button" class="btn" id="copyTable">표 복사</button>
          <button type="button" class="btn" id="csvTable">CSV 다운로드</button>
        </div>
      </div>
      <div class="table-wrap">
        <table class="data-table calc-table" id="limitTable">
          <caption class="sr-only">사정률 구간별 예정가격과 낙찰하한가</caption>
          <thead>
            <tr>
              <th scope="col">사정률</th>
              <th scope="col" class="num">예정가격</th>
              <th scope="col" class="num">낙찰하한가</th>
              <th scope="col" class="num">기초금액 대비 투찰률</th>
            </tr>
          </thead>
          <tbody id="limitTableBody">
            <tr><td colspan="4" class="calc-empty">기초금액을 입력하면 표시됩니다.</td></tr>
          </tbody>
        </table>
      </div>
      <p class="grid-note" id="tableNote">사정률 −2.0% ~ +2.0%를 0.5% 간격으로 계산했습니다.
      굵은 줄은 현재 예정가격의 사정률과 가장 가까운 행입니다. 원 미만은 절상.</p>
    </div>
  </section>

  <section class="section section-alt" id="faq">
    <div class="wrap">
      <div class="section-head">
        <div>
          <h2>복수예가·낙찰하한가 자주 묻는 질문</h2>
          <p class="section-sub">실무에서 가장 많이 확인하는 여섯 가지입니다.</p>
        </div>
      </div>
      {_faq_html()}

      <div class="source-box">
        <p class="source-title">근거와 기준</p>
        <ul class="source-list">
          <li>(계약예규) 예정가격작성기준 제44조의3(예정가격 결정 절차) — 기초금액의 ±2% 범위에서 서로
            다른 15개 복수예비가격 작성, 입찰자 4인이 4개를 추첨, 산술평균이 예정가격</li>
          <li>계약업무처리훈령 제7조 · 지방자치단체 입찰 및 계약 집행기준 — 지방계약은 ±3% 범위
            (0~+3% 7개, 0~−3% 8개) 15개, 4개 평균의 1원 미만 절상</li>
          <li>국가종합전자조달시스템 전자입찰특별유의서 제12조 — 예비가격 번호 2개 선택, 가장 많이 뽑힌
            4개 평균, 소수점 첫째 자리에서 절상</li>
          <li>(계약예규) 적격심사기준 · 조달청 시설공사 적격심사 세부기준 — 입찰가격 평점 산식
            (입찰가격 − A값) ÷ (예정가격 − A값), 낙찰하한가 = (예정가격 − A값) × 낙찰하한율 + A값</li>
          <li>2026년 개정: 1월 30일 공사, 5월 26일 물품·일반용역·기술용역, 7월 27일 중소기업간 경쟁
            물품·용역 — 주요 구간 낙찰하한율 2%p 상향</li>
          <li class="warn">낙찰하한율·A값·순공사원가 98% 선은 발주기관·추정가격 구간·계약 유형마다
            다릅니다. 이 계산기의 값은 참고용이며, 실제 입찰에서는 공고문과 나라장터 투찰 화면이
            최종입니다.</li>
          <li class="warn">이 페이지는 법률 자문이 아닙니다. 계약 판단이 걸린 사안은 발주기관 담당자나
            전문가에게 확인하세요.</li>
        </ul>
      </div>

      <div class="rel-grid">
        <a class="rel-card" href="{root}tools/bid-search.html">나라장터 입찰공고 검색 <i>→</i></a>
        <a class="rel-card" href="{root}tools/bid-calculator.html">투찰금액·보증금 계산기 <i>→</i></a>
        <a class="rel-card" href="{root}index.html#highlight">이번 주 전국 입찰 동향 <i>→</i></a>
        <a class="rel-card" href="{root}index.html#tools">무료 도구 모음 <i>→</i></a>
      </div>
    </div>
  </section>
</main>
<noscript><div class="wrap"><p class="calc-noscript">계산은 브라우저에서 실행됩니다.
브라우저의 JavaScript를 켜면 바로 사용할 수 있습니다.</p></div></noscript>
<div class="toast" id="toast" role="status" aria-live="polite"></div>
<script>{LIMIT_JS}</script>
"""


LIMIT_CSS = r"""
/* ==========================================================================
   복수예가·낙찰하한가 계산기 (builder.py 가 생성)
   색은 전부 CSS 변수를 쓰므로 다크 모드에서도 그대로 대응된다.
   ========================================================================== */
.calc-panel[hidden],.a-panel[hidden],.eval-box[hidden],.preset-row[hidden]{display:none}
/* 한글 제목이 단어 중간에서 줄바꿈되지 않게 */
body.limit-tool .tool-head h1,body.limit-tool .section-head h2{word-break:keep-all}
.seg{display:flex;flex-wrap:wrap;gap:6px}
.seg-btn{flex:1 1 auto;background:var(--surface-2);border:1px solid var(--line);border-radius:11px;
  padding:10px 12px;font-size:13.5px;font-weight:750;color:var(--ink-2);cursor:pointer;
  text-align:center;white-space:nowrap;transition:border-color .15s,background .15s,color .15s}
.seg-btn:hover{border-color:#b9cdf2;color:var(--brand);background:#f8fbff}
.seg-btn.on{border-color:var(--brand);background:var(--brand);color:#fff}
.seg-btn:focus-visible{outline:2px solid var(--brand-2);outline-offset:2px}
.seg-sm .seg-btn{padding:8px 10px;font-size:12.5px}
.btn-sim{margin-top:2px}
.a-panel{margin-top:10px}
.eval-box{margin-top:16px;background:var(--surface);border:1px solid var(--line);
  border-radius:var(--radius);padding:16px 18px;box-shadow:var(--shadow)}
.eval-title{font-size:13px;font-weight:800;color:var(--ink);display:flex;flex-wrap:wrap;
  align-items:baseline;gap:8px}
.eval-legend{font-size:11.5px;font-weight:600;color:var(--muted)}
.eval-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(126px,1fr));gap:7px;margin-top:11px}
.eval-item{display:flex;flex-direction:column;gap:1px;border:1px solid var(--line);border-radius:10px;
  padding:7px 9px;background:var(--surface-2);font-variant-numeric:tabular-nums;min-width:0}
.eval-no{font-size:10.5px;font-weight:700;color:var(--muted)}
.eval-val{font-size:13px;font-weight:750;color:var(--ink);letter-spacing:-.01em;white-space:nowrap}
.eval-item.picked{border-color:var(--brand);background:var(--brand-weak)}
.eval-item.picked .eval-no{color:var(--brand)}
.eval-item.picked .eval-val{color:var(--brand)}
.eval-pick{font-style:normal;font-size:10px;font-weight:800;color:#fff;background:var(--brand);
  border-radius:5px;padding:1px 5px;align-self:flex-start;margin-top:2px}
.switch{display:inline-flex;align-items:center;gap:9px;font-size:14px;font-weight:750;
  color:var(--ink);cursor:pointer}
.switch input{width:18px;height:18px;accent-color:var(--brand);margin:0}
.table-actions{display:flex;gap:6px;flex-wrap:wrap;flex:0 0 auto}
.preset .preset-top{font-size:11.5px;font-weight:650;color:var(--muted);line-height:1.3}
.preset .preset-num{font-size:10.5px}
.preset .pv{font-size:13.5px;font-weight:800;color:var(--ink);font-variant-numeric:tabular-nums}
.preset .po{font-weight:600;color:var(--muted)}
.preset.on .preset-top{color:var(--brand)}
.preset.on .pv{color:var(--brand)}
.preset-note{margin:0;font-size:13px;color:var(--ink-2);line-height:1.65;background:var(--brand-weak);
  border-radius:11px;padding:11px 13px;flex:1 1 100%}
.preset-note b{color:#123064}
.toast{position:fixed;left:50%;bottom:26px;transform:translate(-50%,14px);z-index:120;
  background:#111b2e;color:#fff;font-size:13.5px;padding:10px 18px;border-radius:999px;
  opacity:0;pointer-events:none;transition:opacity .2s,transform .2s;box-shadow:0 12px 30px -12px rgba(0,0,0,.6);
  max-width:88vw;text-align:center}
.toast.on{opacity:1;transform:translate(-50%,0)}
#outFormula{word-break:keep-all}
@media (max-width:860px){
  .table-actions{width:100%}
  #table .section-head{flex-wrap:wrap}
}
@media (max-width:720px){
  .eval-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
  .eval-box{padding:14px}
  .eval-val{font-size:13px}
  .seg-btn{padding:9px 8px;font-size:12.5px}
}
@media (prefers-color-scheme:dark){
  .seg-btn:hover{background:#1a2333}
  .preset-note{background:#1a2540;color:#c9dcff}
  .preset-note b{color:#fff}
}
"""


LIMIT_JS = r"""
(function () {
  "use strict";
  var nf = new Intl.NumberFormat("ko-KR");
  function qid(s) { return document.getElementById(s); }
  function parseNum(v) {
    if (v === null || v === undefined) { return NaN; }
    var t = String(v).replace(/,/g, "").replace(/[^0-9.\-]/g, "");
    if (t === "" || t === "-" || t === "." || t === "-.") { return NaN; }
    var n = parseFloat(t);
    return isFinite(n) ? n : NaN;
  }
  function ceilWon(n) { return Math.ceil(n - 1e-6); }
  function won(n) { return nf.format(ceilWon(n)); }
  function money(v) {
    var digits = String(v === null || v === undefined ? "" : v).replace(/[^0-9]/g, "");
    if (digits.length > 15) { digits = digits.slice(0, 15); }
    return digits ? nf.format(parseInt(digits, 10)) : "";
  }
  function setText(id, text) { var el = qid(id); if (el) { el.textContent = text; } }
  function toast(msg) {
    var el = qid("toast");
    if (!el) { return; }
    el.textContent = msg;
    el.classList.add("on");
    clearTimeout(toast._t);
    toast._t = setTimeout(function () { el.classList.remove("on"); }, 2400);
  }

  var baseEl = qid("baseAmount");
  var sajungEl = qid("sajungRate");
  var rangeEl = qid("sajungRange");
  var floorEl = qid("floorRate");
  var useAEl = qid("useA");
  var aValEl = qid("aValue");

  var state = { mode: "sim", spread: 2, base: 0, estimate: 0, sajung: 0, evals: [], picks: [] };
  var biz = "build";
  var standard = "cur";
  var activePreset = document.querySelector('.preset[data-key="build-0"]');

  /* ---------------- 예정가격: 복수예가 추첨 시뮬레이션 ---------------- */
  function randInt(lo, hi) { return lo + Math.floor(Math.random() * (hi - lo + 1)); }

  function generateEvals(base, spread) {
    var out = [], seen = {};
    function add(lo, hi, count) {
      var got = 0, guard = 0;
      while (got < count && guard < 5000) {
        guard++;
        var v = randInt(lo, hi);
        if (seen[v]) { continue; }
        seen[v] = true; out.push(v); got++;
      }
      return got === count;
    }
    var ok;
    if (spread === 3) {
      ok = add(Math.round(base), Math.floor(base * 1.03 + 1e-9), 7) &&
           add(Math.ceil(base * 0.97 - 1e-9), Math.round(base) - 1, 8);
    } else {
      ok = add(Math.ceil(base * (1 - spread / 100) - 1e-9),
               Math.floor(base * (1 + spread / 100) + 1e-9), 15);
    }
    if (!ok || out.length < 15) { return null; }
    for (var i = out.length - 1; i > 0; i--) {
      var j = Math.floor(Math.random() * (i + 1));
      var t = out[i]; out[i] = out[j]; out[j] = t;
    }
    return out;
  }

  function aValue() {
    if (!useAEl.checked) { return 0; }
    var v = parseNum(aValEl.value);
    return (v > 0) ? v : 0;
  }
  function lowerLimit(est, rate, a) {
    if (a > 0) { return ceilWon((est - a) * rate / 100 + a); }
    return ceilWon(est * rate / 100);
  }

  function renderEvals() {
    var grid = qid("evalGrid");
    if (!grid) { return; }
    if (!state.evals.length) {
      grid.innerHTML = "";
      setText("outPicks", "기초금액을 입력하면 예비가격이 생성됩니다.");
      return;
    }
    var counts = {};
    for (var p = 0; p < state.picks.length; p++) {
      var idx = state.picks[p];
      counts[idx] = (counts[idx] || 0) + 1;
    }
    var html = "";
    for (var i = 0; i < state.evals.length; i++) {
      var picked = counts[i] || 0;
      html += '<li class="eval-item' + (picked ? " picked" : "") + '">' +
        '<span class="eval-no">' + (i + 1) + '번 예비가격</span>' +
        '<span class="eval-val">' + nf.format(state.evals[i]) + '</span>' +
        (picked ? '<em class="eval-pick">추첨' + (picked > 1 ? " ×" + picked : "") + '</em>' : "") +
        '</li>';
    }
    grid.innerHTML = html;
    var picksTxt = [];
    for (var k = 0; k < state.picks.length; k++) {
      var pi = state.picks[k];
      picksTxt.push((pi + 1) + "번 " + nf.format(state.evals[pi]) + "원");
    }
    setText("outPicks", picksTxt.join(" · "));
  }

  function renderPrice() {
    if (state.estimate > 0) {
      setText("outEstimate", nf.format(state.estimate) + "원");
      setText("outSajung", "사정률 " + state.sajung.toFixed(3) + "% · 기초금액 " +
        nf.format(state.base) + "원");
    } else {
      setText("outEstimate", "—");
      setText("outSajung", "기초금액을 입력하세요");
    }
  }

  function runSim() {
    var base = parseNum(baseEl.value);
    if (!(base > 0)) {
      state.base = 0; state.estimate = 0; state.sajung = 0;
      state.evals = []; state.picks = [];
      renderEvals(); renderPrice(); renderLimit(); renderTable();
      return;
    }
    var evals = generateEvals(base, state.spread);
    if (!evals) {
      state.base = base; state.estimate = 0; state.sajung = 0;
      state.evals = []; state.picks = [];
      renderEvals();
      setText("outEstimate", "—");
      setText("outSajung", "기초금액이 너무 작아 예비가격 15개를 만들 수 없습니다.");
      renderLimit(); renderTable();
      return;
    }
    var picks = [];
    for (var i = 0; i < 4; i++) { picks.push(Math.floor(Math.random() * 15)); }
    var sum = 0;
    for (var k = 0; k < picks.length; k++) { sum += evals[picks[k]]; }
    state.base = base;
    state.evals = evals;
    state.picks = picks;
    state.estimate = ceilWon(sum / 4);
    state.sajung = state.estimate / base * 100;
    renderEvals(); renderPrice(); renderLimit(); renderTable();
  }

  function updateFromSajung() {
    var base = parseNum(baseEl.value);
    var s = parseNum(sajungEl.value);
    if (!(base > 0) || !isFinite(s) || s <= 0) {
      state.base = base > 0 ? base : 0;
      state.estimate = 0; state.sajung = 0;
    } else {
      state.base = base;
      state.sajung = s;
      state.estimate = ceilWon(base * s / 100);
    }
    renderPrice(); renderLimit(); renderTable();
  }

  /* ---------------- 낙찰하한가 ---------------- */
  function renderLimit() {
    var base = parseNum(baseEl.value);
    var rate = parseNum(floorEl.value);
    var a = aValue();
    var est = state.estimate;
    var out = qid("outLimit");
    if (!(base > 0) || !(rate > 0) || !(est > 0)) {
      out.textContent = "—";
      setText("outLimitSub", "기초금액·낙찰하한율을 입력하세요");
      setText("outEstimate2", "—");
      qid("outFormula").textContent = "예정가격과 낙찰하한율을 입력하면 낙찰하한가가 계산됩니다.";
      return;
    }
    if (useAEl.checked && a >= est) {
      out.textContent = "—";
      setText("outLimitSub", "A값이 예정가격보다 작아야 합니다");
      qid("outFormula").innerHTML = "A값 <b>" + won(a) + "원</b>이 예정가격 <b>" + won(est) +
        "원</b> 이상입니다. A값을 다시 확인하세요.";
      setText("outEstimate2", nf.format(est) + "원 (사정률 " + state.sajung.toFixed(3) + "%)");
      return;
    }
    var lim = lowerLimit(est, rate, a);
    out.textContent = nf.format(lim) + "원";
    setText("outLimitSub", "기초금액 대비 투찰률 " + (lim / base * 100).toFixed(3) +
      "% · 예정가격 대비 " + (lim / est * 100).toFixed(3) + "%");
    setText("outEstimate2", nf.format(est) + "원 (사정률 " + state.sajung.toFixed(3) + "%)");
    var rt = Number(rate).toFixed(3);
    var f = qid("outFormula");
    if (a > 0) {
      f.innerHTML = "(예정가격 <b>" + won(est) + "원</b> − A값 <b>" + won(a) +
        "원</b>) × 낙찰하한율 <b>" + rt + "%</b> + A값 <b>" + won(a) + "원</b> = <b>" +
        won(lim) + "원</b>";
    } else {
      f.innerHTML = "예정가격 <b>" + won(est) + "원</b> × 낙찰하한율 <b>" + rt +
        "%</b> = <b>" + won(lim) + "원</b>";
    }
  }

  /* ---------------- 사정률 구간표 ---------------- */
  function sajungSteps(spread) {
    var step = 0.5, n = Math.round(spread / step), out = [];
    for (var i = -n; i <= n; i++) { out.push((100 + i * step)); }
    return out;
  }

  function tableData() {
    var base = parseNum(baseEl.value);
    var rate = parseNum(floorEl.value);
    var a = aValue();
    if (!(base > 0) || !(rate > 0)) { return null; }
    var steps = sajungSteps(state.spread);
    var rows = [], nearest = -1, best = Infinity;
    for (var i = 0; i < steps.length; i++) {
      var s = steps[i];
      var est = ceilWon(base * s / 100);
      var ok = !(useAEl.checked && a >= est);
      var lim = ok ? lowerLimit(est, rate, a) : NaN;
      rows.push({ sajung: s, estimate: est, limit: lim,
                  ratio: lim / base * 100 });
      if (state.sajung > 0) {
        var d = Math.abs(s - state.sajung);
        if (d < best) { best = d; nearest = i; }
      }
    }
    return { rows: rows, nearest: nearest, base: base, rate: rate,
             a: useAEl.checked ? a : 0 };
  }

  function renderTable() {
    var t = tableData();
    var body = qid("limitTableBody");
    var note = qid("tableNote");
    var sp = state.spread;
    if (!t) {
      body.innerHTML = '<tr><td colspan="4" class="calc-empty">기초금액과 낙찰하한율을 입력하면 사정률 구간별 낙찰하한가가 표시됩니다.</td></tr>';
      return;
    }
    var html = "";
    for (var i = 0; i < t.rows.length; i++) {
      var r = t.rows[i];
      var now = (i === t.nearest);
      html += '<tr' + (now ? ' class="is-now"' : '') + '>' +
        '<td>' + r.sajung.toFixed(1) + '%' + (now ? '<span class="now-tag">현재</span>' : '') + '</td>' +
        '<td class="num">' + nf.format(r.estimate) + '</td>' +
        '<td class="num"><b>' + (isFinite(r.limit) ? nf.format(r.limit) : "—") + '</b></td>' +
        '<td class="num">' + (isFinite(r.limit) ? r.ratio.toFixed(3) + "%" : "—") + '</td></tr>';
    }
    body.innerHTML = html;
    var tail = state.sajung > 0
      ? " 굵은 줄은 현재 예정가격의 사정률(" + state.sajung.toFixed(3) + "%)과 가장 가까운 행입니다."
      : "";
    note.textContent = "사정률 " + (100 - sp).toFixed(1) + "% ~ " + (100 + sp).toFixed(1) +
      "%를 0.5% 간격으로 계산했습니다." + tail + " 원 미만은 절상.";
  }

  function tableText(sep) {
    var t = tableData();
    if (!t) { return ""; }
    var lines = [];
    lines.push(["구분", "값"].join(sep));
    lines.push(["기초금액(원)", t.base].join(sep));
    lines.push(["낙찰하한율(%)", Number(t.rate).toFixed(3)].join(sep));
    lines.push(["A값(원)", t.a].join(sep));
    lines.push("");
    lines.push(["사정률(%)", "예정가격(원)", "낙찰하한가(원)", "기초금액 대비 투찰률(%)"].join(sep));
    for (var i = 0; i < t.rows.length; i++) {
      var r = t.rows[i];
      lines.push([r.sajung.toFixed(1), r.estimate,
        isFinite(r.limit) ? r.limit : "",
        isFinite(r.limit) ? r.ratio.toFixed(3) : ""].join(sep));
    }
    return lines.join("\r\n") + "\r\n";
  }

  function legacyCopy(txt) {
    var ta = document.createElement("textarea");
    ta.value = txt;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    document.body.appendChild(ta);
    ta.select();
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    document.body.removeChild(ta);
    return ok;
  }

  function copyTable() {
    var txt = tableText("\t");
    if (!txt) { toast("먼저 기초금액을 입력하세요."); return; }
    var done = function (ok) {
      toast(ok ? "비교표를 복사했습니다. 스프레드시트에 붙여넣으세요." :
        "복사가 막혀 있습니다. 표를 직접 선택해 복사하세요.");
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(txt).then(function () { done(true); })
        .catch(function () { done(legacyCopy(txt)); });
    } else {
      done(legacyCopy(txt));
    }
  }

  function downloadCsv() {
    var txt = tableText(",");
    if (!txt) { toast("먼저 기초금액을 입력하세요."); return; }
    var d = new Date();
    function p2(n) { return (n < 10 ? "0" : "") + n; }
    var name = "g2bbriefing-낙찰하한가-" + d.getFullYear() + p2(d.getMonth() + 1) + p2(d.getDate()) + ".csv";
    try {
      var blob = new Blob(["\ufeff" + txt], { type: "text/csv;charset=utf-8" });
      var url = URL.createObjectURL(blob);
      var a = document.createElement("a");
      a.href = url;
      a.download = name;
      document.body.appendChild(a);
      a.click();
      setTimeout(function () {
        if (a.parentNode) { a.parentNode.removeChild(a); }
        URL.revokeObjectURL(url);
      }, 600);
      toast("CSV 파일을 내려받았습니다");
    } catch (e) {
      toast("이 브라우저에서는 CSV 내려받기가 막혀 있습니다");
    }
  }

  /* ---------------- 낙찰하한율 프리셋 ---------------- */
  function syncPresets() {
    var panels = document.querySelectorAll("[data-biz-panel]");
    for (var i = 0; i < panels.length; i++) {
      panels[i].hidden = panels[i].getAttribute("data-biz-panel") !== biz;
    }
    var btns = document.querySelectorAll(".preset[data-old]");
    for (var k = 0; k < btns.length; k++) {
      var b = btns[k];
      var ole = parseFloat(b.getAttribute("data-old"));
      var cur = parseFloat(b.getAttribute("data-cur"));
      var v = standard === "cur" ? cur : ole;
      var other = standard === "cur" ? ole : cur;
      b.querySelector(".pv").textContent = v.toFixed(3) + "%";
      b.querySelector(".po").textContent = (standard === "cur" ? "종전 " : "2026 ") + other.toFixed(3);
      var on = (b === activePreset);
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    }
  }

  function setSeg(selector, attr, value) {
    var els = document.querySelectorAll(selector);
    for (var i = 0; i < els.length; i++) {
      var on = els[i].getAttribute(attr) === value;
      els[i].classList.toggle("on", on);
      els[i].setAttribute("aria-pressed", on ? "true" : "false");
    }
  }

  var presetBtns = document.querySelectorAll(".preset[data-old]");
  for (var pi = 0; pi < presetBtns.length; pi++) {
    (function (btn) {
      btn.addEventListener("click", function () {
        activePreset = btn;
        floorEl.value = standard === "cur" ? btn.getAttribute("data-cur") : btn.getAttribute("data-old");
        syncPresets();
        renderLimit();
        renderTable();
      });
    })(presetBtns[pi]);
  }

  var bizBtns = document.querySelectorAll("[data-biztab]");
  for (var bi = 0; bi < bizBtns.length; bi++) {
    (function (btn) {
      btn.addEventListener("click", function () {
        biz = btn.getAttribute("data-biztab");
        setSeg("[data-biztab]", "data-biztab", biz);
        if (activePreset && activePreset.getAttribute("data-key").indexOf(biz + "-") !== 0) {
          activePreset = null;
        }
        syncPresets();
      });
    })(bizBtns[bi]);
  }

  var stdBtns = document.querySelectorAll("[data-std]");
  for (var si = 0; si < stdBtns.length; si++) {
    (function (btn) {
      btn.addEventListener("click", function () {
        standard = btn.getAttribute("data-std");
        setSeg("[data-std]", "data-std", standard);
        if (activePreset) {
          floorEl.value = standard === "cur" ? activePreset.getAttribute("data-cur")
                                             : activePreset.getAttribute("data-old");
        }
        syncPresets();
        renderLimit();
        renderTable();
      });
    })(stdBtns[si]);
  }

  /* ---------------- 입력 이벤트 ---------------- */
  baseEl.addEventListener("input", function () {
    baseEl.value = money(baseEl.value);
    if (state.mode === "sim") { runSim(); } else { updateFromSajung(); }
  });

  var spreadBtns = document.querySelectorAll("[data-spread]");
  for (var spi = 0; spi < spreadBtns.length; spi++) {
    (function (btn) {
      btn.addEventListener("click", function () {
        state.spread = parseInt(btn.getAttribute("data-spread"), 10);
        setSeg("[data-spread]", "data-spread", btn.getAttribute("data-spread"));
        if (state.mode === "sim") { runSim(); } else { renderTable(); }
      });
    })(spreadBtns[spi]);
  }

  var modeBtns = document.querySelectorAll("[data-mode]");
  for (var mi = 0; mi < modeBtns.length; mi++) {
    (function (btn) {
      btn.addEventListener("click", function () {
        state.mode = btn.getAttribute("data-mode");
        setSeg("[data-mode]", "data-mode", state.mode);
        var simP = qid("simPanel"), sajP = qid("sajungPanel"), evalBox = qid("evalBox");
        if (state.mode === "sim") {
          simP.hidden = false; sajP.hidden = true; evalBox.hidden = false;
          runSim();
        } else {
          simP.hidden = true; sajP.hidden = false; evalBox.hidden = true;
          if (state.sajung > 0) {
            var s = Math.min(104, Math.max(96, state.sajung));
            sajungEl.value = state.sajung.toFixed(2);
            rangeEl.value = String(s);
          }
          updateFromSajung();
        }
      });
    })(modeBtns[mi]);
  }

  sajungEl.addEventListener("input", function () {
    var v = parseNum(sajungEl.value);
    if (isFinite(v)) { rangeEl.value = String(Math.min(104, Math.max(96, v))); }
    updateFromSajung();
  });
  rangeEl.addEventListener("input", function () {
    sajungEl.value = Number(rangeEl.value).toFixed(2);
    updateFromSajung();
  });

  var sajungChips = document.querySelectorAll("[data-sajung]");
  for (var sci = 0; sci < sajungChips.length; sci++) {
    (function (btn) {
      btn.addEventListener("click", function () {
        var v = parseFloat(btn.getAttribute("data-sajung"));
        sajungEl.value = v.toFixed(2);
        rangeEl.value = String(Math.min(104, Math.max(96, v)));
        updateFromSajung();
      });
    })(sajungChips[sci]);
  }

  var amountChips = document.querySelectorAll("[data-amount]");
  for (var aci = 0; aci < amountChips.length; aci++) {
    (function (btn) {
      btn.addEventListener("click", function () {
        baseEl.value = money(btn.getAttribute("data-amount"));
        if (state.mode === "sim") { runSim(); } else { updateFromSajung(); }
      });
    })(amountChips[aci]);
  }

  qid("simBtn").addEventListener("click", function () {
    if (state.mode !== "sim") { return; }
    runSim();
    if (typeof window.gtag === "function") {
      window.gtag("event", "lower_limit_sim", { spread: state.spread });
    }
  });

  floorEl.addEventListener("input", function () {
    activePreset = null;
    syncPresets();
    renderLimit();
    renderTable();
  });

  useAEl.addEventListener("change", function () {
    qid("aPanel").hidden = !useAEl.checked;
    renderLimit();
    renderTable();
  });
  aValEl.addEventListener("input", function () {
    aValEl.value = money(aValEl.value);
    renderLimit();
    renderTable();
  });

  qid("up2Btn").addEventListener("click", function () {
    var v = parseNum(floorEl.value);
    if (!isFinite(v)) { floorEl.focus(); return; }
    var nv = Math.min(99.999, Math.round((v + 2) * 1000) / 1000);
    floorEl.value = nv.toFixed(3);
    activePreset = null;
    syncPresets();
    renderLimit();
    renderTable();
    toast("낙찰하한율에 +2%p를 더했습니다 (" + nv.toFixed(3) + "%)");
  });

  qid("copyTable").addEventListener("click", copyTable);
  qid("csvTable").addEventListener("click", downloadCsv);

  /* ---------------- 초기화 ---------------- */
  syncPresets();
  runSim();
})();
"""
