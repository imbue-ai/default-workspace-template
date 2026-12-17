"""Scratch measurement, not for merge: how often a click in the just-opened checklist is lost."""

import time
from pathlib import Path

import pytest
from playwright.sync_api import Page
from playwright.sync_api import expect

from imbue.chat import test_e2e as e
from imbue.chat.test_e2e import *  # noqa: F403

for _name in [name for name in globals() if name.startswith("test_")]:
    del globals()[_name]

_LOG_EVENTS_JS = """
(() => {
  const at = () => Math.round(performance.timeOrigin + performance.now()) % 1000000;
  const where = window.parent === window ? 'TOP' : 'FRAME ' + location.pathname;
  const top = () => document.querySelector('[data-checklist-item="connect_data"]')?.getBoundingClientRect().top ?? null;
  for (const type of ['pointerdown', 'pointerup', 'click', 'focus', 'resize'])
    window.addEventListener(type, (event) => {
      const item = event.target?.closest?.('[data-checklist-item]')?.dataset.checklistItem;
      console.log('CCP', at(), where, type, 'on=' + (item ?? event.target?.tagName), 'y=' + event.clientY, 'buttonTop=' + top(), 'innerHeight=' + innerHeight, 'ready=' + document.readyState);
    }, true);
  window.addEventListener('message', (event) => {
    const type = event.data?.type;
    if (typeof type === 'string' && type.startsWith('shell:')) console.log('CCP', at(), where, 'message', type);
  }, true);
  if (window.parent !== window) new MutationObserver((records) => console.log('CCP', at(), where, 'mutated', records.length)).observe(document, { childList: true, subtree: true, attributes: true, characterData: true });
})();
"""


@e._needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
@pytest.mark.parametrize("attempt", range(30))
@pytest.mark.parametrize("mode", ["original", "waits"])
def test_scratch_click(tmp_path: Path, page: Page, mode: str, attempt: int) -> None:
    lines: list[str] = []
    page.on("console", lambda message: lines.append(message.text) if "CCP" in message.text else None)
    page.add_init_script(_LOG_EVENTS_JS)
    with e._running_onboarding_workspace(tmp_path) as server:
        messenger = server.chat_state.agent_manager._messenger
        e._land_on_the_desktop(page, server)
        checklist_id = e._open_the_checklist_from_the_launcher(page, server)
        button = e._page_of_window(page, checklist_id).locator('button[data-checklist-item="connect_data"]')
        expect(button).to_have_text(e._CHECKLIST_LABELS[2], timeout=15000)
        e._wait_for_window_in_front(page, checklist_id)
        if mode == "waits":
            e._wait_for_checklist_at_rest(page, checklist_id)
        lines.append("=== clicking")
        button.click()
        lines.append("=== click returned")
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and not messenger.sent:
            page.wait_for_timeout(100)
        is_sent = bool(messenger.sent)
        print("SCRATCH", mode, "SENT" if is_sent else "LOST")
        print("\n".join(lines[-70:]))
        assert is_sent
