extends Node
## perf_probe.gd (from the game dev kit, skills/perf-check): samples Godot's
## performance monitors after a warm-up and prints one JSON line:
##   PERF {"fps_avg":..,"fps_1pct_low":..,"frame_ms_p95":..,...}
## Use: add as an autoload (Project Settings > Globals) named PerfProbe; it
## stays idle unless the game is started with `-- --perf-probe`
## [--perf-warmup=5] [--perf-seconds=10] [--perf-quit]. Needs a real
## renderer (not --headless).

var _warmup := 5.0
var _seconds := 10.0
var _quit := false
var _active := false
var _t := 0.0
var _frame_ms: PackedFloat32Array = []


func _ready() -> void:
	for arg in OS.get_cmdline_user_args():
		if arg == "--perf-probe":
			_active = true
		elif arg.begins_with("--perf-warmup="):
			_warmup = float(arg.get_slice("=", 1))
		elif arg.begins_with("--perf-seconds="):
			_seconds = float(arg.get_slice("=", 1))
		elif arg == "--perf-quit":
			_quit = true
	set_process(_active)


func _process(delta: float) -> void:
	_t += delta
	if _t < _warmup:
		return
	_frame_ms.append(delta * 1000.0)
	if _t < _warmup + _seconds:
		return
	set_process(false)
	var sorted := _frame_ms.duplicate()
	sorted.sort()
	var n := sorted.size()
	var avg_ms := 0.0
	for v in sorted:
		avg_ms += v
	avg_ms /= max(n, 1)
	var worst := sorted.slice(int(n * 0.99), n)
	var worst_avg := 0.0
	for v in worst:
		worst_avg += v
	worst_avg /= max(worst.size(), 1)
	var r := {
		"fps_avg": snappedf(1000.0 / avg_ms, 0.1),
		"fps_1pct_low": snappedf(1000.0 / worst_avg, 0.1),
		"frame_ms_p95": snappedf(sorted[int(n * 0.95)], 0.01),
		"draw_calls": Performance.get_monitor(Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME),
		"primitives": Performance.get_monitor(Performance.RENDER_TOTAL_PRIMITIVES_IN_FRAME),
		"objects": Performance.get_monitor(Performance.RENDER_TOTAL_OBJECTS_IN_FRAME),
		"vram_mb": snappedf(Performance.get_monitor(Performance.RENDER_VIDEO_MEM_USED) / 1048576.0, 0.1),
		"static_mem_mb": snappedf(Performance.get_monitor(Performance.MEMORY_STATIC) / 1048576.0, 0.1),
		"resolution": "%dx%d" % [get_viewport().get_visible_rect().size.x, get_viewport().get_visible_rect().size.y],
		"frames": n,
	}
	print("PERF ", JSON.stringify(r))
	if _quit:
		get_tree().quit()
