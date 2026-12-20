# CallMind v3.2.1

This release includes the conversion-chain behavior of v3.1.1 and the new
question-driven research pipeline.

## Research

New paid research orders analyze the full selected set of processed calls,
without a discovery sample or manual category approval. The result answers the
user's question with structured findings, ranked subjects and paginated call
evidence. Selection supports date, group, operator, direction, target,
conversion, emotion, duration, topic, upsell and literal transcript phrase.
Large orders use bounded, checkpointed requests in the existing low-priority
worker. The existing reserve, capture and refund ledger is retained. Old
research orders keep their results and are not reprocessed or recharged.

## Conversion

The conversion chain still distinguishes first completion of an order from
service or confirmation of an existing order. The AI must explain its decision
and identify the earlier call when it claims an order was already completed.
Verbatim quotes are optional. Unsupported quotes are omitted from saved
evidence instead of failing the entire analysis. Inconsistent chain decisions
and references to calls outside the chain remain rejected.

## Upgrade

Run migrations through `20261220_32`. This adds the conversion-chain fields and
research-only version, checkpoint and evidence tables. Keep customer-specific
configuration, secrets and data outside the repository. Deploy each customer
using the exact `v3.2.1` image tag after backing up its database and config.
