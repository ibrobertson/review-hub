@tool
extends EditorPlugin

const AUTOLOAD_NAME := "ClaudeKit"


func _enable_plugin() -> void:
	add_autoload_singleton(AUTOLOAD_NAME, "res://addons/claude_kit/claude_kit.gd")


func _disable_plugin() -> void:
	remove_autoload_singleton(AUTOLOAD_NAME)
