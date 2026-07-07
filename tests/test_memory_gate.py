"""기억 게이트/린트 테스트 — deny는 글로벌 HOT/USER 예산 하나뿐, 나머지는 비차단 경고.

v2 (2026-07-07): 유저 확정 — 프로젝트 HOT/USER·COLD 무제한. 프로벤넌스·추측·중복은
memory_lint(PostToolUse 경고)로 강등. classify의 '/memory/' 과포섭 버그 수정 검증 포함.
"""
from polyrus.adapters.claude_code.memory_gate import classify, evaluate
from polyrus.adapters.claude_code.memory_lint import has_frontmatter, lint

FM = "---\nname: foo-bar\ndescription: 한 줄\nmetadata:\n  type: reference\n---\n본문.\n"


# ---------- classify: 메모리 스토어 경로만 대상 ----------

def test_classify():
    assert classify("/Users/x/.claude/memory/HOT.md") == "hot"
    assert classify("/Users/x/.claude/memory/USER.md") == "user"
    assert classify("/Users/x/.claude/memory/MEMORY.md") == "index"
    assert classify("/Users/x/.claude/memory/errors/foo.md") == "cold"
    assert classify("/Users/x/.claude/projects/p/memory/bar.md") == "cold"
    assert classify("/Users/x/proj/.claude/memory/HOT.md") == "hot"
    assert classify("/Users/x/project/src/main.py") == "none"
    assert classify("/Users/x/project/README.md") == "none"


def test_classify_incidental_memory_dir_is_none():
    """v1 과포섭 버그: 프로젝트 소스의 memory/ 폴더는 대상이 아니다."""
    assert classify("/Users/x/project/src/memory/README.md") == "none"
    assert classify("/Users/x/project/docs/memory/notes.md") == "none"


# ---------- gate: 유일한 deny = 글로벌 HOT/USER 예산 ----------

def test_budget_global_hot_overflow_denied(monkeypatch):
    monkeypatch.setenv("HOME", "/Users/x")
    d = evaluate("Write", "/Users/x/.claude/memory/HOT.md", "x" * 3001, projected_size=3001)
    assert not d.allow and "한도 초과" in d.reason


def test_budget_global_user_overflow_denied(monkeypatch):
    monkeypatch.setenv("HOME", "/Users/x")
    d = evaluate("Write", "/Users/x/.claude/memory/USER.md", "x" * 1501, projected_size=1501)
    assert not d.allow


def test_budget_global_hot_ok(monkeypatch):
    monkeypatch.setenv("HOME", "/Users/x")
    d = evaluate("Write", "/Users/x/.claude/memory/HOT.md", "x" * 100, projected_size=100)
    assert d.allow


def test_project_hot_unlimited(monkeypatch):
    """프로젝트 HOT/USER는 무제한 (유저 확정 2026-07-07)."""
    monkeypatch.setenv("HOME", "/Users/x")
    d = evaluate("Write", "/Users/x/proj/.claude/memory/HOT.md", "x" * 99999, projected_size=99999)
    assert d.allow
    d = evaluate("Write", "/Users/x/.claude/projects/p/memory/USER.md", "x" * 99999, projected_size=99999)
    assert d.allow


def test_cold_never_denied():
    """COLD는 크기·내용 불문 게이트 통과 (규율은 lint 경고 몫)."""
    assert evaluate("Write", "/Users/x/.claude/memory/errors/foo.md", "통째 덤프 " * 5000).allow
    assert evaluate("Write", "/Users/x/.claude/memory/patterns/p.md", "아마 이런 것 같다").allow


def test_non_memory_write_untouched():
    assert evaluate("Write", "/Users/x/project/src/app.py", "print('아마')").allow
    assert evaluate("Write", "/Users/x/project/src/memory/README.md", "# 캐시 레이어").allow


# ---------- lint: 비차단 경고 (cold만) ----------

def test_lint_clean():
    assert lint("/Users/x/.claude/memory/patterns/foo.md", FM, slugs={"other"}) == []


def test_lint_missing_structure_warns():
    warns = lint("/Users/x/.claude/memory/patterns/foo.md", "그냥 통째 덤프", slugs=set())
    assert any("구조 헤더" in w for w in warns)


def test_lint_tags_line_counts_as_structure():
    """글로벌 CLAUDE.md COLD 규격(첫 줄 tags:)도 구조로 인정 — 경고 노이즈 방지."""
    assert lint("/Users/x/.claude/memory/errors/foo.md", "tags: ffmpeg, render\n증상/원인/해결.", slugs=set()) == []


def test_lint_hedge_warns():
    body = FM.replace("본문.", "아마 이게 원인인 것 같다.")
    warns = lint("/Users/x/.claude/memory/patterns/foo.md", body, slugs=set())
    assert any("추측" in w for w in warns)


def test_lint_hedge_exempt_in_errors():
    """errors/ 는 hedge 면제 — 에러 포스트모템은 '원인 추정'이 정직한 상태."""
    body = FM.replace("본문.", "원인 추정: ffmpeg 버전 문제로 보임.")
    assert lint("/Users/x/.claude/memory/errors/foo.md", body, slugs=set()) == []


def test_lint_hedge_negation_not_matched():
    """v1 오탐: '확인 안 된 부분 없이' 같은 부정문은 더 이상 안 걸린다."""
    body = FM.replace("본문.", "확인 안 된 부분 없이 전부 재현 검증 완료.")
    assert lint("/Users/x/.claude/memory/patterns/foo.md", body, slugs=set()) == []


def test_lint_hedge_allowed_with_provenance():
    body = "---\nname: foo\ndescription: d\nmetadata:\n  type: project\n  provenance: assumed\n---\n아마 이럴 것 같다.\n"
    assert lint("/Users/x/.claude/memory/patterns/foo.md", body, slugs=set()) == []


def test_lint_duplicate_slug_warns():
    warns = lint("/Users/x/.claude/memory/patterns/new.md", FM, slugs={"foo-bar"})
    assert any("이미 존재" in w for w in warns)


def test_lint_non_cold_silent():
    assert lint("/Users/x/.claude/memory/HOT.md", "아마 추측") == []
    assert lint("/Users/x/project/src/memory/README.md", "덤프") == []


def test_has_frontmatter():
    assert has_frontmatter(FM)
    assert not has_frontmatter("no frontmatter here")
