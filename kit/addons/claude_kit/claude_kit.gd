extends Node
## ClaudeKit autoload: in-game bug notes and command-line screenshots.
##
## Bug notes: press F9 in a running game. The game pauses; click the thing
## that's wrong; type a comment; press Enter. The note is saved under
## user://bug_notes/<id>/ with the last ~30 s of frames, the camera, recent
## inputs, the clicked world point and node, and any game state reported by
## state_providers. The id is copied to the clipboard; give it to Claude.
##
## Screenshots: run the game with user args after `--`:
##   godot --path . -- --capture=C:/tmp/shot.png --capture-after=3
## Optional: --capture-count=4 --capture-interval=1.0 (files get _0, _1, ...)
## The game quits after the last capture. Needs a real window (not --headless).
##
## Game code can add state to every note:
##   ClaudeKit.state_providers["fish"] = func(): return fish_population.debug_summary()

const NOTE_KEY := KEY_F9
const NOTES_DIR := "user://bug_notes"

## Seconds of history kept for notes.
var buffer_seconds := 30.0
## Seconds between buffered frames.
var frame_interval := 0.5
## Width buffered frames are scaled to (keeps memory small).
var frame_width := 480
## Name -> Callable returning JSON-friendly data (or anything; it's stringified).
var state_providers := {}

var _frames: Array[Dictionary] = []   # {t, image, cam_pos}
var _inputs: Array[Dictionary] = []   # {t, text}
var _next_frame_t := 0.0

enum Mode { IDLE, PICKING, TYPING }
var _mode := Mode.IDLE
var _was_paused := false
var _prev_mouse_mode := Input.MOUSE_MODE_VISIBLE
var _shot: Image
var _click := {}

var _layer: CanvasLayer
var _label: Label
var _edit: LineEdit


func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	_build_ui()
	_handle_capture_args()


func _now() -> float:
	return Time.get_ticks_msec() / 1000.0


# ---------------------------------------------------------------- buffering

func _process(_delta: float) -> void:
	if _mode != Mode.IDLE or get_tree().paused:
		return
	var t := _now()
	if t >= _next_frame_t:
		_next_frame_t = t + frame_interval
		_buffer_frame(t)


func _buffer_frame(t: float) -> void:
	var img := _grab_viewport()
	if img == null:
		return
	if img.get_width() > frame_width:
		var h := int(img.get_height() * float(frame_width) / img.get_width())
		img.resize(frame_width, h, Image.INTERPOLATE_BILINEAR)
	_frames.append({"t": t, "image": img, "cam_pos": _cam_pos()})
	while not _frames.is_empty() and t - _frames[0].t > buffer_seconds:
		_frames.pop_front()


func _grab_viewport() -> Image:
	if DisplayServer.get_name() == "headless":
		return null
	var tex := get_viewport().get_texture()
	if tex == null:
		return null
	var img := tex.get_image()
	if img == null or img.is_empty():
		return null
	return img


func _cam_pos() -> Variant:
	var c3 := get_viewport().get_camera_3d()
	if c3:
		return _v(c3.global_position)
	var c2 := get_viewport().get_camera_2d()
	if c2:
		return _v(c2.global_position)
	return null


func _input(event: InputEvent) -> void:
	if event is InputEventKey and event.pressed and not event.echo and event.keycode == NOTE_KEY:
		if _mode == Mode.IDLE:
			_start_note()
		else:
			_cancel_note()
		get_viewport().set_input_as_handled()
		return

	if _mode == Mode.PICKING:
		if event is InputEventMouseButton and event.pressed and event.button_index == MOUSE_BUTTON_LEFT:
			_pick(event.position)
			get_viewport().set_input_as_handled()
		elif event is InputEventKey and event.pressed and event.keycode == KEY_ESCAPE:
			_cancel_note()
			get_viewport().set_input_as_handled()
		elif event is InputEventKey and event.pressed and event.keycode in [KEY_ENTER, KEY_KP_ENTER]:
			_click = {"hit": false, "note": "no point clicked"}
			_begin_typing()
			get_viewport().set_input_as_handled()
		return
	if _mode == Mode.TYPING:
		if event is InputEventKey and event.pressed and event.keycode == KEY_ESCAPE:
			_cancel_note()
			get_viewport().set_input_as_handled()
		return

	# Idle: remember discrete inputs (not mouse motion) for repro.
	if event is InputEventMouseMotion or event is InputEventJoypadMotion:
		return
	if event is InputEventKey and event.echo:
		return
	var t := _now()
	var state := ""
	if event is InputEventKey or event is InputEventMouseButton or event is InputEventJoypadButton:
		state = " down" if event.is_pressed() else " up"
	_inputs.append({"t": t, "text": event.as_text() + state})
	while not _inputs.is_empty() and t - _inputs[0].t > buffer_seconds:
		_inputs.pop_front()


