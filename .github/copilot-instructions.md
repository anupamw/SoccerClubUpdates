When an idea becomes a feature-request issue, immediately enter the design phase:

- Propose the design in a comment on the issue and wait for explicit human approval, either in the conversation or on the issue. A human checking **Design approved** on the issue also constitutes approval.
- Do not implement before approval, check the approval box yourself, or infer approval from assignment or passing tests.
- After approval, implement within the approved scope and run `docker compose run --rm test` and `docker compose run --rm browser-test`. Fix failures, and report results and remaining risks.
- When the Playwright browser tests pass and other applicable checks succeed, create a pull request without requiring a separate test-review or PR-creation approval.

Keep changes within the approved issue scope. After tests pass, build and start the current checkout with `docker compose up --build --detach --wait api`, verify health and `http://localhost:8000/`, leave the preview running, and report the result. Do not stop or replace an app from another checkout if port 8000 is occupied.
