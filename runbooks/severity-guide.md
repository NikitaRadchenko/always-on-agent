# Runbook: Severity Classification Guide

Apply these criteria to MEASURED values (error rate, latency vs. baseline, alerts, customer scope).
Quote the numbers you used. If measurements fall between levels, choose the LOWER severity and state the uncertainty.

| Level | Customer impact | Measured signals |
|---|---|---|
| **P0** | Total outage, or data loss/corruption, for all or nearly all customers | Core function failing for >50% of requests; multiple page-level alerts |
| **P1** | Major degradation of a CORE customer function (checkout, login, orders, search) for most customers | Error rate 10-50% on that function, or p99 latency >= 5x baseline; page-level alerts firing |
| **P2** | Noticeable degradation for a SUBSET of customers; workaround or retry usually works | Error rate 1-10%, or p99 latency 2-4x baseline; warning/ticket-level alert at most |
| **P3** | Minor or non-customer-facing; delays but no loss; few customers notice | Error rate < 1%, p99 latency < 2x baseline; no page-level alert; background/non-core function |

Notes:
- A degraded NON-core or asynchronous function (e.g. notifications delivered late, not lost) caps at P2 unless data is lost.
- Severity reflects current customer impact, not how alarming the suspected cause is.
- Escalate one level if impact is actively growing and would cross the next threshold within an hour.
