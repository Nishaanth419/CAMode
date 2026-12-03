"""Pages served without a profile: the app shell, privacy policy, terms, pricing, admin, 404 page, robots.txt and sitemap.xml.

The privacy page renders ``privacy.NOTICE``, so it always matches what profiles accept in the
app, and the pricing page renders ``plans.PLANS``. Only those and the terms page are listed for search engines: the app shell shows the names of the
profiles on this computer, so it carries ``noindex`` (crawlers are still allowed to fetch it, or
they could not read that tag). ``/api/``, ``/auth/`` and ``/admin`` are disallowed outright.
"""

from __future__ import annotations

import functools
import os
import re
from datetime import date
from html import escape
from pathlib import Path
from typing import Final
from urllib.parse import quote
from xml.sax.saxutils import escape as xml_escape

from . import plans, privacy

PUBLIC_DIR: Final = Path(__file__).resolve().parent.parent / "frontend"
PRIVACY_PATH: Final = "/privacy"
PRICING_PATH: Final = "/pricing"
TERMS_PATH: Final = "/terms"
INDEXABLE_PATHS: Final = (PRIVACY_PATH, TERMS_PATH, PRICING_PATH)
# Change with the wording of ``terms_page()``.
TERMS_UPDATED: Final = date(2026, 12, 3)
# Governing law and courts for the terms; the owner fills this in after legal review (``grep -rnF '[[OWNER:' app docs``).
GOVERNING_LAW: Final = "[[OWNER: governing law and courts, for example the laws of India and the courts at a named city]]"
_HTTP_URL: Final = re.compile(r"^https?://[^\s\"'<>]+$")
ORIGIN_PLACEHOLDER: Final = "{{origin}}"
# Paths whose 404s stay JSON for API clients; everything else gets the HTML page.
API_PREFIXES: Final = ("/api/", "/auth/")


def status_page_url() -> str | None:
    """The public status page (``STATUS_PAGE_URL``), when it is an http(s) address; unset hides every link to it."""
    value = os.getenv("STATUS_PAGE_URL", "").strip()
    return value if _HTTP_URL.match(value) else None


def _status_link() -> str:
    url = status_page_url()
    return f' <a class="public-link" href="{escape(url, quote=True)}" rel="noopener">Service status</a>' if url else ""


def policy_updated_on() -> date:
    """Return the date in ``POLICY_VERSION`` (``YYYY-MM-DD.n``)."""
    return date.fromisoformat(privacy.POLICY_VERSION.split(".")[0])


@functools.cache
def _shell_template() -> str:
    return (PUBLIC_DIR / "index.html").read_text(encoding="utf-8")


def app_shell(origin: str) -> str:
    """Return index.html with absolute URLs (Open Graph needs them) under ``origin``."""
    return _shell_template().replace(ORIGIN_PLACEHOLDER, escape(origin, quote=True))


def robots_txt(origin: str) -> str:
    return (
        "User-agent: *\n"
        "Disallow: /api/\n"
        "Disallow: /auth/\n"
        "Disallow: /admin\n"
        "Allow: /\n"
        "\n"
        f"Sitemap: {origin}/sitemap.xml\n"
    )


def _last_modified(path: str) -> date:
    if path == PRICING_PATH:
        return plans.PRICES_UPDATED
    return TERMS_UPDATED if path == TERMS_PATH else policy_updated_on()


def sitemap_xml(origin: str) -> str:
    urls = "".join(
        f"  <url><loc>{xml_escape(origin + path)}</loc><lastmod>{_last_modified(path).isoformat()}</lastmod></url>\n"
        for path in INDEXABLE_PATHS
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{urls}"
        "</urlset>\n"
    )


def is_api_path(path: str) -> bool:
    return path.startswith(API_PREFIXES)


