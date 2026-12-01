When an idea becomes a feature-request issue, immediately enter the design phase:

- Propose the design in a comment on the issue and wait until a human checks **Design approved** before implementation.
- Never check approval boxes yourself or infer approval from assignment or passing tests.
- After approval, implement within the approved scope and run `docker compose run --rm test` and `docker compose run --rm browser-test`. Fix failures, and report results and remaining risks.
- Stop until a human checks **Test results reviewed**. Create a pull request only after a human also checks **Pull request creation approved**.

Keep changes within the approved issue scope. After tests pass, build and start the current checkout with `docker compose up --build --detach --wait api`, verify health and `http://localhost:8000/`, leave the preview running, and report the result. Do not stop or replace an app from another checkout if port 8000 is occupied.
