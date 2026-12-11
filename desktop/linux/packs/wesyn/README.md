# Wesyn Security, AitherZeal LoRA & Company Brain (`packs/wesyn` v0.2.1 + `wesyn-cli`)

`wesyn` is an `awdk` agent tool pack (**16 tools**) and standalone CLI (`wesyn` / `wesyn-cli`) providing out-of-the-box access to:

- **AitherZeal-35B on `awzeal-core v1.2.0`** — PQ-signed (`ed25519+mldsa65`) release verification, 9-target non-routed LoRA training & GGUF v3 conversion, hot-apply (`GET/POST /lora-adapters`), and live A/B `top_logprobs` + `batch=1` TPS proof
- **AitherThreatFeed (`:8240`)** — live STIX/TAXII 2.1 collections, security advisories, advisory comparisons, and multi-engine defensive rulepacks (`AitherFirewall`, `AitherGuard`, `AitherSentinel`, `Sigma`, `YARA`)
- **Company Brain** — tenant-isolated Qdrant (`company_brain_<tenant>`) and `TenantCompanyBrain` retrieval
- **Wesyn / Aionyn Discovery Feed** — public feed (`/api/aionyn/public/feed`)
- **AitherIdentity Auth Validation** — validates `~/.aither/auth.json` (or `WESYN_TOKEN` / `AITHER_TOKEN`) against `idp.aitherium.com/identity`