def _page(
    *, title: str, description: str, body: str, is_indexable: bool, is_wide: bool = False, head: str = "",
) -> str:
    page_class = "public-page public-page-wide" if is_wide else "public-page"
    robots = "" if is_indexable else '  <meta name="robots" content="noindex" />\n'
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta name="theme-color" content="#FFFFFF" media="(prefers-color-scheme: light)" />
  <meta name="theme-color" content="#000000" media="(prefers-color-scheme: dark)" />
  <meta name="description" content="{escape(description)}" />
{robots}  <title>{escape(title)} · CA Mode</title>
  <link rel="icon" href="/favicon.ico" sizes="48x48" />
  <link rel="icon" type="image/svg+xml" href="/icon.svg" />
  <link rel="apple-touch-icon" href="/apple-touch-icon.png" />
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Geist:wght@400;500;600;700&family=Geist+Mono:wght@400;500&display=swap" rel="stylesheet" />
  <link rel="stylesheet" href="/css/public.css?v=5" />
{head}</head>
<body>
  <main class="{page_class}">
    <a class="public-brand" href="/"><img src="/icon.svg" width="36" height="36" alt="" />CA Mode</a>
{body}
  </main>
</body>
</html>
"""


def privacy_page() -> str:
    """Return the privacy policy page, built from the notice every profile accepts."""
    updated = policy_updated_on()
    sections = "".join(
        f'    <section>\n      <h2>{escape(item["title"])}</h2>\n      <p>{escape(item["body"])}</p>\n    </section>\n'
        for item in privacy.NOTICE
    )
    body = f"""    <h1>Privacy policy</h1>
    <p class="public-meta">Last updated <time datetime="{updated.isoformat()}">{updated.day} {updated:%B %Y}</time>
      · Notice version {escape(privacy.POLICY_VERSION)}</p>
    <p class="public-lead">How CA Mode uses your personal data, under India's Digital Personal Data Protection Act,
      2023. This is the same notice each profile reads and accepts before it can chat, connect INDmoney or save
      history.</p>
{sections}    <p><a class="public-button" href="/">Open CA Mode</a> <a class="public-link" href="{TERMS_PATH}">Terms of use</a>
      <a class="public-link" href="{PRICING_PATH}">Pricing</a>{_status_link()}</p>"""
    return _page(
        title="Privacy policy",
        description="What CA Mode stores, who processes it, how long it is kept, and how to see, correct or delete your data.",
        body=body,
        is_indexable=True,
    )


def terms_page() -> str:
    """Return the terms of use: plain rules for using CA Mode, without promises the code does not keep.

    DRAFT FOR LEGAL REVIEW: the wording is not legal advice; ``GOVERNING_LAW`` and the privacy notice's
    ``[[OWNER: ...]]`` values must be filled in and reviewed by a lawyer before a public launch.
    """
    contact = plans.contact_email()
    reach = (
        f'<a class="public-link" href="mailto:{escape(contact, quote=True)}">{escape(contact)}</a>'
        if contact else "whoever runs this copy of CA Mode"
    )
    status = status_page_url()
    status_text = (
        f' Planned work and outages are posted on the <a class="public-link" href="{escape(status, quote=True)}" '
        'rel="noopener">status page</a>.' if status else ""
    )
    sections = (
        ("Who runs CA Mode",
         f"The hosted copy of CA Mode is run by {escape(privacy.DATA_FIDUCIARY)}. A copy that you or someone else runs "
         "on another computer is run by them, and these terms apply between you and them."),
        ("Information and education only",
         f"{escape(privacy.ADVICE_DISCLAIMER)} They are written by an AI model from your question, the data "
         "you connect and the details you enter, and they can be wrong, incomplete or out of date. They are not "
         "tax or legal advice either. Check anything important yourself, or with a SEBI-registered adviser or "
         "another qualified professional, before you act on it. Decisions you make, and their results, are yours."),
        ("No trading",
         "CA Mode only reads your holdings and related data. It cannot place, change or cancel orders, start or "
         "stop SIPs, or move money, and it is not meant to tell you to buy or sell a particular investment."),
        ("Who can use it",
         "You must be 18 or older and able to agree to these terms. Use CA Mode only for your own finances, with "
         "accounts and statements that are yours."),
        ("Your profile",
         "Keep your PIN and recovery code to yourself. Your saved history is locked with them: if you lose both, "
         "nobody can recover it, including whoever runs CA Mode. You are responsible for what is done with your "
         "profile while it is signed in, and for the accuracy of the details you enter."),
        ("Connected accounts",
         "When you connect INDmoney or a broker, you allow CA Mode to read your holdings from it on your behalf. "
         "Your use of those services stays under their own terms, and CA Mode is not responsible for the data they "
         "provide."),
        ("Using CA Mode fairly",
         "Do not try to reach other people's profiles or data, get around usage limits, overload the service, "
         "copy it with automated tools, or use it for anything unlawful."),
        ("Plans, limits and payment",
         f'Plans, prices, credits, daily limits and the refund policy are on the <a class="public-link" href="{PRICING_PATH}">pricing page</a>. '
         "There is no online checkout: plan changes are made by whoever runs this copy. Limits may change, and "
         "the pricing page always shows the current ones."),
        ("Availability",
         "CA Mode is provided as it is, without a service level agreement. It may be slow or unavailable at "
         "times, for example while it is updated or when an AI provider, INDmoney or a broker is down, and "
         f"features may change or be removed.{status_text}"),
        ("Ending your use",
         "You can stop at any time and delete your profile from the profile dialog, which deletes everything "
         "stored for it (see the privacy policy for backups). Whoever runs CA Mode may sign out, limit or delete "
         "a profile that breaks these terms or the law, and may stop offering the service; paid plans are then "
         "handled as the refund policy says."),
        ("Liability",
         "As far as the law allows, whoever runs CA Mode is not liable for losses from decisions made on its "
         "answers, from wrong or missing data provided by INDmoney, brokers or other sources, or from the "
         "service being unavailable."),
        ("Your data",
         f'What CA Mode saves, who processes it, how long it is kept and how to see, correct or delete it is in the '
         f'<a class="public-link" href="{PRIVACY_PATH}">privacy policy</a>.'),
        ("Governing law",
         f"These terms are governed by {escape(GOVERNING_LAW)}."),
        ("Changes and contact",
         f"These terms may change; the date at the top shows the last change. Questions go to {reach}."),
    )
    # Section bodies are fixed text written above; values from configuration or constants are escaped.
    body_sections = "".join(
        f'    <section>\n      <h2>{escape(title)}</h2>\n      <p>{text}</p>\n    </section>\n' for title, text in sections
    )
    body = f"""    <h1>Terms of use</h1>
    <p class="public-meta">Last updated <time datetime="{TERMS_UPDATED.isoformat()}">{TERMS_UPDATED.day} {TERMS_UPDATED:%B %Y}</time></p>
    <p class="public-lead">The rules for using this copy of CA Mode, in plain words.</p>
{body_sections}    <p><a class="public-button" href="/">Open CA Mode</a> <a class="public-link" href="{PRIVACY_PATH}">Privacy policy</a>
      <a class="public-link" href="{PRICING_PATH}">Pricing</a>{_status_link()}</p>"""
    return _page(
        title="Terms of use",
        description="The rules for using CA Mode: information and education only, not investment advice; read-only accounts; fair use.",
        body=body,
        is_indexable=True,
    )


def admin_page() -> str:
    """Return the operator's admin page; ``js/admin.js`` fills it from ``/api/admin/*``."""
    body = """    <h1>Admin</h1>
    <p class="public-lead">Profiles on this copy of CA Mode, their plans and usage. PIN-locked history is never shown here.</p>
    <div id="admin" aria-live="polite"><p class="admin-muted">Loading…</p></div>"""
    return _page(
        title="Admin",
        description="Manage CA Mode profiles and plans.",
        body=body,
        is_indexable=False,
        is_wide=True,
        head='  <link rel="stylesheet" href="/css/admin.css?v=3" />\n  <script src="/js/admin.js?v=5" defer></script>\n',
    )


