from __future__ import annotations

from migrate_workspace_skill import audit_scan


def test_scan_audit_finds_each_kind_of_call_site() -> None:
    files = {
        "system/apps/dash/runner.py": (
            "import litellm\n"
            "from claude_p import claude_p_task\n"
            "DATA = 'runtime/dash'\n"
        ),
        "system/scripts/fetch.sh": (
            "latchkey curl https://slack.com/api/conversations.list\n"
            "cat /mngr/code/uploads/x\n"
        ),
        ".agents/skills/dash/SKILL.md": "See the build-web-service skill and heal-artifact.\n",
        ".agents/skills/arrange/SKILL.md": "python3 system/scripts/layout.py place self --zone left\n",
    }
    findings = audit_scan.scan_audit(files)
    by_kind: dict[str, set[str]] = {}
    for finding in findings:
        by_kind.setdefault(finding.kind, set()).add(finding.path)
    assert by_kind["ai"] == {"system/apps/dash/runner.py"}
    assert by_kind["latchkey"] == {"system/scripts/fetch.sh"}
    assert by_kind["legacy-path"] == {
        "system/apps/dash/runner.py",
        "system/scripts/fetch.sh",
        ".agents/skills/arrange/SKILL.md",
    }
    assert by_kind["retired-skill"] == {".agents/skills/dash/SKILL.md"}


def test_scan_audit_reports_one_finding_per_kind_per_line() -> None:
    # A line carrying two markers of the same kind is one finding, not two.
    findings = audit_scan.scan_audit(
        {"a.sh": "latchkey curl http://latchkey-self.invalid/permission-requests\n"},
        kinds=["latchkey"],
    )
    assert len(findings) == 1
    assert findings[0].line_number == 1


def test_scan_audit_respects_the_kind_filter() -> None:
    files = {"a.py": "import litellm\nDATA = 'runtime/x'\n"}
    assert {finding.kind for finding in audit_scan.scan_audit(files, kinds=["ai"])} == {
        "ai"
    }


def test_scan_audit_legacy_path_pattern_ignores_current_layout_paths() -> None:
    findings = audit_scan.scan_audit(
        {
            "a.py": "P = 'data/runtime/x'\nQ = 'data/uploads/y'\nR = 'myruntime/z'\n",
            "b.sh": "uv run pytest system/test_supervisord_layout.py\n",
        },
        kinds=["legacy-path"],
    )
    assert findings == []


def test_scan_audit_flags_a_reference_to_the_renamed_latchkey_skill() -> None:
    # The skill is `connect-external-service` now, so a migrated doc naming the old
    # one sends the agent looking for a directory that is gone. A plain CLI call is
    # not a reference to the skill and belongs to the `latchkey` kind alone.
    findings = audit_scan.scan_audit(
        {
            "notes.md": "Follow the `latchkey` skill.\n",
            "SKILL.md": "See .agents/skills/latchkey/SKILL.md for the payload.\n",
            "fetch.sh": "latchkey curl https://slack.com/api/conversations.list\n",
        },
        kinds=["retired-skill"],
    )
    assert {finding.path for finding in findings} == {"notes.md", "SKILL.md"}


def test_scan_audit_flags_an_account_scoped_latchkey_call() -> None:
    findings = audit_scan.scan_audit(
        {
            "a.sh": "latchkey --account alice@example.com curl https://api.github.com/user\n"
        },
        kinds=["latchkey"],
    )
    assert len(findings) == 1
