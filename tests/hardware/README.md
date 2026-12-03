# Hardware acceptance tests

Real-device tests belong in this directory and must be opt-in. They must never
run in CI or on a developer machine without an explicitly connected DG1000 and
the documented safety checks (arm disabled, stable power, no competing tools).

No hardware test is implemented in the Phase 1 skeleton. Passing mocks or unit
tests here does not prove the serial Boot/Ymodem protocol works.
