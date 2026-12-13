import json

import discord

from app.ui import safe, text_file


def assignment_text(s, historical=False):
    d = s["data"]
    result = d["draft"]
    lines = [
        "COMPETITIVE COMMANDER LEAGUE",
        f"Week {s['week']} — Pod Assignments",
        f"{len(d['roster'])} Players | {len(result['pods'])} Pods",
        "",
    ]
    for index, pod in enumerate(result["pods"], 1):
        lines.append(f"POD {index} — {len(pod)} Players")
        lines.extend(
            "• " + ((d["resolved"].get(p) or p) if historical else p) for p in sorted(pod, key=str.casefold)
        )
        lines.append("")
    lines.append(f"Session {s['id']} | Generation {d['attempt']}")
    return "\n".join(lines)


def assignment_payload(s, historical=False, draft=False):
    text = assignment_text(s, historical)
    description = safe(text)
    if len(description) > 3900:
        description = (
            f"{len(s['data']['roster'])} players. Complete pod assignments are in the attached text file."
        )
    embed = discord.Embed(
        title=("DRAFT — " if draft else "") + f"CCL Week {s['week']}", description=description, color=0xC59739
    )
    embed.set_footer(text=f"Session {s['id']} | Generation {s['data']['attempt']}")
    return {"embed": embed, "file": text_file(f"week-{s['week']}-pods.txt", text)}


def stats_payload(s, attempts=None):
    d = s["data"]
    result = d.get("draft")
    if result is None:
        return {"content": "No completed draft exists for this session yet."}
    labels = [
        ("players", "Players"),
        ("number_of_pods", "Pods"),
        ("pod_sizes", "Pod sizes"),
        ("successful_trials", "Assignments tested"),
        ("best_maximum_overlap", "Best maximum individual overlap"),
        ("best_total_overlap", "Best total overlap"),
        ("average_maximum_overlap", "Average maximum individual overlap"),
        ("average_total_overlap", "Average total overlap"),
        ("elapsed_time", "Execution time (seconds)"),
        ("historical_pairs", "Historical pairs tracked"),
        ("previous_week_pairs", "Previous-week pairs tracked"),
        ("repeated_previous_week_pairs", "Previous-week pairs repeated"),
        ("new_players", "Players treated as new"),
    ]
    lines = [f"Session {s['id']} | Generation {d['attempt']}"]
    for key, label in labels:
        value = result[key]
        lines.append(f"{label}: {value:.3f}" if isinstance(value, float) else f"{label}: {value}")
    return {
        "embed": discord.Embed(title="Optimization statistics", description="\n".join(lines)),
        "file": text_file(
            "statistics.json",
            json.dumps(
                {"session": s["id"], "statistics": result, "attempts": attempts or []},
                ensure_ascii=False,
                indent=2,
            ),
        ),
    }


def status_text(s):
    d = s["data"]
    return (
        f"Week {s['week']} • Stage: {s['status']}\n"
        f"Players: {len(d['roster'])} | Resolved: {len(d['resolved'])} | Unresolved: {len(d['roster']) - len(d['resolved'])}\n"
        f"Draft exists: {'yes' if d.get('draft') else 'no'} | Generation attempts: {d['attempt']}\n"
        f"Session: `{s['id']}`"
    )
