"""Public pages: app shell meta tags, privacy policy, robots.txt, sitemap.xml, 404s and icons."""

from __future__ import annotations

import struct
from html import escape
from xml.etree import ElementTree

import pytest

from app import plans, privacy, public_pages

ORIGIN = "https://camode.example"


@pytest.fixture
def origin(monkeypatch):
    monkeypatch.setenv("APP_ORIGIN", ORIGIN)
    return ORIGIN


def test_app_shell_has_absolute_open_graph_urls_and_noindex(client, origin):
    response = client.get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    html = response.text
    assert f'<meta property="og:image" content="{origin}/og-image.jpg" />' in html
    assert f'<meta property="og:url" content="{origin}/" />' in html
    assert '<meta name="robots" content="noindex" />' in html
    assert public_pages.ORIGIN_PLACEHOLDER not in html
    assert client.get("/index.html").text == html


def test_app_shell_escapes_a_forwarded_host(client):
    response = client.get("/", headers={"x-forwarded-host": 'evil.example"><script>'})

    assert '"><script>' not in response.text
    assert "evil.example&quot;&gt;&lt;script&gt;" in response.text


def test_privacy_page_is_public_and_shows_the_current_notice(client):
    response = client.get("/privacy")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    html = response.text
    assert "<title>Privacy policy · CA Mode</title>" in html
    assert privacy.POLICY_VERSION in html
    updated = public_pages.policy_updated_on()
    assert f'<time datetime="{updated.isoformat()}">{updated.day} {updated:%B %Y}</time>' in html
    for section in privacy.NOTICE:
        assert escape(section["title"]) in html
        assert escape(section["body"]) in html
    assert 'name="robots"' not in html


def test_notice_says_there_is_no_third_party_tracking():
    text = " ".join(section["body"] for section in privacy.NOTICE)

    assert "no third-party analytics or tracking" in text


def test_policy_date_comes_from_the_version():
    assert public_pages.policy_updated_on().isoformat() == privacy.POLICY_VERSION.split(".")[0]


def test_robots_blocks_api_and_auth_and_points_to_the_sitemap(client, origin):
    response = client.get("/robots.txt")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    lines = response.text.splitlines()
    assert "Disallow: /api/" in lines
    assert "Disallow: /auth/" in lines
    assert f"Sitemap: {origin}/sitemap.xml" in lines


def test_sitemap_lists_only_the_privacy_terms_and_pricing_pages(client, origin):
    response = client.get("/sitemap.xml")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/xml")
    namespace = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    root = ElementTree.fromstring(response.text)
    entries = {
        url.find("s:loc", namespace).text: url.find("s:lastmod", namespace).text
        for url in root.findall("s:url", namespace)
    }
    assert entries == {
        f"{origin}/privacy": public_pages.policy_updated_on().isoformat(),
        f"{origin}/terms": public_pages.TERMS_UPDATED.isoformat(),
        f"{origin}/pricing": plans.PRICES_UPDATED.isoformat(),
    }


def test_terms_page_is_public_plain_and_linked_from_privacy_and_pricing(client, monkeypatch):
    monkeypatch.delenv("PRICING_CONTACT_EMAIL", raising=False)
    response = client.get("/terms")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    page = response.text
    assert "<title>Terms of use · CA Mode</title>" in page
    assert 'name="robots"' not in page
    assert '/css/public.css' in page
    assert escape(privacy.ADVICE_DISCLAIMER) in page
    assert "not tax or legal advice" in page
    assert "cannot place, change or cancel orders" in page and "move money" in page
    assert "without a service level agreement" in page
    assert "18 or older" in page
    assert escape(public_pages.GOVERNING_LAW) in page
    assert "Ending your use" in page
    assert 'href="/privacy"' in page and 'href="/pricing"' in page
    assert "whoever runs this copy of CA Mode" in page
    assert f'datetime="{public_pages.TERMS_UPDATED.isoformat()}"' in page

    for path in ("/privacy", "/pricing", "/does-not-exist", "/"):
        assert 'href="/terms"' in client.get(path).text


def test_terms_page_escapes_the_contact_address(client, monkeypatch):
    monkeypatch.setenv("PRICING_CONTACT_EMAIL", "team+ca@example.com")
    page = client.get("/terms").text
    assert 'href="mailto:team+ca@example.com"' in page

    monkeypatch.setenv("PRICING_CONTACT_EMAIL", '"><script>alert(1)</script>@x.com')
    page = client.get("/terms").text
    assert "<script>alert(1)" not in page


@pytest.mark.parametrize("path", ["/does-not-exist", "/js/missing.js", "/privacy/extra"])
def test_unknown_page_returns_the_html_404_page(client, path):
    response = client.get(path)

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("text/html")
    assert "Page not found" in response.text
    assert '<meta name="robots" content="noindex" />' in response.text


@pytest.mark.parametrize("path", ["/api/does-not-exist", "/auth/does-not-exist"])
def test_unknown_api_path_keeps_the_json_404(client, path):
    response = client.get(path)

    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