# ---------------------------------------------------------------- note flow

func _start_note() -> void:
	_shot = _grab_viewport()  # last rendered frame, before our UI shows
	_was_paused = get_tree().paused
	_prev_mouse_mode = Input.mouse_mode
	get_tree().paused = true
	Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
	_click = {}
	_mode = Mode.PICKING
	_label.text = "BUG NOTE: click what's wrong (Esc or F9 cancels, Enter without clicking = no point)"
	_edit.visible = false
	_layer.visible = true


func _pick(screen_pos: Vector2) -> void:
	_click = {"screen_pos": _v(screen_pos), "hit": false}
	var cam := get_viewport().get_camera_3d()
	if cam:
		var origin := cam.project_ray_origin(screen_pos)
		var dir := cam.project_ray_normal(screen_pos)
		_click["ray"] = {"origin": _v(origin), "dir": _v(dir)}
		var q := PhysicsRayQueryParameters3D.create(origin, origin + dir * 5000.0)
		q.collide_with_areas = true
		var hit := cam.get_world_3d().direct_space_state.intersect_ray(q)
		if not hit.is_empty():
			_click["hit"] = true
			_click["position"] = _v(hit.position)
			_click["normal"] = _v(hit.normal)
			var col: Object = hit.collider
			if col is Node:
				_click["node_path"] = str((col as Node).get_path())
				_click["node_class"] = col.get_class()
				var owner_node: Node = (col as Node).owner
				if owner_node and owner_node.scene_file_path != "":
					_click["node_scene"] = owner_node.scene_file_path
	else:
		var c2 := get_viewport().get_camera_2d()
		if c2:
			_click["world_pos"] = _v(get_viewport().get_canvas_transform().affine_inverse() * screen_pos)
	_begin_typing()


func _begin_typing() -> void:
	_mode = Mode.TYPING
	_label.text = "BUG NOTE: what's wrong? Enter saves, Esc cancels"
	_edit.text = ""
	_edit.visible = true
	_edit.grab_focus()


func _on_submitted(text: String) -> void:
	if _mode == Mode.PICKING:
		return
	var id := _save_note(text.strip_edges())
	_finish()
	if id != "":
		DisplayServer.clipboard_set(id)
		print("[ClaudeKit] bug note %s saved to %s (id copied to clipboard)"
			% [id, ProjectSettings.globalize_path(NOTES_DIR.path_join(id))])


func _cancel_note() -> void:
	_finish()


func _finish() -> void:
	_mode = Mode.IDLE
	_layer.visible = false
	_edit.release_focus()
	Input.mouse_mode = _prev_mouse_mode
	get_tree().paused = _was_paused
	_shot = null
	_next_frame_t = 0.0


func _save_note(comment: String) -> String:
	var d := Time.get_datetime_dict_from_system()
	var id := "bn-%04d%02d%02d-%02d%02d%02d" % [d.year, d.month, d.day, d.hour, d.minute, d.second]
	var dir := NOTES_DIR.path_join(id)
	if DirAccess.make_dir_recursive_absolute(dir.path_join("frames")) != OK:
		push_error("[ClaudeKit] can't create %s" % dir)
		return ""

	var now := _now()
	var frames_out: Array = []
	for i in _frames.size():
		var f: Dictionary = _frames[i]
		var name := "frames/f_%03d.png" % i
		(f.image as Image).save_png(dir.path_join(name))
		frames_out.append({"file": name, "seconds_before_note": snappedf(now - f.t, 0.01), "camera_position": f.cam_pos})

	if _shot:
		if _click.has("screen_pos"):
			_mark(_shot, Vector2(_click.screen_pos[0], _click.screen_pos[1]))
		_shot.save_png(dir.path_join("screenshot.png"))

	var inputs_out: Array = []
	for e in _inputs:
		inputs_out.append({"seconds_before_note": snappedf(now - e.t, 0.01), "event": e.text})

	var state := {}
	for key in state_providers:
		var c: Callable = state_providers[key]
		if c.is_valid():
			var val: Variant = c.call()
			state[key] = val if _jsonable(val) else var_to_str(val)

	var cam := get_viewport().get_camera_3d()
	var cam_info := {}
	if cam:
		cam_info = {"path": str(cam.get_path()), "position": _v(cam.global_position),
			"rotation_degrees": _v(cam.global_rotation_degrees), "fov": cam.fov,
			"transform": var_to_str(cam.global_transform)}

	var scene := get_tree().current_scene
	var note := {
		"id": id,
		"created": Time.get_datetime_string_from_system(),
		"comment": comment,
		"status": "open",
		"scene": scene.scene_file_path if scene else "",
		"clicked": _click,
		"camera": cam_info,
		"screenshot": "screenshot.png" if _shot else "",
		"frames": frames_out,
		"frame_interval": frame_interval,
		"inputs": inputs_out,
		"state": state,
		"fps": Engine.get_frames_per_second(),
		"engine": Engine.get_version_info().string,
		"window_size": _v(Vector2(get_viewport().get_visible_rect().size)),
	}
	var f := FileAccess.open(dir.path_join("note.json"), FileAccess.WRITE)
	f.store_string(JSON.stringify(note, "  "))
	f.close()

	var idx := FileAccess.open(NOTES_DIR.path_join("index.jsonl"), FileAccess.READ_WRITE)
	if idx == null:
		idx = FileAccess.open(NOTES_DIR.path_join("index.jsonl"), FileAccess.WRITE)
	idx.seek_end()
	idx.store_line(JSON.stringify({"id": id, "created": note.created, "comment": comment, "scene": note.scene}))
	idx.close()
	return id


