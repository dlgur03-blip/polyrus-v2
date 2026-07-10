"""polyrus CLI — Claude Code 훅 등록/해제/상태.

`polyrus connect`      : Claude Code에 두 훅(Stop=완료검증 + UserPromptSubmit=이해검증)을 한 번에 등록.
`polyrus wrap claude`  : settings.json에 Stop 훅을 1줄로 등록(멱등).
`polyrus unwrap claude`: Polyrus 훅 제거.
`polyrus status`       : 등록 여부 + 텔레그램 env 상태.

설계: Polyrus는 *별도 에이전트가 아니라* Claude Code를 감싼다(wrap-first). 이 명령은
모델이 "끝" 선언 시 `polyrus-stop-hook`이 완료를 검증하고, 사용자가 요청을 낼 때
`polyrus-understand-hook`이 '올바른 질문인가'를 점검하도록 호스트 설정에 연결할 뿐이다.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import shutil
from pathlib import Path

HOOK_COMMAND = "polyrus-stop-hook"
AUTO_HOOK_COMMAND = "polyrus-auto-hook"
UNDERSTAND_HOOK_COMMAND = "polyrus-understand-hook"
_STOP_HOOK_COMMANDS = (HOOK_COMMAND, AUTO_HOOK_COMMAND)
_HOOK_COMMANDS = (HOOK_COMMAND, AUTO_HOOK_COMMAND, UNDERSTAND_HOOK_COMMAND)


def _default_model() -> object:
    """LLM 합성용 모델 팩토리(테스트에서 monkeypatch 가능)."""
    from polyrus.models import AnthropicModel

    return AnthropicModel()


# ── 훅 등록 헬퍼 ─────────────────────────────────────────────────────────────
def settings_path(args: argparse.Namespace) -> Path:
    if getattr(args, "settings", None):
        return Path(args.settings)
    if getattr(args, "project", False):
        return Path(".claude") / "settings.json"
    return Path.home() / ".claude" / "settings.json"


def _load(path: Path) -> dict:
    if path.exists():
        text = path.read_text(encoding="utf-8").strip()
        return json.loads(text) if text else {}
    return {}


def _write(path: Path, settings: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _has_command(settings: dict, event: str, commands: tuple[str, ...]) -> bool:
    for group in settings.get("hooks", {}).get(event, []):
        for h in group.get("hooks", []):
            if any(c in str(h.get("command", "")) for c in commands):
                return True
    return False


def has_hook(settings: dict) -> bool:
    """Stop 훅(완료검증)이 등록돼 있나 — 하위호환 이름."""
    return _has_command(settings, "Stop", _STOP_HOOK_COMMANDS)


def has_understand_hook(settings: dict) -> bool:
    return _has_command(settings, "UserPromptSubmit", (UNDERSTAND_HOOK_COMMAND,))


def _append_hook(settings: dict, event: str, command: str) -> None:
    settings.setdefault("hooks", {}).setdefault(event, []).append(
        {"hooks": [{"type": "command", "command": command}]}
    )


def _register_claude_hook(args: argparse.Namespace, *, auto: bool) -> tuple[Path, bool, bool]:
    """Claude Code 훅 등록(멱등). 반환: (settings 경로, Stop 새로 등록했나, UserPromptSubmit 새로 등록했나).

    두 훅을 함께 건다:
      • Stop            → 완료검증(모델의 '끝' 선언을 검증기로 판정)
      • UserPromptSubmit → 이해검증('맞는 질문에 답하나' — 모호하면 가정 표면화)
    """
    path = settings_path(args)
    settings = _load(path)
    stop_command = AUTO_HOOK_COMMAND if auto else HOOK_COMMAND

    fresh_stop = not has_hook(settings)
    if fresh_stop:
        _append_hook(settings, "Stop", stop_command)

    fresh_understand = not getattr(args, "no_understand", False) and not has_understand_hook(settings)
    if fresh_understand:
        _append_hook(settings, "UserPromptSubmit", UNDERSTAND_HOOK_COMMAND)

    if getattr(args, "dry_run", False):
        print(json.dumps(settings, ensure_ascii=False, indent=2))
        return path, fresh_stop, fresh_understand
    _write(path, settings)
    return path, fresh_stop, fresh_understand


# ── 권장 허용 권한(permissions.allow) ────────────────────────────────────────
# 초보 수강생이 권한 프롬프트 폭탄을 안 맞도록 — 읽기·클론·설치·빌드·테스트의 안전 셋만.
# 파괴적 명령(rm, 시스템 설정, 강제 push)은 절대 포함하지 않는다.
RECOMMENDED_PERMISSIONS = [
    "Read(**)",
    "Bash(ls:*)",
    "Bash(cat:*)",
    "Bash(git clone:*)",
    "Bash(git status)",
    "Bash(git diff:*)",
    "Bash(git log:*)",
    "Bash(git add:*)",
    "Bash(git commit:*)",
    "Bash(mkdir:*)",
    "Bash(python3:*)",
    "Bash(pip install:*)",
    "Bash(pip3 install:*)",
    "Bash(npm install:*)",
    "Bash(npm run:*)",
    "Bash(npm test:*)",
    "Bash(npx:*)",
    "Bash(node:*)",
    "Bash(polyrus:*)",
]


def _merge_permissions(settings: dict) -> int:
    """권장 allowlist를 settings.permissions.allow에 병합(멱등). 추가된 개수 반환."""
    perms = settings.setdefault("permissions", {})
    allow = perms.setdefault("allow", [])
    added = 0
    for rule in RECOMMENDED_PERMISSIONS:
        if rule not in allow:
            allow.append(rule)
            added += 1
    return added


# ── Codex CLI 지원 (규약 주입 — Codex엔 Stop 훅이 없어 AGENTS.md 규약으로) ─────
CODEX_BLOCK_BEGIN = "<!-- POLYRUS:BEGIN -->"
CODEX_BLOCK_END = "<!-- POLYRUS:END -->"
CODEX_RULES = f"""{CODEX_BLOCK_BEGIN}
## Polyrus 규약 — 검증 없이는 '끝'이 없다

