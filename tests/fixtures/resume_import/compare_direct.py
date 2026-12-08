"""Offline exact comparator, fixed before evaluation. No model calls.

Only Unicode whitespace (layout spacing/line wrapping) is ignored. All numbers,
punctuation, symbols, negation, text order and occurrence counts are retained.
Fixed sections may combine adjacent paragraphs losslessly. Experience bodies
remain separate logical points with exact parent/group membership and order.
"""
from __future__ import annotations
import re


def layout(text):
    return re.sub(r"\s+", "", text)


def compare_facts(facts, pending, gold):
    differences = []
    def check(path, actual, expected, normalize=False):
        left = layout(actual) if normalize else actual
        right = layout(expected) if normalize else expected
        if left != right:
            differences.append({"path":path,"actual":actual,"expected":expected})
    for section in ("basic_info","summary","education","certificates"):
        if section == "basic_info":
            actual = "".join(item["label"] + "：" + item["text"] for item in facts.get(section, []))
        else:
            actual = "".join(item["text"] for item in facts.get(section, []))
        check(section, actual, "".join(gold[section + "_verbatim"]), True)
    check("skills", [layout(item["text"]) for item in facts["skills"]], [layout(value) for value in gold["skills_verbatim"]])
    for section, key in (("projects","project_entries"),("work_experiences","work_entries")):
        parents = facts[section]; expected = gold[key]
        check(section + ".count",len(parents),len(expected))
        for index, (parent, entry) in enumerate(zip(parents, expected)):
            at = f"{section}[{index}]"
            check(at+".name",parent["name" if section=="projects" else "company"],entry["name"],True)
            check(at+".role",parent["role" if section=="projects" else "position"],entry["role"],True)
            check(at+".time",parent["time"],entry["time_verbatim"],True)
            # Group identity is its occurrence within this parent, not its title:
            # distinct source groups may legitimately have the same title.
            groups = {group["id"]: occurrence for occurrence, group in enumerate(parent.get("groups",[]))}
            check(at+".groups", [layout(group["title"]) for group in parent.get("groups",[])], [layout(group["heading_verbatim"]) for group in entry["groups"]])
            expected_body = []
            # Template contract pins stack at the title, before description.
            for label in ("stack_verbatim","description_verbatim"):
                if label in entry: expected_body.append((layout(entry[label]),None))
            for number, value in enumerate(entry["complete_points_verbatim"],1):
                occurrence = next((index for index, group in enumerate(entry["groups"]) if number in group["point_numbers"]),None)
                expected_body.append((layout(value), occurrence))
            actual_body = [(layout(item["text"]),groups.get(item["group_id"],"INVALID_GROUP") if item.get("group_id") is not None else None) for item in parent["content"]]
            check(at+".logical_count",len(parent["content"]),entry["logical_point_count"])
            check(at+".body_parent_group_occurrences",actual_body,expected_body)
    # Additional non-fact headings/notices may be pending, but every gold pending
    # statement must be retained exactly, and none may leak into master facts.
    expected_pending = [layout(item["text_verbatim"]) for item in gold["manual_review"]]
    actual_pending = [layout(item["text"]) for item in pending]
    check("pending",actual_pending,expected_pending)
    return differences
