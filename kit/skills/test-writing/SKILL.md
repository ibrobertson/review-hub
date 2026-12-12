---
name: test-writing
description: Write headless Godot tests and scripted test scenes that log JSON state - unit tests for pure logic, scenario scenes for behaviour, run through remote_godot.sh. Use when adding a feature, fixing a bug (regression test), or checking design outcomes as QA.
---

# Tests

The game's tests live in `res://test/`. No framework required: a runner
script that extends `SceneTree`, plus scenario scenes.

## Layout

```
test/run_tests.gd        runner: loads every test/unit/test_*.gd, calls test_* methods, prints a verdict
test/unit/test_<area>.gd pure-logic tests (extends RefCounted)
test/scenarios/<name>.tscn + .gd   scripted situations that log JSON lines and quit
```

## The runner (`apply-kit` copies `templates/test/run_tests.gd`)

`extends SceneTree`; run with `godot --headless --path . --script
res://test/run_tests.gd`. It loads every `test/unit/test_*.gd` (extends
RefCounted) and calls each method named `test_*`. Each test returns `""` on
pass or a failure message.

- **Hardened:** any engine or script error logged while a file loads or a
  test runs fails that test (an `OS.add_logger` Logger catches it: a GDScript
  runtime error only aborts the innermost function, so the test could
  otherwise return `""`). A test that returns something other than a String
  fails. **Zero tests found is FAIL**, not PASS.
- **`known_bug_*` methods** run the same way, print `KNOWN-BUG ...: <msg>`
  with their failure message, and don't count as failures: a recorded,
  reproducible bug someone else owns. Each one must call
  `set_meta("measured", true)` once it has taken every measurement its rule
  needs (after setup/precondition checks, before deciding and returning) and
  report all measured failures rather than stopping at the first. A
  `known_bug_*` that returns without that mark — whether it returned a
  message or `""` — is reported as `KNOWN-BUG-INCOMPLETE ...` and counts as
  a failure, so an early setup return can't hide the bug it was written to
  measure. One that reaches its mark and returns `""` prints
  `KNOWN-BUG FIXED ...: rename it test_*`.
- **Live tree:** tests run from `_initialize()`, so `root` is in the tree and
  the autoloads exist. A test may `await` (it becomes a coroutine; the runner
  awaits it, then lets 2 frames settle so errors from what it freed are
  charged to it). A scene test:

```gdscript
func test_overlay_toggles() -> String:
	var tree := Engine.get_main_loop() as SceneTree
	var scene: Node = (load("res://scenes/main.tscn") as PackedScene).instantiate()
	tree.root.add_child(scene)
	for i in 5:
		await tree.process_frame
	var err := _check(scene)          # "" or a message
	tree.root.remove_child(scene)
	scene.free()                       # always clean up what you added
	return err
```

Ends with one line: `TESTS: PASS|FAIL (N passed, M failed[, K known bug(s)][, J incomplete known bug(s) among the failed])`.
Keep tests deterministic: seed RNGs, fixed delta, no wall-clock time. A test
that writes user data (saves, bug notes) deletes it afterwards.

Run: `<kit>/tools/remote_godot.sh test res://test/run_tests.gd`; paste the
`TESTS:` line. It imports first when the engine machine's copy has no class
cache or lacks a `class_name` (a fresh worktree needs no `run` first), and
stops a runner still going after `GODOT_TEST_TIMEOUT` seconds (default 300)
with `TESTS: UNVERIFIED (...)`, exit 2: a test awaiting a signal that never
comes. Exit codes 0 PASS, 1 FAIL, 2 UNVERIFIED. Locally (Godot on this
machine): `python <kit>/tools/godot_check.py --project . test res://test/run_tests.gd`.

## Scenario scenes

For behaviour (drift follows flow, strike happens on a matched fly): build
the situation directly in `_ready()` (spawn the fly at a known point, set the
hatch, skip the menus), step a fixed number of physics frames, print state as
one JSON line per sample, then `get_tree().quit()`. Run with
`remote_godot.sh run --scene res://test/scenarios/<name>.tscn --frames N` and
check the logged numbers against the design's rule. Add a screenshot when the
rule is about what the player sees.

## What to test

- Every bug fix: a test that fails before and passes after.
- Every design rule with a number: a scenario or unit test checking it.
- Assert **why** an event happened, not only that an event occurred: give
  scripted rigs a helper such as `event_where(name, key, value)` (matching
  both event name and reason/class field) so a bare "event happened" check
  can't pass on the wrong reason and hide a bug.
- Not: engine behaviour, exact visuals (use screenshots and review).
