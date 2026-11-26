"""Capture an actual dashboard refusal using a local headless Chrome session."""

import json
from urllib.parse import urlparse

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from bootstrap import read_env, write_env
from run_s2 import ADMIN_EMAIL, OUTPUT, compose, in_container, port, read_fixture, write_json


def configure_dashboard(origin):
    values = read_env()
    if values.get("S2_DASHBOARD_CLIENT_KEY"):
        return
    # The upstream frontend loads its own flags before sign-in. Give it an
    # empty local environment so the browser can stay confined to this project.
    values["S2_DASHBOARD_CLIENT_KEY"] = in_container("""
import django
django.setup()
import json
from environments.models import Environment
from organisations.models import Organisation
from projects.models import Project
organisation, _ = Organisation.objects.get_or_create(name="S2 dashboard controls")
project, _ = Project.objects.get_or_create(organisation=organisation, name="Dashboard controls")
environment, _ = Environment.objects.get_or_create(project=project, name="Dashboard")
print(json.dumps(environment.api_key))
""")
    values["S2_DASHBOARD_SDK_URL"] = f"{origin}/api/v1/"
    write_env(values)
    compose("up", "-d", "--no-deps", "--force-recreate", "--wait", "--wait-timeout", "60", "flagsmith", timeout=90)


def capture():
    fixture = read_fixture()
    origin = f"http://127.0.0.1:{port()}"
    configure_dashboard(origin)
    route = f"/project/{fixture['project_id']}/segments/{fixture['segment_id']}"
    api_path = fixture["cases"][0]["path"]
    result = {"dashboard_path": route, "method": "PUT", "response_path": api_path, "result": "FAIL"}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        try:
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            context.route("**/*", lambda request: request.continue_() if request.request.url.startswith(origin + "/")
                          else request.abort())
            page = context.new_page()
            page.goto(f"{origin}/login", wait_until="domcontentloaded")
            page.locator("input#email").fill(ADMIN_EMAIL)
            page.locator("input#password").fill(read_env()["S2_ADMIN_PASSWORD"])
            with page.expect_response(lambda response: urlparse(response.url).path == "/api/v1/auth/login/"
                                      and response.request.method == "POST") as login:
                page.locator("#login-btn").click()
            result["login_status"] = login.value.status
            if login.value.status not in (200, 204):
                write_json(OUTPUT / "dashboard.json", result)
                raise SystemExit("Dashboard sign-in failed before the mutation")
            page.wait_for_url(lambda url: urlparse(url).path != "/login", timeout=20000)
            page.goto(f"{origin}{route}", wait_until="domcontentloaded")
            name = page.locator("#segmentID")
            name.fill("staff-s2-dashboard-edit")
            submit = page.locator("[data-test='update-segment']")
            with page.expect_response(lambda response: urlparse(response.url).path == api_path
                                      and response.request.method == "PUT") as changed:
                submit.click()
            response = changed.value
            body = response.text()
            result.update({"http_status": response.status, "response_body": body})
            toast = page.locator("#toast")
            try:
                page.wait_for_function("document.querySelector('#toast')?.innerText.trim().length > 0", timeout=3000)
            except PlaywrightTimeoutError:
                pass
            toast_text = toast.inner_text(timeout=2000).strip()
            parsed = json.loads(body) if response.status == 409 else {}
            confirmed = response.status == 409 and parsed.get("code") == "witness_violation" and bool(toast_text)
            result.update({
                "visible_toast": toast_text, "denial_detail_visible": parsed.get("detail", "") in toast_text if parsed else False,
                "changed_form_value": name.input_value(), "browser_version": browser.version,
                "result": "PASS" if confirmed else "FAIL",
            })
            page.screenshot(path=OUTPUT / "dashboard-409.png", animations="disabled")
        finally:
            browser.close()
    write_json(OUTPUT / "dashboard.json", result)
    print(f"{result['result']} dashboard HTTP {result.get('http_status')} and visible feedback")
    if result["result"] != "PASS":
        raise SystemExit("Stopped after dashboard feedback check")


if __name__ == "__main__":
    capture()
