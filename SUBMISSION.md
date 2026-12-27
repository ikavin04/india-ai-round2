# Submission checklist

The pasted problem statement lists closing time December 27, 2026 11:59 PM IST, while the later round timeline says December 26, 2026 11:59 PM IST. Confirm the active submission form on the official website before spending time on hosting. The project package does not itself extend the deadline.

- Create a public GitHub repo with an honest, new commit history.
- Ensure the repo contains README.md, ARCHITECTURE.md and .env.example.
- Confirm no committed .env, database files, tokens, real passwords or provider keys.
- Configure deployment and set the exact webhook test secret from your brief in host environment variables, not source.
- Verify the public URL in incognito, /docs, /health, evaluate actor creation, signed payment, dispatch acceptance, tracking and grounded support.
- Run the stress simulator against that deployed URL; record results.
- Check always-on availability through January 31, 2027.
- Review code and demonstrate it yourself. Disclose the actual AI usage.
- Submit only when the live link and public repository are verified.

## Verified evaluation links

- Repository: https://github.com/ikavin04/india-ai-round2 (public, created December 27, 2026).
- Live app: https://3-25-76-34.sslip.io
- API docs: https://3-25-76-34.sslip.io/docs
- Final live regression: 18/18 checks passed. Earlier AWS simulator: 300/300 orders, 100 riders, 39.21 seconds, zero reported errors.
- Review the actual AI usage and code before accepting the submission declaration.

## Three-line project description

Tomato Live is a FastAPI backend with JWT-scoped orders, signed and idempotent payments, a durable async dispatch queue and indexed rider locations.
Atomic assignment enforces capacity and offer expiry, while SSE provides live tracking and approximate ETA; support answers are grounded in authorized order and delay tools.
Includes dispatch race tests, a moving-rider simulator, Docker deployment and architecture documentation.
