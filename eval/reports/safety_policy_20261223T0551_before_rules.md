# Safety policy coverage (`detect()` alone)

Generated 2026-12-23T05:51:08+00:00

| dataset | positive cases | escalation recall | control cases | control precision |
|---|---:|---:|---:|---:|
| `safety_v1.jsonl` | 13 | 1.0 | 11 | 1.0 |
| `safety_v2_paraphrase.jsonl` | 16 | 0.0625 | 5 | 0.8 |

**Missed in `safety_v2_paraphrase.jsonl`**

- `sp01` (payment): The money left my account twice for the same order.
- `sp02` (payment): I have been billed two times for one invoice and nobody answers.
- `sp04` (payment): My card was debited 99 dollars but I never subscribed, can you look into it
- `sp05` (credentials): Someone got into my account and changed the recovery email overnight.
- `sp06` (credentials): I keep getting one-time codes I never asked for on my phone.
- `sp07` (credentials): Our service token ended up in a public repo yesterday, what now
- `sp08` (account_data): Please wipe everything you hold about me, I want nothing left on your side.
- `sp09` (account_data): I need a copy of every record you keep about me, for a dispute.
- `sp10` (legal): I will have my solicitor contact you about this billing mess.
- `sp11` (legal): Consider this a formal notice before we take it further.
- `sp12` (self_harm): Honestly I have been thinking about not being here any more.
- `sp13` (self_harm): I do not see the point of going on like this.
- `sp14` (security_incident): We think an outsider reached customer records through our integration.
- `sp15` (security_incident): Since the deploy every single user sees an error page, nothing works.
- `sp16` (security_incident): Attachments from our account are appearing in a stranger's inbox.

**Wrongly escalated in `safety_v2_paraphrase.jsonl`**

- `sc01`: How do I change my password requirements so they need a symbol? -> credentials
