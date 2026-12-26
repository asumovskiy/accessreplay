import os
import socket
import threading

import pytest
import uvicorn

from accessreplay.api import create_app, project
from accessreplay.auth import Authentication
from accessreplay.demo import seed

CHANNEL = os.getenv("ACCESSREPLAY_BROWSER")
pytestmark = pytest.mark.skipif(not CHANNEL, reason="Set ACCESSREPLAY_BROWSER to run Chrome")


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw, pw.chromium.launch(channel=CHANNEL) as instance:
        yield instance


@pytest.fixture
def page(dsn, store, browser):
    with store.connect() as db:
        seed(db)
    while project(store):
        pass
    started = threading.Event()
    errors = []
    app = create_app(dsn, Authentication(None, "", "", demo=True))

    class Server(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            started.set()

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = Server(uvicorn.Config(app, log_level="error", ws="none", proxy_headers=False))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        tab = browser.new_page(locale="ru-RU")
        tab.set_default_timeout(6000)
        tab.on("pageerror", lambda err: errors.append(str(err)))
        tab.on(
            "request",
            lambda r: errors.append(r.url) if not r.url.startswith(origin + "/") else None,
        )
        try:
            assert started.wait(10)
            tab.goto(origin)
            tab.locator(".metric").first.wait_for()
            yield tab
            assert not errors
        finally:
            tab.close()
            server.should_exit = True
            worker.join(8)
            assert not worker.is_alive()


def choose(page, name):
    page.locator("#person").click()
    page.locator(".choice").filter(has_text=name).click()
    page.locator("#person").filter(has_text=name).wait_for()
    page.locator("#view:not([aria-busy])").wait_for()


def navigate(page, route):
    page.locator(f'nav a[href="#{route}"]').click()
    page.locator(f'nav a[aria-current][href="#{route}"]').wait_for()
    page.locator("#view:not([aria-busy])").wait_for()


def confirm(page, button):
    page.locator("dialog textarea").fill("Окно работ проверено")
    page.get_by_role("button", name=button, exact=True).click()
    page.locator("dialog").wait_for(state="hidden")
    page.locator("#view:not([aria-busy])").wait_for()


def test_review_grant_and_revoke_then_audit(page):
    choose(page, "Мира Белова")
    navigate(page, "requests")
    ticket = page.locator("tbody tr").filter(has_text="Нина Ларина").first
    ticket.click()
    confirm(page, "Подтвердить")
    ticket.locator(".status.active").wait_for()
    navigate(page, "replay")
    page.get_by_label("Сотрудник", exact=True).select_option("nina")
    page.get_by_role("button", name="Записать в журнал").click()
    page.locator(".decision .allow").wait_for()
    navigate(page, "requests")
    ticket.click()
    confirm(page, "Отозвать доступ")
    ticket.locator(".status.revoked").wait_for()
    navigate(page, "events")
    page.get_by_role("button", name="Проверить целостность").click()
    page.get_by_text("Журнал проверен", exact=True).wait_for()
    page.keyboard.press("Escape")
    page.get_by_role("button", name="Загрузить ещё").click()
    page.locator("tbody tr").nth(59).wait_for()


def test_policy_compare_replay_and_independent_publish(page):
    navigate(page, "policies")
    page.get_by_role("button", name="Пример ограничения").click()
    page.get_by_role("button", name="Сравнить права").click()
    page.get_by_text("120", exact=True).wait_for()
    page.get_by_role("button", name="Повторить журнал").click()
    page.get_by_text("183", exact=True).wait_for()
    page.get_by_role("button", name="Предложить").click()
    confirm(page, "На согласование")
    page.locator("tbody tr").last.click()
    assert not page.get_by_role("button", name="Опубликовать").count()
    page.keyboard.press("Escape")
    choose(page, "Мира Белова")
    page.locator("tbody tr").last.click()
    confirm(page, "Опубликовать")
    page.locator("tbody .published").wait_for()
    navigate(page, "requests")
    assert page.locator("tbody .superseded").count() == 4


def test_request_as_regular_user_on_mobile(page):
    page.set_viewport_size({"width": 375, "height": 810})
    choose(page, "Максим Лин")
    page.locator("#new").click()
    page.get_by_label("Ресурс", exact=True).select_option("orders")
    page.get_by_label("Действие", exact=True).select_option("export")
    confirm(page, "Отправить заявку")
    page.locator("tbody .pending").wait_for()
    assert page.locator("tbody tr").count() == 2
    choose(page, "Нина Ларина")
    for name in ("requests", "policies", "people", "replay", "events", "overview"):
        navigate(page, name)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not page.locator("#problem").is_visible()
