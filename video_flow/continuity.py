"""Small, verified handoffs between adjacent visual production groups.

The production state is intentionally not handed wholesale to a fresh worker.
This module projects only the prior approved board, its ending state, and the
current opening state.  It is called by the coordinator after the normal task
packet has already been sliced.
"""
from __future__ import annotations

from pathlib import Path

from .creative import board_groups
from .contracts import require
from .storage import digest, inside


_COMPLETE = {"done", "accepted"}


def _board_index(plan):
    return {board["board_id"]: board for board in plan.get("boards", [])}


def _shot_index(plan, storyboard):
    shots = {shot["id"]: shot for shot in storyboard.get("items", [])}
    spans = {
        span["span_id"]: span
        for segment in plan.get("segments", [])
        for span in segment.get("source_spans", [])
    }
    return shots, spans


def _board_shot(board, shots, spans):
    panel = board["panels"][0]
    return shots[spans[panel["span_id"]]["shot_id"]]


def _summary(previous, current):
    """Return readable, deliberately small action and spatial handoff facts."""
    return {
        "previous_board_id": previous["board_id"],
        "previous_shot_id": previous["shot"]["id"],
        "previous_end_state": previous["shot"].get("end_state", ""),
        "current_board_id": current["board_id"],
        "current_shot_id": current["shot"]["id"],
        "current_start_state": current["shot"].get("start_state", ""),
        "scene_id": current["shot"].get("scene_id", ""),
        "carry": {
            key: current["shot"][key]
            for key in ("axis", "lighting", "camera_position")
            if current["shot"].get(key)
        },
    }


def _approved_reference(run, state, board_id):
    """Return a board result only when its bytes are still verified on disk."""
    stage = state.get("stages", {}).get("board_media", {})
    cell = stage.get("item_states", {}).get(board_id, {})
    result = stage.get("results", {}).get(board_id)
    if cell.get("status") not in _COMPLETE or not result or not result.get("file"):
        return None
    path = inside(run, result["file"], True)
    require(digest(path) == result["sha256"], "previous board image changed")
    return {
        "reference_key": board_id,
        "canonical_name": result.get("canonical_name", board_id),
        "file": result["file"],
        "absolute_path": str(path),
        "sha256": result["sha256"],
        "asset_kind": "board",
        "role": "上一镜首帧，仅参考身份与空间，动作按结束状态承接",
        "media_revision": result.get("revision", 1),
    }


def _image_limit(packet):
    config = packet.get("production", {})
    production = config.get("production", {})
    selected = production.get("selected_mode")
    return config.get("platform", {}).get("modes", {}).get(selected, {}).get("max_images")


def _bind_reference(packet, reference):
    """Add a previous image only if it fits the selected model's image limit."""
    fanout = packet.setdefault("fanout", {})
    references = fanout.setdefault("references", [])
    if any(row.get("reference_key") == reference["reference_key"] for row in references):
        return True
    maximum = _image_limit(packet)
    if maximum is not None and len(references) >= maximum:
        return False
    bound = dict(reference, planned_slot=len(references) + 1)
    references.append(bound)
    fanout.setdefault("reference_images", []).append({
        key: bound[key] for key in ("reference_key", "canonical_name", "asset_kind", "role", "file", "absolute_path", "sha256")
    })
    return True


def _group_predecessor(plan, storyboard, board_id):
    """Find the previous batch only when it belongs to the same scene."""
    groups = board_groups(plan, storyboard)
    boards = _board_index(plan)
    shots, spans = _shot_index(plan, storyboard)
    for index, group in enumerate(groups):
        if board_id not in group:
            continue
        current_board = boards[board_id]
        current = {"board_id": board_id, "shot": _board_shot(current_board, shots, spans)}
        if index == 0:
            return current, None
        previous_id = groups[index - 1][-1]
        previous_board = boards[previous_id]
        previous = {"board_id": previous_id, "shot": _board_shot(previous_board, shots, spans)}
        if previous["shot"].get("scene_id") != current["shot"].get("scene_id"):
            return current, None
        return current, previous
    return None, None


def _previous_segment(plan, storyboard, video_id):
    segments = plan.get("segments", [])
    shots, _ = _shot_index(plan, storyboard)
    index = next((i for i, segment in enumerate(segments) if segment.get("video_id") == video_id), None)
    if index in (None, 0):
        return None
    current, previous = segments[index], segments[index - 1]
    current_shot = shots[current["source_spans"][0]["shot_id"]]
    previous_shot = shots[previous["source_spans"][-1]["shot_id"]]
    if current_shot.get("scene_id") != previous_shot.get("scene_id"):
        return None
    return {
        "previous_video_id": previous["video_id"],
        "previous_shot_id": previous_shot["id"],
        "previous_end_state": previous.get("continuity_out", {}).get("state") or previous_shot.get("end_state", ""),
        "current_video_id": current["video_id"],
        "current_shot_id": current_shot["id"],
        "current_start_state": current.get("continuity_in", {}).get("state") or current_shot.get("start_state", ""),
        "scene_id": current_shot.get("scene_id", ""),
    }


def attach(run, state, packet, artifacts):
    """Attach the smallest approved continuity handoff to a fresh task packet.

    Calls are intentionally harmless for non-production packets and for the
    first group in a scene.  A missing or in-flight predecessor becomes a
    text-only handoff, never an unverified image upload.
    """
    if packet.get("stage") not in {"board_media", "video_prompts"}:
        return packet
    plan = artifacts.get("production_plan", {})
    storyboard = artifacts.get("storyboard", {})
    if not plan.get("boards") or not storyboard.get("items"):
        return packet

    run = Path(run)
    context = None
    if packet["stage"] == "board_media":
        board_id = packet.get("fanout", {}).get("item")
        current, previous = _group_predecessor(plan, storyboard, board_id)
        if not current or not previous:
            return packet
        context = _summary(previous, current)
        reference = _approved_reference(run, state, previous["board_id"])
        context["previous_image_bound"] = bool(reference and _bind_reference(packet, reference))
        if reference and not context["previous_image_bound"]:
            context["previous_image_omitted_reason"] = "selected platform reference-image limit reached"
    else:
        video_id = packet.get("fanout", {}).get("video_id")
        context = _previous_segment(plan, storyboard, video_id)
        if not context:
            return packet

    # Keep this a purpose-built input rather than exposing an unrelated
    # aggregate artifact or conversation history to the worker.
    packet.setdefault("inputs", {})["continuity"] = context
    packet.setdefault("fanout", {})["continuity"] = context
    return packet
