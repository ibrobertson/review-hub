# run_tests.gd (from the game dev kit, skills/test-writing)
extends SceneTree
# godot --headless --path . --script res://test/run_tests.gd
# or, from the machine where Claude runs:
#   <kit>/tools/remote_godot.sh test res://test/run_tests.gd
#
# Loads every res://test/unit/test_*.gd (extends RefCounted), calls each
# method named test_* and expects a String back: "" = pass, else the
# failure message. Methods named known_bug_* are run the same way but
# reported as KNOWN-BUG lines, with their failure message, and not counted
# as failures (a recorded, reproducible bug that someone else owns the fix
# for); one that starts passing is reported so it gets renamed to test_*.
#
# A known_bug_* test must show it got as far as the measurement it was
# written for: it calls set_meta("measured", true) once it has measured
# everything its rule needs (after its setup checks, before it decides
# and returns). One that returns without that mark, failing or passing,
# is KNOWN-BUG-INCOMPLETE and counts as a failure: it returned early (a
# setup problem, a precondition) and its message is not the bug's
# measurement, so the recorded bug could be hiding something else.
#
# Tests run from _initialize(), so the tree is live: root is in it, the
# project's autoloads are there, and a test may `await` frames (making it
# a coroutine; the runner awaits it). A test that needs the scene gets the
# tree with `Engine.get_main_loop() as SceneTree`, adds its scene under
# `root`, awaits `process_frame` / `physics_frame` as needed, and frees
# what it added before it returns.
#
# Ends with exactly one verdict line: TESTS: PASS|FAIL (...).
# Zero tests found is a FAIL, not a PASS: an empty run proves nothing.
# A test that doesn't return a String (a runtime error inside it returns
# null) or a file that doesn't load counts as a failure instead of
# hanging or killing the run without a verdict. Any engine or script
# error logged while a file loads or a test runs (caught with a Logger)
# also fails it: a GDScript runtime error only aborts the innermost
# function, so the test itself could otherwise carry on and return "".
# A runner that never quits (a test awaiting a signal that never comes)
# is stopped by remote_godot.sh / godot_check.py test after a timeout.

const UNIT_DIR := "res://test/unit/"
## Frames to let pass after a coroutine test, so errors from what it freed
## or deferred are charged to it and not to the next test.
const SETTLE_FRAMES := 2
## Meta a known_bug_* test sets on itself (set_meta("measured", true)) once
## it has taken its measurement; reset before each test.
const MEASURED := &"measured"


class ErrorCounter extends Logger:
	var count := 0
	var first := ""

	func _log_error(_function: String, file: String, line: int, code: String, rationale: String, _editor_notify: bool, _error_type: int, _script_backtraces: Array[ScriptBacktrace]) -> void:
		count += 1
		if first == "":
			first = "%s (%s:%d)" % [rationale if rationale != "" else code, file, line]

	func take() -> String:
		var msg := "" if count == 0 else "%d engine error(s), first: %s" % [count, first]
		count = 0
		first = ""
		return msg


func _initialize() -> void:
	var errors := ErrorCounter.new()
	OS.add_logger(errors)
	var code: int = await _run_all(errors)
	OS.remove_logger(errors)
	quit(code)


func _run_all(errors: ErrorCounter) -> int:
	var failed := 0
	var passed := 0
	var known := 0
	var incomplete := 0
	var dir := DirAccess.open(UNIT_DIR)
	if dir == null:
		print("TESTS: FAIL (0 passed, 0 failed; no test/unit folder)")
		return 1
	var files: Array = Array(dir.get_files())
	files.sort()
	for f: String in files:
		if not (f.begins_with("test_") and f.ends_with(".gd")):
			continue
		errors.take()
		var script: Script = load(UNIT_DIR + f) as Script
		var load_err := errors.take()
		if script == null or not script.can_instantiate() or load_err != "":
			failed += 1
			print("FAIL %s: script did not load: %s" % [f, load_err if load_err != "" else "parse error?"])
			continue
		var t: Object = script.new()
		var names: Array[String] = []
		for m in t.get_method_list():
			var n := String(m.name)
			if (n.begins_with("test_") or n.begins_with("known_bug_")) and not names.has(n):
				names.append(n)
		names.sort()
		for n in names:
			errors.take()
			t.set_meta(MEASURED, false)
			var result: Variant = await _call_test(t, n)
			var j: Array = judge(n, result, errors.take(), bool(t.get_meta(MEASURED, false)))
			match j[0]:
				"pass":
					passed += 1
				"fail":
					failed += 1
					print("FAIL %s.%s: %s" % [f, n, j[1]])
				"known":
					known += 1
					print("KNOWN-BUG %s.%s: %s" % [f, n, j[1]])
				"known_fixed":
					known += 1
					print("KNOWN-BUG FIXED %s.%s: passes now; rename it test_*" % [f, n])
				"known_incomplete":
					failed += 1
					incomplete += 1
					print("KNOWN-BUG-INCOMPLETE %s.%s: returned before its measurement (no set_meta(\"measured\", true)): %s" % [f, n, j[1]])
			if t is Object and is_instance_valid(t) and t.has_meta(MEASURED):
				t.remove_meta(MEASURED)
		if t is Node:
			t.free()
	var verdict := "PASS" if failed == 0 and passed > 0 else "FAIL"
	var extra := "" if known == 0 else ", %d known bug(s)" % known
	if incomplete > 0:
		extra += ", %d incomplete known bug(s) among the failed" % incomplete
	if passed == 0 and failed == 0:
		extra += "; no tests found"
	print("TESTS: %s (%d passed, %d failed%s)" % [verdict, passed, failed, extra])
	return 0 if verdict == "PASS" else 1


## Sorts one test's outcome: [kind, message], kind one of "pass", "fail",
## "known", "known_fixed", "known_incomplete". `result` is what the test
## returned, `err_msg` the engine errors logged while it ran ("" if none),
## `measured` whether a known_bug_* test set its "measured" mark. Static so
## test/unit can check the rules without a second runner.
static func judge(n: String, result: Variant, err_msg: String, measured: bool) -> Array:
	var ok: bool = typeof(result) == TYPE_STRING and String(result) == "" and err_msg == ""
	var msg: String = String(result) if typeof(result) == TYPE_STRING else "returned %s, not a String" % type_string(typeof(result))
	if err_msg != "":
		msg = err_msg if msg == "" else msg + "; " + err_msg
	if not n.begins_with("known_bug_"):
		return ["pass", ""] if ok else ["fail", msg]
	if not measured:
		return ["known_incomplete", msg if msg != "" else "returned \"\" (would read as fixed)"]
	return ["known_fixed", ""] if ok else ["known", msg]


## Calls one test; a test that awaits (a coroutine) hands back its function
## state, which is awaited here, then a few frames settle.
func _call_test(t: Object, n: String) -> Variant:
	var result: Variant = t.call(n)
	if result is Object and is_instance_valid(result) and (result as Object).get_class() == "GDScriptFunctionState":
		result = await result
		for i in SETTLE_FRAMES:
			await process_frame
	return result
