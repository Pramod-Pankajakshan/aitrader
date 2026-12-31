# SimpleBot — Standing Development Procedure

Every code change, no matter how small, must follow this sequence before deployment.
No exceptions.

---

## The Sequence
### 0.1 ALWAYS read the latest files from bot folder and not the cache
### 0.2 ALWAYS read the CHANGELOG.md & BUY_SELL_RULES.md & todo list from bot folder and not the cache
### 0.3 scan through all files once to see the impact of your work - files in bot folder.
### 0.4 /Users/pramod/Documents/bot - is the code repository and we do not use data or model data from there. Linux mint is where app runs(Production)
### 1. Make the change - validate and update BUY_SELL_RULES.md for any new buy or sell rules
- Discuss with user first (standing rule — never touch code without discussing)
- Edit simplebot.py or bot_server.py as needed
- Update BOT_VERSION constant in simplebot.py
- Update version line in the master docstring at top of simplebot.py
- All changes will be done in bot folder
- Make sure changes are in bot folder. If simplebot.py is modified then update the comments and also update version.

### 2. Add test cases
- For every new behaviour, add at least one test that proves it works
- For every bug fix, add a regression test that would have caught the bug
- For every blocked path (guard, gate, veto), add one test that it blocks and one that it passes
- Place tests in the most appropriate existing file, or create a new one if it's a new major feature
- Test file naming: `tests/test_<feature>.py`

### 3. Run all tests - you can run it urself.
```bash
cd /Users/pramod/Documents/bot
python3 tests/run_tests.py
```
- This wrapper runs all 25 test files in one shot and prints a pass/fail summary
- For verbose output (see each test name): `python3 tests/run_tests.py -v`
- For a single file: `python3 -m pytest tests/test_dca_ladder.py -v`
- All tests must pass before deployment
- If any test fails — fix the code OR fix the test (with discussion if the test is locked)
- NEVER skip or comment out a failing test

### 4. Fix as needed
- If tests reveal a bug in the new code, fix the code
- If tests reveal the new code breaks something old, fix that too
- Re-run full test suite after every fix

### 5. Update CHANGELOG.md
- Add a new entry at the top under the new version number
- Include: date, files changed, bullet point for every change with WHY not just WHAT
- Note any bugs fixed and what the root cause was

### 6. Zip simplebot.py with version name
```bash
cd /Users/pramod/Documents/bot
zip simplebot_v{VERSION}.zip simplebot.py
# Example: zip simplebot_v4.3.9.zip simplebot.py
```
- Keep the zip in the bot folder as a restore point
- Do NOT zip bot_server.py (it has no version number and changes independently)

### 7. Deploy to Mac
- Send simplebot.py via device bridge
- Send bot_server.py via device bridge (if changed)
- Confirm both written successfully

#### 8. Write changes to bot folder in mac laptop. Recheck if changes are there in mac.
---

### Code
All code is pushed to bot folder
From mac where we have bot folder we deploy manually to mint-linux box

## Test Coverage Rules

Every requirement must have a test. Current gaps that need tests written:

| Requirement | Test needed | Priority |
|---|---|---|
| score_buy gate (v4.3.9) | ML=BUY but score<50 → blocked; score≥50 → allowed | HIGH |
| Fee guard (v4.3.8) | 0.15% gain blocked; 0.21% passes; exactly 0.2% blocked | HIGH |
| sig_hold_exit | score_hold<45 → sell; ≥45 → hold | HIGH |
| hold_model integration | prob<0.40 → SELL; prob≥0.40 → HOLD | MEDIUM |
| Trade ID on buy | trade_id generated and present in position dict | MEDIUM |
| total_all_losses | losses tracked in record_profit(); persist file updated | MEDIUM |
| total_fees_paid | fees accumulate correctly | MEDIUM |
| Auth error cooldown | 401 → buys blocked 30min | LOW |
| log_id on decisions | every log_decision_data() call writes log_id | LOW |

---

## Version Numbering

Format: `MAJOR.MINOR.PATCH`

- MAJOR: never changes (stays 4)
- MINOR: new feature or significant behaviour change (3 → 4 → 5...)
- PATCH: bug fix, tweak, or small addition (3.8 → 3.9 → 3.10...)

---

## Locked Files (never touch without explicit discussion)

- `tests/test_signals.py` — 75 tests, signal engine source of truth
- Any test marked with `# LOCKED SCENARIO` comment

---

## Quick Reference — Test Commands

```bash
# Run all tests (preferred — uses wrapper, shows summary)
python3 tests/run_tests.py

# Run all tests raw via pytest
python3 -m pytest tests/ -v

# Run one file
python3 -m pytest tests/test_strategy.py -v

# Run one specific test
python3 -m pytest tests/test_strategy.py::TestSellSignals::test_never_sell_at_loss_any_token -v

# Run with output (see print statements)
python3 -m pytest tests/ -v -s

# Count tests
python3 -m pytest tests/ --collect-only -q | tail -5
```