def test_other_http_errors_keep_the_json_body(client):
    response = client.post("/privacy")

    assert response.status_code == 405
    assert response.json() == {"detail": "Method Not Allowed"}


def test_not_found_route_responses_from_handlers_are_unchanged(client, signed_in):
    response = client.get("/api/chats/no-such-chat")

    assert response.status_code == 404
    assert response.json() == {"error": "Chat not found."}


@pytest.mark.parametrize(("path", "content_type", "size"), [
    ("/icon-192.png", "image/png", (192, 192)),
    ("/icon-512.png", "image/png", (512, 512)),
    ("/icon-maskable-512.png", "image/png", (512, 512)),
    ("/apple-touch-icon.png", "image/png", (180, 180)),
])
def test_png_icons_are_served_at_their_declared_size(client, path, content_type, size):
    response = client.get(path)

    assert response.status_code == 200
    assert response.headers["content-type"] == content_type
    assert response.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", response.content[16:24]) == size


def test_favicon_ico_and_open_graph_image_are_served(client):
    ico = client.get("/favicon.ico")
    og = client.get("/og-image.jpg")

    assert ico.status_code == 200
    assert ico.content[:4] == b"\x00\x00\x01\x00"
    assert og.status_code == 200
    assert og.headers["content-type"] == "image/jpeg"
    assert og.content[:3] == b"\xff\xd8\xff"


def test_manifest_lists_png_and_maskable_icons(client):
    manifest = client.get("/manifest.webmanifest").json()

    icons = {(icon["src"], icon["purpose"]) for icon in manifest["icons"]}
    assert ("/icon-192.png", "any") in icons
    assert ("/icon-512.png", "any") in icons
    assert ("/icon-maskable-512.png", "maskable") in icons
    for icon in manifest["icons"]:
        assert client.get(icon["src"]).status_code == 200


def test_shell_template_is_read_once():
    public_pages._shell_template.cache_clear()
    public_pages.app_shell(ORIGIN)
    public_pages.app_shell(ORIGIN)

    assert public_pages._shell_template.cache_info().misses == 1


@pytest.mark.parametrize("path", ["/privacy", "/terms", "/pricing", "/no-such-page"])
def test_public_pages_load_geist_and_the_new_theme_colours(client, path):
    html = client.get(path).text

    assert "family=Geist:wght@400;500;600;700" in html
    assert '<meta name="theme-color" content="#FFFFFF" media="(prefers-color-scheme: light)"' in html
    assert 'content="#000000" media="(prefers-color-scheme: dark)"' in html
    assert "/css/public.css?v=5" in html
    assert "#0a1a15" not in html
    assert "#f4f7f5" not in html


STATUS_PAGES = ("/privacy", "/terms", "/pricing", "/does-not-exist")


def test_status_page_link_is_hidden_until_configured(client):
    for path in STATUS_PAGES:
        assert "Service status" not in client.get(path).text
    assert "statusPageUrl" not in client.get("/api/session").json()


def test_status_page_link_shows_on_public_pages_and_in_the_session(client, monkeypatch):
    monkeypatch.setenv("STATUS_PAGE_URL", "https://status.example.com/ca-mode")

    for path in STATUS_PAGES:
        assert '<a class="public-link" href="https://status.example.com/ca-mode" rel="noopener">Service status</a>' in client.get(path).text
    assert 'href="https://status.example.com/ca-mode" rel="noopener">status page</a>' in client.get("/terms").text
    assert client.get("/api/session").json()["statusPageUrl"] == "https://status.example.com/ca-mode"


@pytest.mark.parametrize("value", ["javascript:alert(1)", "status.example.com", 'https://x.example/"><script>', "  "])
def test_status_page_url_must_be_a_plain_http_address(client, monkeypatch, value):
    monkeypatch.setenv("STATUS_PAGE_URL", value)

    assert public_pages.status_page_url() is None
    assert "Service status" not in client.get("/privacy").text
    assert "statusPageUrl" not in client.get("/api/session").json()


def test_session_hands_the_browser_the_one_advice_disclaimer(client):
    assert client.get("/api/session").json()["adviceDisclaimer"] == privacy.ADVICE_DISCLAIMER


def test_advice_disclaimer_names_sebi_and_is_in_the_notice_terms_and_sign_up():
    text = privacy.ADVICE_DISCLAIMER
    assert "not registered with SEBI as an investment adviser or a research analyst" in text
    assert "general information and education, not personalised investment advice" in text
    sections = {item["title"]: item["body"] for item in privacy.NOTICE}
    assert sections["Not investment advice"].startswith(text)
    shell = (public_pages.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
    assert "I am 18 or older" in shell and "not investment advice" in shell
    # The browser shows the wording it gets from /api/session under Portfolio Analyzer answers.
    app_js = (public_pages.PUBLIC_DIR / "js" / "app.js").read_text(encoding="utf-8")
    assert "answer-disclaimer" in app_js and "session.adviceDisclaimer" in app_js


def test_privacy_page_no_longer_says_it_only_runs_on_this_computer(client):
    html = client.get("/privacy").text
    assert "Digital Personal Data Protection Act" in html
    assert "runs on the computer it is installed on" not in html
