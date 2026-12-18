# CallMind v2.3.0

The main Conversion table now counts successful outcomes of original incoming
appeals, splitting **immediate success**, **success after callback** and **total
conversion**. The rate is total successes divided by eligible target appeals.

- Delayed outcomes belong to the date and operator of the source appeal, even when
  a different operator closes it or the closing call falls outside the report dates.
- A linked successful follow-up, incoming or outgoing, cannot create a second
  conversion. Linked incoming closing calls are excluded from the appeal denominator.
  The ordinary Calls list still contains every call and preserves its original AI result.
- Existing explicit-callback-promise and configurable-window requirements remain.
- Table filters, count drilldowns and the Conversion Excel export use the same
  attribution rules. The closing call link respects operator access restrictions.
- A delayed sale amount is taken once from the confirming call. Upsell indicators
  remain based on the source call. Other dashboards retain their call-level metrics.
- Window changes, manual links and reanalysis are reflected on refresh without a
  stale conversion-table cache. No new AI requests, migration or reanalysis required.

Validation covers different operators/dates, incoming closing calls, duplicate
follow-ups, missing callback promises, filters, settings/manual changes and export
consistency. Deploy with a database/configuration backup and retain the prior image;
the migration head remains `20261218_29` for both versions.
