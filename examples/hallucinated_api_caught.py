"""필살 데모: 환각 API를 *실행 없이* 잡아낸다 (T3 출처대조).

Claude가 "다 했다"며 존재하지 않는 함수(`math.quick_sqrt`)를 부르는 코드를 냈다고 하자.
보통 루프는 모델의 '완료 선언'을 믿고 종료한다. Polyrus는 종료조건을 뒤집는다 —
검증기 뱅크가 통과 판정할 때만 끝난다. T3 검증기는 코드를 *돌리지 않고* importlib로
심볼 존재를 대조해 환각을 집어낸다.

실행:  python examples/hallucinated_api_caught.py
"""
from __future__ import annotations

from polyrus.types import Claim, DoD
from polyrus.verifiers.code.t3_api_existence import ApiExistenceVerifier

HALLUCINATED = "import math\n\ndef root(x):\n    return math.quick_sqrt(x)  # 존재하지 않는 API\n"
CORRECT = "import math\n\ndef root(x):\n    return math.sqrt(x)\n"


def check(label: str, code: str) -> None:
    verdict = ApiExistenceVerifier().verify(Claim("demo", code, kind="code"), DoD(spec="root(x)", frozen=True))
    icon = {"pass": "✅", "fail": "❌", "inconclusive": "⚠"}[verdict.verdict.value]
    print(f"{icon} {label}: {verdict.verdict.value.upper()} — {verdict.detail}")


def main() -> int:
    print("=== Polyrus T3: 환각 API 검사 (코드 실행 없이 importlib 대조) ===\n")
    check("모델이 낸 '완료' 코드", HALLUCINATED)
    print("   → Stop-hook이라면 여기서 block + '그 API 없다, 계속 고쳐라' 재주입.\n")
    check("수정 후 코드", CORRECT)
    print("   → 검증 통과 → 그제서야 완료 허용.\n")
    print("핵심: '완료'는 모델의 주장이 아니라 검증기의 판정이다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
