# CallMind v2.4.1

When a previous summary is available, the main analysis request now asks for a
short factual classification of the current commercial action before the summary
and target/conversion labels: new order, completion, existing-order service, or other.

The model must cite evidence that the same order was finalized before the current
call before describing the call as service on an already completed order. Repeating
the order at the end of the current call is not such evidence. Instructions include
both completion and genuine existing-order-service examples.

The previous-call input remains **only its short summary**. This adjustment adds no
extra AI request to the production analysis pipeline and changes no schema or client
settings. It is intended to address a real callback that the model still misclassified
after receiving the previous summary in v2.4.0.

Local request-construction and regression tests use a mocked AI transport. Three
authorized DeepSeek checks confirmed the intended classifications: completion of
the reported callback (target, success, 1130 RUB), service on an existing order
(not target, no new conversion), and a new order by a returning customer (target,
success). No call results or Telegram deliveries were written by these checks.

Known limitation: the real-case summary still inferred takeaway without adequate
evidence. The order/conversion classification was verified; fulfillment wording
in the model-generated summary remains inaccurate in this example.
