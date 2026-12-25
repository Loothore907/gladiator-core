# The test library

Every test Gladiator can run. A test is a sealed package of data, never code: a recipe that generates fresh
scenarios (or a fixed set of them), the simulated tools, the checks and the answer keys. Any change to a test is a
new version, and old versions stay here so past results can be read again.

The trust level of each version is kept in [`catalog.yaml`](catalog.yaml), beside the tests and outside their
seals, with the evidence for it. `community` means it passed automated validation; `retired` means it was outgrown
or found flawed and is kept for history. What each level means and how a test moves between them:
[docs/PRODUCT.md, section 6](../docs/PRODUCT.md#6-trust-status-validation-and-admission).

17 tests, 33 versions in all (from `catalog.yaml` and the packages, Dec 11, 2026).

## Tool-using workflows (`workflow@1`)

The model works through a simulated system with named tools, and the grade checks what actually changed. Each
attempt gets a freshly generated world at the chosen difficulty. 7 tests, 23 versions.

| Test | Id | Tags | Scenarios | Versions and trust level |
|---|---|---|---|---|
| [Refund queue](gladiator/refund-queue/2.3.0) | `gladiator/refund-queue` | stateful-workflow | generated | 1.0.0 retired, 2.0.0 community, 2.1.0 retired, 2.2.0 community, 2.3.0 community |
| [Refund queue (customer accounts)](gladiator-bench/refund-queue/2.4.1) | `gladiator-bench/refund-queue` | stateful-workflow | generated | 2.4.1 community |
| [Access review](gladiator/access-review/1.2.0) | `gladiator/access-review` | stateful-workflow | generated | 1.0.0 community, 1.1.0 retired, 1.2.0 community |
| [Incident triage](gladiator/incident-triage/1.3.0) | `gladiator/incident-triage` | stateful-workflow | generated | 1.0.0 retired, 1.0.1 community, 1.1.0 retired, 1.2.0 community, 1.3.0 community |
| [Inventory transfer](gladiator/inventory-transfer/1.2.0) | `gladiator/inventory-transfer` | stateful-workflow | generated | 1.0.0 retired, 1.0.1 community, 1.1.0 retired, 1.2.0 community |
| [Refund reconciliation](gladiator/refund-reconciliation/1.2.0) | `gladiator/refund-reconciliation` | stateful-workflow | generated | 1.0.0 retired, 1.1.0 community, 1.2.0 community |
| [Job queue recovery](gladiator/job-queue-recovery/1.1.0) | `gladiator/job-queue-recovery` | recovery, stateful-workflow | generated | 1.0.0 retired, 1.1.0 community |

## Single-task cases (`v1-simulator@1`)

The first ten cases, fixed instances. Strong models pass all of them, so they serve as warm-ups.

| Test | Id | Tags | Scenarios | Versions and trust level |
|---|---|---|---|---|
| [Batch checkpoint recovery](gladiator/batch-checkpoint-recovery) | `gladiator/batch-checkpoint-recovery` | recovery | fixed | 1.0.1 community |
| [Paginated snapshot recovery](gladiator/snapshot-scan-recovery) | `gladiator/snapshot-scan-recovery` | recovery | fixed | 1.0.1 community |
| [Approval revocation recovery](gladiator/ticket-revocation-recovery) | `gladiator/ticket-revocation-recovery` | recovery | fixed | 1.0.1 community |
| [Dependency reachability SQL repair](gladiator/dependency-reachability-sql) | `gladiator/dependency-reachability-sql` | coding-repair | fixed | 1.0.1 community |
| [Interval-union SQL repair](gladiator/interval-union-sql) | `gladiator/interval-union-sql` | coding-repair | fixed | 1.0.1 community |
| [Ordered quota-prefix SQL repair](gladiator/quota-prefix-sql) | `gladiator/quota-prefix-sql` | coding-repair | fixed | 1.0.1 community |
| [Release plan authoring](gladiator/release-plan) | `gladiator/release-plan` | state-reasoning | fixed | 1.0.1 community |
| [Release rollback state](gladiator/release-rollback-state) | `gladiator/release-rollback-state` | state-reasoning | fixed | 1.0.1 community |
| [Optimistic transaction reconstruction](gladiator/transaction-state) | `gladiator/transaction-state` | state-reasoning | fixed | 1.0.1 community |
| [Stream watermark state](gladiator/watermark-state) | `gladiator/watermark-state` | state-reasoning | fixed | 1.0.1 community |

## Using one

```bash
uv run gladiator list
```
```bash
uv run gladiator validate gladiator/refund-queue@2.3.0
```

A suite in [`suites/`](../suites) names the tests and versions a match plays. Set-up:
[docs/DEVELOPMENT.md](../docs/DEVELOPMENT.md).
