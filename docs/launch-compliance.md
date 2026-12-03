# Launch compliance: open items for the owner

[← Back to the README](../README.md)

> **Not legal advice.** This memo was drafted to organise questions for the owner and a lawyer. It is not legal, regulatory or tax advice, and nothing here has been checked by a lawyer. Every statement about a law, a regulator's rules or another company's terms must be confirmed against the current official text before you rely on it. Have the privacy notice (`app/privacy.py`), the terms (`/terms`) and this memo reviewed by a lawyer before CA Mode is opened to the public.

Status on 3 December 2026: CA Mode is moving from a team pilot to public users, hosted on Oracle Cloud Free in India, with answers from OpenRouter (hosts that keep no prompts) and OpenAI as the backup. The launch copy (notice version `2026-12-03.1`, terms dated 3 December 2026) is drafted with `[[OWNER: …]]` placeholders. List them with:

```bash
grep -rn "\[\[OWNER:" app docs
```

Each item below has a checkbox, an owner and a due date to fill in.

## 1. SEBI: Investment Adviser or Research Analyst registration

- [ ] **Decide whether CA Mode needs registration, with a lawyer's written view.**
  Owner: `[[OWNER: name]]` · Due: `[[OWNER: date]]`

What CA Mode does today:

- It reads a user's own holdings from INDmoney, brokers and CAS statements, read-only, and explains them: allocation, returns, tax estimates, goal progress and fund facts.
- It cannot trade.
- Its prompts tell the model not to tell users to buy or sell a specific security, and not to promise returns. The general agent ends with a line saying the answer is information, not investment advice.
- Goal suitability is by category from fixed rules, labelled "not advice". Fund lists are "listed by name, not ranked".
- Batch 4 adds an eval set that checks personalised buy, sell and allocate requests get a refusal or an information-only answer.

The question for the lawyer: does an app that analyses a named person's own portfolio and goals, for a fee (the Individual plan), fall under the SEBI (Investment Advisers) Regulations, 2013 or the SEBI (Research Analysts) Regulations, 2014? This holds even though it is positioned as information and education, refuses buy and sell calls, and shows a disclaimer.

Also ask:

- whether the "information and education" exemptions and the regulations' rules on "advice" have changed since they were last read;
- whether the paid plan changes the answer;
- whether the goal-suitability and fund-list features need rewording.

What the copy says now:

- The disclaimer `privacy.ADVICE_DISCLAIMER` reads: "CA Mode is not registered with SEBI as an investment adviser or a research analyst. Its answers are general information and education, not personalised investment advice or a recommendation to buy, sell or hold anything."
- It appears in the privacy notice, so profiles accept it at sign-up.
- The sign-up checkbox mentions it.
- It is in the terms ("Information and education only", "No trading").
- It shows under every Portfolio Analyzer answer.

If registration is needed, the disclaimer, the pricing page and possibly the product scope change before launch.

## 2. INDmoney (and brokers): third-party terms

- [ ] **Confirm in writing that a third-party app may connect *other people's* INDmoney accounts through INDmoney's MCP server and OAuth, for a fee.**
  Owner: `[[OWNER: name]]` · Due: `[[OWNER: date]]`
- [ ] **Do the same for each broker CA Mode connects**: Zerodha, FYERS, Kotak Neo, Upstox, Dhan and Groww. Cover the hosted MCP servers and OAuth client registrations.
  Owner: `[[OWNER: name]]` · Due: `[[OWNER: date]]`

Today CA Mode registers its own OAuth client dynamically with INDmoney and each broker. It stores the tokens encrypted with the server's master key and uses only read tools (`read_tools` allowlist). It also asks INDmoney for fund logos with the user's own token.

Ask each provider:

- whether multi-user third-party use is allowed;
- whether a commercial plan changes that;
- whether there is a data-sharing or API agreement to sign;
- what they require in your privacy notice.

## 3. LLM providers: data processing agreements and retention

- [ ] **OpenRouter: accept or sign its data processing terms.** Confirm that `provider.data_collection: deny` (sent with every request by `agent.request_extras`) is a contractual commitment and not only a routing preference. Record which hosts serve the chosen model.
  Owner: `[[OWNER: name]]` · Due: `[[OWNER: date]]`
- [ ] **OpenAI (backup): accept its data processing addendum.** Confirm API data is not used for training, and record its retention period for abuse monitoring. Apply for zero data retention if it is available for the account.
  Owner: `[[OWNER: name]]` · Due: `[[OWNER: date]]`
- [ ] **Groq**: the same, or remove it from the hosted copy's provider list if it will not be offered to users.
  Owner: `[[OWNER: name]]` · Due: `[[OWNER: date]]`
