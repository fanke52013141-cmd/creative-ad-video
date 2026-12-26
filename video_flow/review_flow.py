"""Isolated, evidence-led multi-role review packets for a reviewed script.

This module deliberately does not generate a creative judgement.  It prepares
small, fresh-context packets for independent reviewers and mechanically blocks
the story gate when their evidence calls for a revision.  The coordinator can
then route the bounded repair back through the existing ``story`` stage.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from .contracts import FlowError, require, substantive, text
from .storage import digest, inside, read, transaction, write


SCHEMA_VERSION = "1.0"
ROLES = {
    "audience": {
        "label": "Audience Blind Reviewer",
        "criteria": ("comprehension", "attention", "emotional_connection"),
        # Deliberately omit the brief.  This is the guard against an evaluator
        # filling gaps with information that an audience does not have.
        "input_names": ("story",),
        "required_observations": (
            "story_summary", "main_character_goal", "product_or_theme",
            "memorable_element", "unclear_moments", "attention_risk",
        ),
    },
    "script_doctor": {
        "label": "Script Doctor",
        "criteria": ("causality", "character_motivation", "narrative_efficiency"),
        "input_names": ("story", "route"),
        "required_observations": (),
    },
    "strategy": {
        "label": "Advertising Strategy Reviewer",
        "criteria": ("attention", "branding", "connection", "direction"),
        "input_names": ("story", "brief", "facts"),
        "required_observations": (),
    },
    "director": {
        "label": "Director Feasibility Reviewer",
        "criteria": ("visualization", "executability", "timing"),
        "input_names": ("story", "production_constraints"),
        "required_observations": (),
    },
}


def _digest(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def _story_ids(story: dict) -> list[str]:
    require(isinstance(story, dict) and isinstance(story.get("items"), list) and story["items"],
            "story must contain nonempty items")
    ids = [item.get("id") for item in story["items"] if isinstance(item, dict)]
    require(len(ids) == len(story["items"]) and all(text(item) for item in ids)
            and len(ids) == len(set(ids)), "story items need unique nonempty ids")
    return ids


def _production_constraints(brief: dict) -> dict:
    return {
        key: brief[key] for key in ("duration_seconds", "distribution", "constraints")
        if key in brief
    }


def _is_advertising(brief: dict | None, route: dict | None) -> bool:
    """Strategy review is meaningful only for paid/brand communication work."""
    if (brief or {}).get("goal") in {"brand", "conversion"}:
        return True
    return (route or {}).get("id") in {"script-ad", "advertising"}


def _blind_story(story: dict) -> dict:
    """Retain audience-visible writing while dropping author-only planning notes."""
    visible = ("id", "location", "time", "characters", "action", "dialogue", "narration", "duration_ms", "duration_seconds")
    return {
        key: value for key, value in story.items() if key != "items"
    } | {
        "items": [{key: deepcopy(item[key]) for key in visible if key in item}
                  for item in story["items"]]
    }


def _inputs_for(role: str, story: dict, brief: dict | None, route: dict | None) -> dict:
    spec = ROLES[role]
    source = {
        "story": _blind_story(story) if role == "audience" else story,
        "brief": brief or {},
        "route": route or {},
        "facts": list((brief or {}).get("facts", [])),
        "production_constraints": _production_constraints(brief or {}),
    }
    if role == "audience":
        keys = {"id","action","dialogue","dialogues","voiceover","narration","duration_seconds","duration_ms","sound","visual"}
        source["story"] = {"items": [{k: v for k, v in row.items() if k in keys} for row in story["items"]]}
    return {name: source[name] for name in spec["input_names"]}


def build_review_plan(story: dict, *, brief: dict | None = None,
                      route: dict | None = None) -> dict:
    """Create four fresh-context reviewer packets with only necessary inputs."""
    _story_ids(story)
    story_hash = _digest(story)
    selected_roles = [role for role in ROLES if role != "strategy" or _is_advertising(brief, route)]
    packets = []
    for role in selected_roles:
        spec = ROLES[role]
        if role == "strategy" and brief and brief.get("goal") not in {"brand", "conversion"}:
            continue
        inputs = _inputs_for(role, story, brief, route)
        packets.append({
            "schema_version": SCHEMA_VERSION,
            "type": "script_review_packet",
            "review_id": f"SCRIPT-{role.upper()}",
            "role": role,
            "role_label": spec["label"],
            "context_mode": "fresh",
            "target_sha256": story_hash,
            "inputs": inputs,
            "review_criteria": list(spec["criteria"]),
            "required_observations": list(spec["required_observations"]),
            "output_contract": {
                "type": "script_role_review",
                "role": role,
                "target_sha256": story_hash,
                "coverage": _story_ids(story),
                "criteria": [
                    {"name": name, "score": "0..4", "evidence": "specific scene evidence"}
                    for name in spec["criteria"]
                ],
                "findings": [{
                    "location": "scene id or global", "severity": "P0|P1|P2",
                    "observation": "what is present or missing", "evidence": "specific script evidence",
                    "repair_goal": "bounded result", "acceptance": "observable pass condition",
                }],
            },
        })
    return {
        "schema_version": SCHEMA_VERSION,
        "type": "script_review_plan",
        "target_sha256": story_hash,
        "roles": selected_roles,
        "packets": packets,
    }


def _validate_criterion(row: dict, expected: set[str]) -> None:
    require(isinstance(row, dict) and row.get("name") in expected,
            "unknown review criterion")
    require(type(row.get("score")) is int and 0 <= row["score"] <= 4,
            "review criterion score must be an integer from 0 to 4")
    require(substantive(row.get("evidence")), "review criterion needs specific evidence")


def validate_role_review(review: dict, packet: dict) -> None:
    """Validate one independent role result against its exact packet contract."""
    require(packet.get("type") == "script_review_packet", "invalid script review packet")
    role = packet.get("role")
    require(role in ROLES, "unknown script reviewer role")
    require(isinstance(review, dict) and review.get("type") == "script_role_review",
            "expected script_role_review")
    require(review.get("role") == role, "review role does not match packet")
    require(review.get("target_sha256") == packet.get("target_sha256"),
            "review target hash mismatch")
    require(text(review.get("reviewer_id")), "reviewer_id is required")
    expected_coverage = [row["id"] for row in packet["inputs"]["story"]["items"]]
    coverage = review.get("coverage")
    require(isinstance(coverage, list) and len(coverage) == len(set(coverage))
            and set(coverage) == set(expected_coverage), "review must cover every story scene exactly once")
    require(review.get("verdict") in {"pass", "revise"}, "review verdict must be pass or revise")
    criteria = review.get("criteria")
    expected = set(packet["review_criteria"])
    require(isinstance(criteria, list) and len(criteria) == len(expected),
            "review must provide every required criterion")
    for criterion in criteria:
        _validate_criterion(criterion, expected)
    require({criterion["name"] for criterion in criteria} == expected,
            "review criteria must match the packet")
    findings = review.get("findings")
    require(isinstance(findings, list), "review findings must be an array")
    for finding in findings:
        require(isinstance(finding, dict) and finding.get("severity") in {"P0", "P1", "P2"},
                "finding needs a valid severity")
        for field in ("location", "observation", "evidence", "repair_goal", "acceptance"):
            require(substantive(finding.get(field)), f"finding needs substantive {field}")
    if role == "audience":
        observations = review.get("audience_observations")
        require(isinstance(observations, dict), "audience review needs audience_observations")
        required = set(ROLES[role]["required_observations"])
        require(set(observations) == required, "audience observations must match the blind-review contract")
        require(all(substantive(observations[key]) or observations[key] == [] for key in required),
                "audience observations cannot use placeholders")
    blocking = any(finding["severity"] in {"P0", "P1"} for finding in findings)
    under_score = any(criterion["score"] < 3 for criterion in criteria)
    if review["verdict"] == "pass":
        require(not blocking and not under_score, "pass cannot include blocking findings or scores below 3")


def aggregate_reviews(plan: dict, reviews: list[dict]) -> dict:
    """Return a deterministic gate and a directly usable bounded repair brief."""
    require(plan.get("type") == "script_review_plan", "invalid script review plan")
    packets = {packet["role"]: packet for packet in plan.get("packets", [])}
    expected_roles = set(plan.get("roles", []))
    require(expected_roles and set(packets) == expected_roles and expected_roles <= set(ROLES),
            "review plan must include every selected role")
    require(isinstance(reviews, list) and len(reviews) == len(expected_roles),
            "one completed review is required for every role")
    by_role = {review.get("role"): review for review in reviews if isinstance(review, dict)}
    require(set(by_role) == expected_roles, "reviews must cover every selected role exactly once")
    reviewer_ids = []
    all_findings = []
    for role, review in by_role.items():
        validate_role_review(review, packets[role])
        reviewer_ids.append(review["reviewer_id"])
        all_findings.extend(dict(finding, role=role) for finding in review["findings"])
    require(len(reviewer_ids) == len(set(reviewer_ids)),
            "each review role requires an independent reviewer_id")
    blocking = [finding for finding in all_findings if finding["severity"] in {"P0", "P1"}]
    under_score = [
        {"role": role, "criterion": row["name"], "score": row["score"]}
        for role, review in by_role.items() for row in review["criteria"] if row["score"] < 3
    ]
    passed = not blocking and not under_score and all(review["verdict"] == "pass" for review in by_role.values())
    return {
        "schema_version": SCHEMA_VERSION,
        "type": "script_review_bundle",
        "target_sha256": plan["target_sha256"],
        "verdict": "pass" if passed else "revise",
        "gate": {
            "status": "pass" if passed else "blocked",
            "reopen_stage": None if passed else "story",
            "reason": "all independent role reviews passed" if passed else "script requires bounded revision",
        },
        "role_reviews": by_role,
        "findings": all_findings,
        "blocking_findings": blocking,
        "underperforming_criteria": under_score,
        "repair_brief": [] if passed else [
            {key: finding[key] for key in ("role", "location", "severity", "observation", "evidence", "repair_goal", "acceptance")}
            for finding in blocking
        ],
    }


def _main() -> None:
    parser = argparse.ArgumentParser(prog="python -m video_flow.review_flow")
    commands = parser.add_subparsers(dest="command", required=True)
    plan_cmd = commands.add_parser("plan", help="write isolated four-role script-review packets")
    plan_cmd.add_argument("--story", required=True)
    plan_cmd.add_argument("--brief")
    plan_cmd.add_argument("--route")
    plan_cmd.add_argument("--out", required=True)
    aggregate_cmd = commands.add_parser("aggregate", help="validate role reviews and calculate the story gate")
    aggregate_cmd.add_argument("--plan", required=True)
    aggregate_cmd.add_argument("--review", action="append", required=True,
                               help="ROLE=JSON_FILE; repeat once for each role")
    aggregate_cmd.add_argument("--out", required=True)
    args = parser.parse_args()
    try:
        if args.command == "plan":
            plan = build_review_plan(read(args.story), brief=read(args.brief) if args.brief else None,
                                     route=read(args.route) if args.route else None)
            output = Path(args.out)
            output.mkdir(parents=True, exist_ok=True)
            write(output / "review-plan.json", plan)
            for packet in plan["packets"]:
                write(output / f"{packet['role']}.packet.json", packet)
            result = {"status": "ok", "plan": str(output / "review-plan.json"),
                      "packets": [str(output / f"{packet['role']}.packet.json") for packet in plan["packets"]]}
        else:
            assigned = {}
            for binding in args.review:
                require("=" in binding, "--review must use ROLE=JSON_FILE")
                role, path = binding.split("=", 1)
                require(role in ROLES and role not in assigned and text(path), "invalid or duplicate review role")
                assigned[role] = read(path)
            result = aggregate_reviews(read(args.plan), list(assigned.values()))
            write(args.out, result)
            result = {"status": "ok", "bundle": str(Path(args.out)), "verdict": result["verdict"], "gate": result["gate"]}
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (FlowError, OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"status": "blocked", "reason": str(exc)}, ensure_ascii=False))
        raise SystemExit(1)


if __name__ == "__main__":
    _main()
