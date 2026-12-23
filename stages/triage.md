# Stage: triage

The module tests or lint failed on your previous round, run by the dispatcher in a fresh
environment. `/task/feedback.md` holds the summary, the lint output and the tail of the test log.

## Procedure

1. Read `/task/feedback.md` and find the first real failure.
2. Reproduce it in this container with the self-test command from the implement stage (new
   database name, log to `/out/selftest.log`).
3. If the failure comes from a file you changed, fix it, re-run the self-test until it ends with
   `0 failed, 0 error(s) of N tests` and N > 0, and commit on branch `work`.
4. If the failure is not tied to a file you changed, do not change code to make it go away. Write
   `/out/handback.md` with the failing test, the log lines, and why you think it is not caused by
   the change. The dispatcher runs the same test on the base commit to check that.
5. Update `/out/changelog.md` with what you fixed.

Same rules as the implement stage: never delete, skip or weaken a test, never call a failure
"flaky", never reach the network.