def not_found_page() -> str:
    body = f"""    <div class="public-not-found">
      <p class="public-code" aria-hidden="true">404</p>
      <h1>Page not found</h1>
      <p class="public-lead">This address is not part of CA Mode. It may have been mistyped, or the page has moved.</p>
      <p class="public-links"><a class="public-button" href="/">Go to CA Mode</a> <a class="public-link" href="/pricing">Pricing</a>
        <a class="public-link" href="/privacy">Privacy policy</a> <a class="public-link" href="/terms">Terms of use</a>{_status_link()}</p>
    </div>"""
    return _page(
        title="Page not found",
        description="This address is not part of CA Mode.",
        body=body,
        is_indexable=False,
    )


def _plan_action(plan: plans.Plan, contact: str | None) -> str:
    if plan.id == "free":
        return '<a class="public-button" href="/">Start free</a>'
    if contact is None:
        return '<p class="plan-contact">Ask whoever runs this copy of CA Mode to change your plan.</p>'
    subject = quote(f"CA Mode {plan.name} plan")
    label = "Choose Individual" if plan.id == "individual" else "Contact us"
    return f'<a class="public-button" href="mailto:{escape(contact, quote=True)}?subject={subject}">{label}</a>'


def pricing_page() -> str:
    """Return the pricing page: the plans in ``plans.PLANS`` and why a hosted team copy costs more."""
    free_questions = plans.free_daily_questions()
    zone = plans.reset_zone()
    contact = plans.contact_email()
    individual_credits = f"{plans.PLANS['individual'].monthly_credits or 0:,}"
    cards = ""
    for plan in plans.PLANS.values():
        features = "".join(
            f"<li>{escape(feature.format(free_questions=free_questions, zone=zone, monthly_credits=f'{plan.monthly_credits or 0:,}'))}</li>"
            for feature in plan.features
        )
        period = f' <span class="plan-period">{escape(plan.period)}</span>' if plan.period else ""
        featured = " plan-featured" if plan.id == "individual" else ""
        cards += f"""      <section class="plan{featured}" aria-labelledby="plan-{plan.id}">
        <h2 id="plan-{plan.id}">{escape(plan.name)}</h2>
        <p class="plan-price">{escape(plan.price)}{period}</p>
        <p>{escape(plan.summary)}</p>
        <ul>{features}</ul>
        {_plan_action(plan, contact)}
      </section>
"""
    body = f"""    <h1>Pricing</h1>
    <p class="public-lead">Start free with {free_questions} questions a day. Pay for monthly credits on a privately
      hosted model, or for a copy of CA Mode hosted for your team.</p>
    <div class="plans">
{cards}    </div>
    <section>
      <h2>Why a team costs more than one person</h2>
      <p>Individual plans share one copy of CA Mode whose answers come by default from model hosts that say they keep no prompts (with OpenAI as a backup), and each
        month comes with its own credits. A team or organisation gets its own hosted copy: a server, its
        own database and a model sized for more people, which we set up, back up and keep running. That hosting is what
        raises the price, so it depends on how many members you have and how much they ask.</p>
    </section>
    <section>
      <h2>What counts as a question</h2>
      <p>Each chat message that gets an answer. A question that gets no answer (the model failed, or INDmoney needs
        reconnecting) is not counted. The free count starts again at midnight {escape(zone)}.</p>
    </section>
    <section>
      <h2>Credits and top-ups</h2>
      <p>The Individual plan comes with {individual_credits} credits a month. One credit is 1,000 tokens of the
        model's work (the question, the data it reads and the answer), so a typical answer costs a few credits; a
        question that gets no answer costs nothing. Credits renew on the day of the month your plan started and
        don't carry over. Once they are used you can top up at any time; top-up credits are kept until used.</p>
    </section>
    <section>
      <h2>How to upgrade</h2>
      <p>There is no online checkout yet. Get in touch and we move your existing profile to the new plan, so your chats,
        goals and snapshots stay where they are. Prices are in Indian rupees and exclude GST.</p>
    </section>
    <section>
      <h2>Refund policy</h2>
      <ul>
        <li>Ask within 30 days of paying and we refund the full amount, whatever you have used.</li>
        <li>One refund per user.</li>
        <li>To ask, contact whoever runs this copy of CA Mode.</li>
      </ul>
    </section>
    <p><a class="public-button" href="/">Open CA Mode</a> <a class="public-link" href="{PRIVACY_PATH}">Privacy policy</a>
      <a class="public-link" href="{TERMS_PATH}">Terms of use</a>{_status_link()}</p>"""
    return _page(
        title="Pricing",
        description=(
            f"CA Mode is free for {free_questions} questions a day. Individual plans come with monthly credits on a "
            "hosted AI model, and a 30-day refund; teams and organisations get their own hosted copy."
        ),
        body=body,
        is_indexable=True,
        is_wide=True,
    )
