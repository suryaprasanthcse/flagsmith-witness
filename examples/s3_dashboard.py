"""Record the actual local Flagsmith dashboard's mutating HTTP traffic."""

import json
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from bootstrap import read_env
from s3_bootstrap import FIXTURE, OUTPUT, write_capture

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def json_or_text(raw):
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def redact_response(path, body):
    if path.endswith("/invite-links/") and isinstance(body, dict) and "hash" in body:
        return {**body, "hash": "<redacted:invite-hash>"}
    return body


class Dashboard:
    def __init__(self):
        self.env = read_env()
        self.fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.origin = f"http://127.0.0.1:{self.env['WITNESS_PORT']}"
        self.flows = {}
        self.flow = "sign-in"
        self.playwright = sync_playwright().start()
        self.browser = self.playwright.chromium.launch(channel="chrome", headless=True)
        context = self.browser.new_context(viewport={"width": 1440, "height": 1000}, timezone_id="Asia/Kolkata")
        context.route("**/*", lambda req: req.continue_() if req.request.url.startswith(self.origin + "/") else req.abort())
        self.page = context.new_page()
        self.page.on("requestfinished", self.capture)
        self.page.on("requestfailed", self.capture_failed)

    def is_mutation(self, request):
        return request.method in WRITE_METHODS and request.url.startswith(self.origin + "/api/")

    def record(self, request, response=None):
        if not self.is_mutation(request):
            return
        parsed = urlsplit(request.url)
        url = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        headers = request.all_headers()
        if parsed.path == "/api/v1/auth/login/":
            request_body = "<redacted:login-body>"
            body = "<redacted:login-response>"
        else:
            request_body = json_or_text(request.post_data)
            body = redact_response(parsed.path, json_or_text(response.text())) if response else None
        response_headers = response.headers if response else {}
        self.flows.setdefault(self.flow, []).append({
            "method": request.method, "url": url, "request_body": request_body,
            "authorization_scheme": headers.get("authorization", "").partition(" ")[0] or None,
            "has_cookie": "cookie" in headers, "has_sdk_environment_key": "x-environment-key" in headers,
            "http_status": response.status if response else None, "response_body": body,
            "trace": {
                "authenticator": response_headers.get("x-witness-s3-auth"),
                "route": response_headers.get("x-witness-s3-route"),
                "mapping": json_or_text(response_headers.get("x-witness-s3-mapping")),
            },
        })
        self.flush()

    def capture(self, request):
        if self.is_mutation(request):
            self.record(request, request.response())

    def capture_failed(self, request):
        if self.is_mutation(request):
            self.record(request)

    def start(self, name):
        self.page.wait_for_timeout(350)
        self.flow = name
        self.flows.setdefault(name, [])
        self.flush()

    def flush(self):
        write_capture(OUTPUT / "dashboard-calls.json", {"browser": self.browser.version, "flows": self.flows})

    def login(self):
        self.page.goto(self.origin + "/login", wait_until="domcontentloaded")
        self.page.locator("input#email").fill("s2-admin@example.invalid")
        self.page.locator("input#password").fill(self.env["S2_ADMIN_PASSWORD"])
        with self.page.expect_response(lambda r: urlsplit(r.url).path == "/api/v1/auth/login/" and r.request.method == "POST") as reply:
            self.page.locator("#login-btn").click()
        if reply.value.status not in (200, 204):
            raise RuntimeError(f"Dashboard login returned {reply.value.status}")
        self.page.wait_for_url(lambda u: urlsplit(u).path != "/login")

    def segment_page(self):
        fixture = self.fixture
        path = f"/project/{fixture['project_id']}/segments/{fixture['segment_id']}"
        self.page.goto(self.origin + path, wait_until="domcontentloaded")
        self.page.locator("#segmentID").wait_for()

    def flags_page(self):
        path = f"/project/{self.fixture['project_id']}/environment/{self.env['S3_DEMO_CLIENT_KEY']}/features"
        self.page.goto(self.origin + path, wait_until="domcontentloaded")
        self.page.get_by_text("admin_panel", exact=True).first.wait_for()

    def open_flag(self, name):
        self.flags_page()
        self.page.get_by_text(name, exact=True).first.click()
        self.page.locator("#create-feature-modal").wait_for()

    def inspect(self):
        details = self.page.evaluate("""() => ({
            text: document.body.innerText.slice(-4200),
            fields: Array.from(document.querySelectorAll('input,textarea,button,[role=tab]'))
                .filter(e => e.getBoundingClientRect().height && e.type !== 'password')
                .slice(-90).map(e => [e.tagName,e.id,e.getAttribute('data-test'),e.getAttribute('placeholder'),
                  e.getAttribute('aria-label'),e.value || '',e.innerText?.slice(0,90) || '',e.disabled || false])
        })""")
        output = json.dumps(details, ensure_ascii=True)
        for name, value in self.env.items():
            if value and name not in {"WITNESS_PORT", "S3_DASHBOARD_SDK_URL"}:
                output = output.replace(value, "<redacted>")
        print(output)

    def close(self):
        self.page.wait_for_timeout(400)
        self.flush()
        self.browser.close()
        self.playwright.stop()
