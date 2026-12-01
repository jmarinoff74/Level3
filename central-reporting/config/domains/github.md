# GitHub domain

Repository activity served by the GitHub MCP server: repositories, commits,
pull requests, issues, reviews and the people behind them.

## What questions belong here

Contribution analytics — commits and PRs over time, per author, per
repository; review load and time-to-first-review; issue throughput and
backlog age; release cadence. These are engineering-process questions, not
Takeda manufacturing metrics — never answer one from the metric warehouse or
the PO adherence dataset, and say plainly when a question needs both.

## Grain and vocabulary

- A **commit** belongs to one repository and one author; the author's GitHub
  login is the stable identity, display names change.
- A **pull request** has separate created / first-review / merged timestamps.
  "Time to review" means created → first review, not created → merged; state
  them separately rather than collapsing them.
- **Contributions** in GitHub's own UI include commits, PRs, reviews and
  issues. When a user says "contributions", ask which they mean or report the
  breakdown — a bare commit count is usually not what they pictured.

## Rules

- Query, never estimate. Repository, author and date-range filters all belong
  in the tool call; do not fetch broadly and count in prose.
- Bounded windows only. An unbounded history scan over a large repository is
  slow and usually not the question — default to the last 90 days unless the
  user names a range.
- Report what the tool returned, including when it truncated. Pagination
  limits are a fact about the answer, not a detail to hide.
- Private repositories are visible only if the configured token can see them.
  An empty result may mean "no access", not "no activity" — say which.