func _mark(img: Image, p: Vector2) -> void:
	var c := Color(1, 0, 1)
	var x0 := int(p.x)
	var y0 := int(p.y)
	for r in range(-14, 15):
		for w in range(-1, 2):
			_px(img, x0 + r, y0 + w, c)
			_px(img, x0 + w, y0 + r, c)


func _px(img: Image, x: int, y: int, c: Color) -> void:
	if x >= 0 and y >= 0 and x < img.get_width() and y < img.get_height():
		img.set_pixel(x, y, c)


# ---------------------------------------------------------------- capture args

func _handle_capture_args() -> void:
	var args := {}
	for a in OS.get_cmdline_user_args():
		if a.begins_with("--") and "=" in a:
			var kv := a.substr(2).split("=", true, 1)
			args[kv[0]] = kv[1]
	if not args.has("capture"):
		return
	if DisplayServer.get_name() == "headless":
		printerr("[ClaudeKit] --capture needs a rendered window; drop --headless")
		get_tree().quit(2)
		return
	var path: String = args.capture
	var after := float(args.get("capture-after", "3"))
	var count := int(args.get("capture-count", "1"))
	var interval := float(args.get("capture-interval", "1"))
	await get_tree().create_timer(after, true, false, true).timeout
	for i in count:
		await RenderingServer.frame_post_draw
		var img := _grab_viewport()
		var out := path
		if count > 1:
			out = "%s_%d.%s" % [path.get_basename(), i, path.get_extension()]
		if img:
			var err := img.save_png(out)
			print("[ClaudeKit] capture %s -> %s" % [out, error_string(err)])
		else:
			printerr("[ClaudeKit] capture failed: no rendered viewport (headless?)")
		if i < count - 1:
			await get_tree().create_timer(interval, true, false, true).timeout
	get_tree().quit()


# ---------------------------------------------------------------- ui + helpers

func _build_ui() -> void:
	_layer = CanvasLayer.new()
	_layer.layer = 128
	_layer.process_mode = Node.PROCESS_MODE_ALWAYS
	_layer.visible = false
	add_child(_layer)
	var panel := PanelContainer.new()
	panel.set_anchors_and_offsets_preset(Control.PRESET_TOP_WIDE)
	panel.offset_bottom = 72
	_layer.add_child(panel)
	var box := VBoxContainer.new()
	panel.add_child(box)
	_label = Label.new()
	box.add_child(_label)
	_edit = LineEdit.new()
	_edit.placeholder_text = "e.g. fly snaps back toward the rod right after landing"
	_edit.text_submitted.connect(_on_submitted)
	box.add_child(_edit)


func _v(v: Variant) -> Array:
	if v is Vector2:
		return [snappedf(v.x, 0.001), snappedf(v.y, 0.001)]
	if v is Vector3:
		return [snappedf(v.x, 0.001), snappedf(v.y, 0.001), snappedf(v.z, 0.001)]
	return []


func _jsonable(v: Variant) -> bool:
	match typeof(v):
		TYPE_NIL, TYPE_BOOL, TYPE_INT, TYPE_FLOAT, TYPE_STRING, TYPE_STRING_NAME:
			return true
		TYPE_ARRAY:
			for x in v:
				if not _jsonable(x):
					return false
			return true
		TYPE_DICTIONARY:
			for k in v:
				if not _jsonable(v[k]):
					return false
			return true
	return false