1. **완료 선언 금지 조건**: 코드를 작성/수정했다면, 완료라고 말하기 전에 반드시 실제로
   실행(테스트·빌드·임포트 확인)하고 그 **출력을 답변에 그대로 첨부**한다.
   실행하지 않았거나 실패했다면 "완료"라는 단어를 쓰지 않는다 — 대신 실패 내용과 다음 시도를 말한다.
2. **이해 검증**: 요청이 모호하면 작업 전에 "이렇게 해석했다 — 아니면 고쳐달라" 한 줄을 먼저 낸다.
   틀린 질문에 자신 있게 답하는 것이 최악의 실패다.
3. **아부 금지**: 사용자의 확신에 맞춰 결론을 바꾸지 않는다. 근거가 있으면 반대하라.
{CODEX_BLOCK_END}"""


def codex_agents_path(args: argparse.Namespace) -> Path:
    if getattr(args, "project", False):
        return Path("AGENTS.md")
    return Path.home() / ".codex" / "AGENTS.md"


def _wrap_codex(args: argparse.Namespace) -> int:
    path = codex_agents_path(args)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if CODEX_BLOCK_BEGIN in text:
        print(f"이미 등록됨 → {path}")
        return 0
    new = (text.rstrip() + "\n\n" if text.strip() else "") + CODEX_RULES + "\n"
    if getattr(args, "dry_run", False):
        print(f"# (dry-run) {path} 에 추가될 블록:\n{CODEX_RULES}")
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new, encoding="utf-8")
    print(f"✅ Polyrus 규약 등록 → {path}")
    print("   Codex는 Stop 훅이 없어 규약(AGENTS.md) 방식으로 겁니다 —")
    print("   완료 선언 전 실행 증거 첨부·이해 표면화·아부 금지.")
    print("   (강제 집행이 필요하면 Claude Code + polyrus connect 조합을 쓰세요.)")
    return 0


def _unwrap_codex(args: argparse.Namespace) -> int:
    path = codex_agents_path(args)
    if not path.exists():
        print(f"파일 없음 → {path}")
        return 0
    text = path.read_text(encoding="utf-8")
    if CODEX_BLOCK_BEGIN not in text:
        print(f"등록 안 됨 → {path}")
        return 0
    import re as _re

    cleaned = _re.sub(
        _re.escape(CODEX_BLOCK_BEGIN) + r"[\s\S]*?" + _re.escape(CODEX_BLOCK_END) + r"\n?",
        "",
        text,
    ).rstrip() + "\n"
    path.write_text(cleaned, encoding="utf-8")
    print(f"🗑  Polyrus 규약 제거 → {path}")
    return 0


# ── 명령: connect / setup ────────────────────────────────────────────────────
def cmd_connect(args: argparse.Namespace) -> int:
    """Polyrus를 Claude Code에 연결 — 한 명령. 두 훅(완료검증 + 이해검증)을 건다.

    메커니즘(정직):
      • Stop-hook            → 모델이 '끝' 선언 시 검증기 뱅크로 판정, 미통과면 이어가게.
      • UserPromptSubmit-hook → 요청이 모호하면 '이렇게 읽고 진행 — 아니면 고쳐줘'로 표면화.
    """
    if not shutil.which("claude"):
        print("⚠ claude CLI를 못 찾음 — Claude Code 설치·로그인 후 다시 실행하세요.")
        return 1

    auto = not getattr(args, "classic", False)
    path, fresh_stop, fresh_understand = _register_claude_hook(args, auto=auto)
    mode = "무설정 자동검증" if auto else "task.json 검증"
    print(f"✅ Stop 훅({mode}) {'등록' if fresh_stop else '이미 등록됨'} → {path}")
    if not getattr(args, "no_understand", False):
        print(f"✅ 이해검증 훅(UserPromptSubmit) {'등록' if fresh_understand else '이미 등록됨'}")

    # 권장 허용 권한 병합 (초보 마찰 제거 — 안전 셋만, --no-permissions로 제외 가능)
    if not getattr(args, "no_permissions", False):
        settings = _load(path)
        added = _merge_permissions(settings)
        if added:
            _write(path, settings)
        print(f"✅ 허용 권한 {added}개 {'추가' if added else '— 이미 전부 등록됨'} (읽기·클론·설치·테스트 안전 셋)")

    # Codex CLI가 있으면 규약도 함께
    if shutil.which("codex") and not getattr(args, "no_codex", False):
        _wrap_codex(args)
    print("\n🔗 연결됨. 이제 Claude Code로 작업하면 Polyrus가 '끝' 선언을 검증하고,")
    print("   모호한 요청은 진행 전 가정을 표면화합니다.")
    return 0


def cmd_setup(args: argparse.Namespace) -> int:
    """한 방 설정 — 환경 점검 + Claude Code 훅 등록 + 다음 단계 안내.

    에이전트가 'GitHub 주소 받아 설치·설정'할 때 실행하는 단일 명령.
    """
    print("🧭 Polyrus 설정 — 질문은 우리가, 당신은 대답만\n")

    # 1) 환경 점검(비차단) — 핵심 기능엔 Python만 있으면 됨(이미 충족).
    from polyrus.preflight import preflight_check

    rep = preflight_check(["python3"])
    print("1) 환경:", "✅ 준비됨" if rep.ok else "⚠ " + rep.popup)

    # 2) Claude Code 훅 등록(무설정 auto 기본 — task.json 불요).
    if not getattr(args, "no_hook", False):
        print("2) Claude Code 훅 등록…")
        args.target = "claude"
        cmd_connect(args)
    else:
        print("2) 훅 등록 건너뜀(--no-hook)")

    print("\n✅ 설정 완료. 이제 Claude Code에서 코드 작업을 하면:")
    print("   • '끝' 선언을 Polyrus가 자동 검증(실행·API 존재) — 미통과면 이어서 고침")
    print("   • 모호한 요청은 진행 전 '이렇게 해석했다' 가정을 표면화")
    print("   • (선택) export POLYRUS_TELEGRAM_TOKEN / POLYRUS_TELEGRAM_CHAT_ID → 막히면 폰 알림")
    return 0


# ── 명령: wrap / unwrap / status ─────────────────────────────────────────────
def cmd_wrap(args: argparse.Namespace) -> int:
    if getattr(args, "target", "claude") == "codex":
        return _wrap_codex(args)
    path = settings_path(args)
    settings = _load(path)
    command = AUTO_HOOK_COMMAND if getattr(args, "auto", False) else HOOK_COMMAND
    if has_hook(settings):
        print(f"이미 등록됨 → {path}")
        return 0
    _append_hook(settings, "Stop", command)
    if getattr(args, "dry_run", False):
        print(f"# (dry-run) 아래를 {path} 에 쓸 예정:")
        print(json.dumps(settings, ensure_ascii=False, indent=2))
        return 0
    _write(path, settings)
    print(f"✅ Stop 훅 등록 → {path}")
    print("다음 단계:")
    print("  1) 프로젝트에 .polyrus/task.json (완료 원장: 목표 + 동결 수용 테스트) 작성")
    print("  2) (선택) export POLYRUS_TELEGRAM_TOKEN / POLYRUS_TELEGRAM_CHAT_ID")
    print("  → 이제 Claude가 '끝' 선언 시 Polyrus가 검증, 미통과면 이어서 고친다.")
    return 0


def cmd_unwrap(args: argparse.Namespace) -> int:
    if getattr(args, "target", "claude") == "codex":
        return _unwrap_codex(args)
    path = settings_path(args)
    settings = _load(path)
    hooks = settings.get("hooks", {})
    for event in ("Stop", "UserPromptSubmit"):
        kept = []
        for group in hooks.get(event, []):
            group = dict(group)
            group["hooks"] = [
                h for h in group.get("hooks", [])
                if not any(c in str(h.get("command", "")) for c in _HOOK_COMMANDS)
            ]
            if group["hooks"]:
                kept.append(group)
        if event in hooks:
            hooks[event] = kept
    _write(path, settings)
    print(f"🗑  Polyrus 훅 제거(Stop + UserPromptSubmit) → {path}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    path = settings_path(args)
    settings = _load(path) if path.exists() else {}
    tg = bool(os.environ.get("POLYRUS_TELEGRAM_TOKEN") and os.environ.get("POLYRUS_TELEGRAM_CHAT_ID"))
    print(f"settings      : {path} ({'존재' if path.exists() else '없음'})")
    print(f"Stop 훅       : {'등록됨 ✅' if has_hook(settings) else '미등록'}")
    print(f"이해검증 훅   : {'등록됨 ✅' if has_understand_hook(settings) else '미등록'}")
    print(f"텔레그램      : {'env 설정됨 ✅' if tg else 'env 미설정'}")
    return 0


def cmd_shadow(args: argparse.Namespace) -> int:
    """게이트 효과·과발화 측정 집계. POLYRUS_SHADOW=1(또는 POLYRUS_HOLDOUT=1)로 켜고 모은 로그."""
    from polyrus import shadow

    events = shadow.read_events()
    if not events:
        print("shadow 이벤트가 없습니다.")
        print("측정하려면 훅을 POLYRUS_SHADOW=1 로 돌리세요 (holdout 비교는 POLYRUS_HOLDOUT=1).")
        print(f"로그 경로: {shadow.events_path()}")
        return 0
    s = shadow.summarize(events)
    print(f"총 이벤트 {s['total']} / 세션 {s['sessions']}")
    print("종류별 :", ", ".join(f"{k}={v}" for k, v in s["by_kind"].items()) or "-")
    if s["would_block_by_gate"]:
        print("차단결정(게이트별):", ", ".join(f"{k}={v}" for k, v in s["would_block_by_gate"].items()))
    print(f"holdout 미적용(off-arm suppress): {s['holdout_suppress']}")
    if s["by_arm"]:
        print(f"차단결정 arm별: on={s['by_arm']['on']} off={s['by_arm']['off']}")
        print("  → on(차단 적용) vs off(베이스라인) 다운스트림 결과를 비교해 과발화·효과를 판단하세요.")
    return 0


# ── 명령: init (완료 원장 골격) ──────────────────────────────────────────────
_TASK_SKELETON = {
    "_help": (
        "Polyrus 완료 원장(모델 밖). items의 각 항목 = goal + 동결 수용테스트(acceptance_tests) "
        "+ 현재 산출물 경로(artifact). acceptance_tests는 인라인 pytest 소스 또는 .py 경로. "
        "Claude가 '끝' 선언 시 Polyrus가 이 기준으로 검증하고, 미통과면 이어서 고치게 한다."
    ),
    "task": {
        "id": "my-task",
        "request": "<무엇을 만들지 한 줄로>",
        "items": [
            {
                "id": "i1",
                "goal": "<하위 목표 — 예: sum_even_squares 구현>",
                "module": "solution.py",
                "artifact": "solution.py",
                "acceptance_tests": [
                    "from solution import sum_even_squares\n"
                    "def test_example():\n"
                    "    assert sum_even_squares([1, 2, 3, 4]) == 20\n"
                ],
                "risk": "medium",
            }
        ],
    },
}


def cmd_init(args: argparse.Namespace) -> int:
    base = Path(getattr(args, "dir", None) or ".")
    pdir = base / ".polyrus"
    task_file = pdir / "task.json"
    goal = getattr(args, "goal", None)
    if task_file.exists() and not getattr(args, "force", False):
        print(f"이미 있음 → {task_file} (덮어쓰려면 --force)")
    else:
        skeleton = copy.deepcopy(_TASK_SKELETON)
        if goal:
            skeleton["task"]["request"] = goal
            skeleton["task"]["items"][0]["goal"] = goal
            if getattr(args, "llm", False):
                _synthesize_into(skeleton, goal)
        pdir.mkdir(parents=True, exist_ok=True)
        task_file.write_text(
            json.dumps(skeleton, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        # 세션 카운터(*.count)·코퍼스 DB(*.db)는 커밋 대상 아님.
        (pdir / ".gitignore").write_text("*.count\n*.db\n", encoding="utf-8")
        print(f"✅ 완료 원장 골격 생성 → {task_file}")

    if getattr(args, "wrap", False):
        cmd_wrap(args)
    else:
        print("  훅 등록: polyrus connect  (또는 polyrus wrap claude)")
    if not (goal and getattr(args, "llm", False)):
        print(f"  편집: {task_file} (goal·acceptance_tests·artifact 채우기) → Claude Code에서 작업")
    return 0


def _synthesize_into(skeleton: dict, goal: str) -> None:
    """LLM으로 goal → 수용 테스트 합성, skeleton 첫 항목에 채운다. 실패해도 골격은 남는다."""
    from polyrus.dod import DoDGenerator

    try:
        tests = DoDGenerator(model=_default_model()).synthesize_acceptance_tests(goal)
        if tests:
            skeleton["task"]["items"][0]["acceptance_tests"] = tests
            print(f"  🤖 LLM이 수용 테스트 {len(tests)}개 합성 → 이제 검증 기준이 잡혔다")
        else:
            print("  ⚠ LLM이 빈 테스트 반환; 골격 유지")
    except Exception as e:  # noqa: BLE001 - 키 없음/네트워크 실패 시 골격으로 폴백
        print(f"  ⚠ LLM 합성 실패({type(e).__name__}); 골격 유지 — 수동 편집하거나 ANTHROPIC_API_KEY 설정")


# ── 파서 ─────────────────────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="polyrus", description="검증된 No-Pass 하니스 — Claude Code 래퍼")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_scope(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--project", action="store_true", help="~/.claude 대신 ./.claude/settings.json")
        sp.add_argument("--settings", help="명시적 settings.json 경로")

    cn = sub.add_parser("connect", help="Claude Code에 연결 — 완료검증 + 이해검증 훅을 한 번에")
    add_scope(cn)
    cn.add_argument("--classic", action="store_true", help="task.json 기반 stop-hook(기본은 무설정 auto)")
    cn.add_argument("--no-understand", action="store_true", help="이해검증(UserPromptSubmit) 훅은 빼고 Stop만")
    cn.add_argument("--dry-run", action="store_true", help="쓰지 않고 미리보기")
    cn.add_argument("--no-permissions", action="store_true", help="권장 허용권한(allowlist) 병합 제외")
    cn.add_argument("--no-codex", action="store_true", help="Codex 규약 등록 제외")
    cn.set_defaults(fn=cmd_connect)

    st = sub.add_parser("setup", help="한 방 설정 — 환경 점검 + Claude Code 훅 + 안내")
    add_scope(st)
    st.add_argument("--classic", action="store_true", help="task.json 기반 stop-hook(기본은 무설정 auto)")
    st.add_argument("--no-understand", action="store_true", help="이해검증 훅 빼기")
    st.add_argument("--no-hook", action="store_true", help="훅 등록 건너뛰기")
    st.add_argument("--dry-run", action="store_true", help="훅을 쓰지 않고 미리보기")
    st.set_defaults(fn=cmd_setup)

    i = sub.add_parser("init", help=".polyrus/task.json 골격 생성(+선택 LLM 합성·훅 등록)")
    i.add_argument("goal", nargs="?", help="목표 한 줄(예: \"sum_even_squares 구현\")")
    i.add_argument("--llm", action="store_true", help="goal에서 수용 테스트를 LLM으로 자동 합성(ANTHROPIC_API_KEY)")
    i.add_argument("--dir", help="프로젝트 디렉토리(기본 현재)")
    i.add_argument("--wrap", action="store_true", help="생성과 함께 Stop 훅도 등록")
    i.add_argument("--force", action="store_true", help="기존 task.json 덮어쓰기")
    add_scope(i)
    i.add_argument("--dry-run", action="store_true", help="(--wrap 시) 훅 미리보기")
    i.set_defaults(fn=cmd_init)

    w = sub.add_parser("wrap", help="훅/규약 등록 — claude: Stop 훅, codex: AGENTS.md 규약")
    w.add_argument("target", choices=["claude", "codex"])
    add_scope(w)
    w.add_argument("--auto", action="store_true", help="무설정 자동 검증 훅(task.json 불요, 대화에서 자동)")
    w.add_argument("--dry-run", action="store_true", help="쓰지 않고 미리보기")
    w.set_defaults(fn=cmd_wrap)

    u = sub.add_parser("unwrap", help="Polyrus 훅/규약 제거")
    u.add_argument("target", choices=["claude", "codex"])
    add_scope(u)
    u.set_defaults(fn=cmd_unwrap)

    s = sub.add_parser("status", help="등록/텔레그램 상태")
    add_scope(s)
    s.set_defaults(fn=cmd_status)

    sh = sub.add_parser("shadow", help="게이트 효과·과발화 측정(shadow/holdout 로그 집계)")
    sh.add_argument("action", nargs="?", choices=["stats"], default="stats", help="stats: 집계 출력")
    sh.set_defaults(fn=cmd_shadow)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.fn(args))