- [ ] **Production must never set `OPENROUTER_DATA_COLLECTION=allow`.** That setting turns off the "hosts that say they keep no prompts" promise in the notice. Add a check to the deploy runbook.
  Owner: `[[OWNER: name]]` · Due: `[[OWNER: date]]`
- [ ] **Sign the other processors' terms**: logo.dev, Oracle Cloud and Cloudflare. Add the R2 and error-tracking providers once batch 5 picks them.
  Owner: `[[OWNER: name]]` · Due: `[[OWNER: date]]`

## 4. Google OAuth verification

- [ ] **Submit the Google sign-in OAuth app for verification**, so public users don't see the "unverified app" warning.
  Owner: `[[OWNER: name]]` · Due: `[[OWNER: date]]`
  - It needs a verified domain, a homepage, and the `/privacy` and `/terms` URLs on that domain.
  - The current hosted address is an `sslip.io` name, which may not qualify, so a real domain is likely needed first.
- [ ] **Plan the stricter review for any Gmail scope** (the CAS-from-email idea) before building it. Restricted scopes may need a security assessment.
  Owner: `[[OWNER: name]]` · Due: `[[OWNER: date]]`

## 5. DPDP Act 2023 and the DPDP Rules: timeline and gaps

- [ ] **Confirm which DPDP Rules obligations are in force on the launch date.**
  Owner: `[[OWNER: name]]` · Due: `[[OWNER: date]]`
  - The Rules phase obligations in over time. Do not rely on dates from memory: check the notified Rules and any later amendments.
  - Fill in `GRIEVANCE_RESPONSE` and `BREACH_TIMELINE` in `app/privacy.py` from them.
- [ ] **Fill in the data fiduciary and grievance officer.**
  Owner: `[[OWNER: name]]` · Due: `[[OWNER: date]]`
  - Legal entity name and registered address: `DATA_FIDUCIARY`.
  - Hosted site address: `HOSTED_SITE`.
  - Grievance officer name, email and postal address: `GRIEVANCE_OFFICER`.
  - Governing law and courts: `public_pages.GOVERNING_LAW`.
  - Bump `POLICY_VERSION` when they change.
- [ ] **Decide what the notice says on copies other people run.** `NOTICE` is shared by every copy, including one on someone's own Mac, so the hosted operator's entity name shows there too. Options:
  - accept that;
  - make the fiduciary section depend on configuration;
  - drop it when no entity is configured.

  Owner: `[[OWNER: name]]`
- [ ] **Write a breach response runbook.** Cover who decides, how users and the Data Protection Board are told and in what time, and which logs to keep. Nothing in the repository covers this today.
  Owner: `[[OWNER: name]]` · Due: `[[OWNER: date]]`
- [ ] **Decide on a process for nominees.** The notice says to write to the grievance officer. There is no in-app feature.
  Owner: `[[OWNER: name]]`
- [ ] **Decide whether to keep consent records after a profile is deleted** (proof of consent).
  Owner: `[[OWNER: name]]`
  - Today `consents` rows are deleted with the profile (`ON DELETE CASCADE`, pinned by `test_deleting_profile_removes_consents`).
- [ ] **Decide on retention for unused profiles.**
  Owner: `[[OWNER: name]]`
  - Today a profile is kept until it is deleted.
  - Check whether the Rules require deletion after a period without use for this kind of service. If so, build a sweep and a warning email, and update the notice.
- [ ] **Decide whether an 18+ checkbox is enough.**
  Owner: `[[OWNER: name]]`
  - The consent checkbox now says "I am 18 or older". There is no other age check, and no verifiable parental consent.
- [ ] **Confirm the hosting region** (for example Oracle Hyderabad) and that backups and logs stay in India.
  Owner: `[[OWNER: name]]`
  - The operator's Mac pulls backups (`deploy/pull-backups.sh`), so confirm where it is.
  - Confirm where R2 will store backups once batch 5 sets it up.
- [ ] **Confirm cross-border transfers are allowed** for each processor's country under the DPDP Act and any notified restrictions.
  Owner: `[[OWNER: name]]`

## 6. Other launch copy to finish

- [ ] **Fill in the remaining placeholders**: run `grep -rn "\[\[OWNER:" app docs` and fill every value.
  Owner: `[[OWNER: name]]`
- [ ] **Set up a status page** (for example a free hosted uptime page) and set `STATUS_PAGE_URL` on the server.
  Owner: `[[OWNER: name]]`
- [ ] **Merge the notice sentences from batch 4 and batch 5** at the `PLACEHOLDER(batch …)` comments in `app/privacy.py`, then bump `POLICY_VERSION` once more.
  Owner: `[[OWNER: name]]`
- [ ] **Get a lawyer's review** of `/privacy`, `/terms`, `/pricing` (refund policy, GST wording) and this memo.
  Owner: `[[OWNER: name]]` · Due: `[[OWNER: date]]`
