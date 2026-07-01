#!/usr/bin/env bash
# Polyrus UserPromptSubmit 훅 — 이해검증(§5.5). 설치된 polyrus-understand-hook로 위임.
# 어떤 경우에도 사용자 세션을 깨지 않는다(fail-open): 미설치/오류면 빈 출력 = 그대로 진행.
# stdin: Claude Code UserPromptSubmit payload(JSON)
# stdout: {"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":"..."}} 또는 {}.
set -uo pipefail

# 1) 콘솔 스크립트가 PATH에 있으면 그대로(pip 설치 표준 경로).
if command -v polyrus-understand-hook >/dev/null 2>&1; then
  exec polyrus-understand-hook
fi

# 2) 패키지만 import 가능하면 모듈 진입점으로.
if python3 -c "import polyrus" >/dev/null 2>&1; then
  exec python3 -c "from polyrus.adapters.claude_code.understand_hook import understand_main; raise SystemExit(understand_main())"
fi

# 3) Polyrus 미설치 → 끼어들지 않음. (설치: pip install polyrus-agent)
echo '{}'
