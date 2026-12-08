"""R10 contract-freeze test suite (MARKET_EVENT_CONTRACT_GATE + PIT_CONTRACT_GATE).

Covers: MarketEvent contract, LLM transmission dual gate, event store
(dedup/out-of-order/revision/refusal), simulated stream fixture, and
dev/production state isolation.
"""
