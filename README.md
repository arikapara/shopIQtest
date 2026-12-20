# ShopIQ — multi-agent shopping practice

A small orchestration exercise: three agents plus an orchestrator that turns
a shopping need into a ranked, sourced report.

## Agents

| # | Agent | Job | Output |
|---|-------|-----|--------|
| 1 | `ProductResearchAgent` | Finds candidate products for the query | candidate products |
| 2 | `PriceAvailabilityAgent` | Best in-stock offer per candidate | price, merchant, stock, shipping |
| 3 | `QualityReviewsAgent` | Summarises buyer reviews | avg rating, count, verified share, low-confidence flag |

## Flow

```
research ──► [price, quality] (in parallel) ──► merge + score
```

- Research runs first because the other two need its candidates.
- Price and quality run concurrently.
- The merge step scores each product on price, quality and availability.
  Missing dimensions are dropped and the weights re-normalised. They are never
  filled with a guessed value.

## Rules (same as the lab's)

1. Never invent data. A gap is reported as a gap.
2. Failing agents return `Status.ERROR`; the report still builds from the rest.
3. Nothing is ordered or bought. ShopIQ only reads and ranks.

## Run

```bash
cd shopiq
python -m shopiq "wireless headphones" --budget 300
python -m unittest discover -s tests -v
```

The bundled `SyntheticSource` returns fake data, and every record is labelled
`Synthetic`. To use real data, implement the `DataSource` protocol in
`shopiq/sources.py` (search, offers, reviews) and pass it to `Orchestrator`.

## Practice ideas

- Add an LLM to `quality.py` to summarise review text into pros and cons. Keep the
  numeric summary as the fallback.
- Replace the synthetic source with a real feed, or a scraper you are allowed to run.
- Add a fourth agent (e.g. alternatives or return policy) and make the
  orchestrator decide whether to call it.
- Add retries and timeouts per agent.
