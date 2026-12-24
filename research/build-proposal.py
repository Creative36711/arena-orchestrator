"""Собрать payload предложения миссии из восстановленного промпта аудитора.

Промпт содержит все поля карточки (заголовок, описание, критерии) и цель миссии
дословно, поэтому payload можно восстановить без обращения к пилотной БД.
"""
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROMPT = (HERE / "auditor-prompt-step-3.txt").read_text(encoding="utf-8")

lines = PROMPT.split("\n")


def block_after(header: str) -> list[str]:
    """Строки блока «| ...» сразу после заголовка."""
    i = lines.index(header)
    out = []
    for line in lines[i + 1:]:
        if not line.startswith("| "):
            break
        out.append(line[2:])
    return out


goal_lines = block_after("Цель миссии — исходный запрос владельца:")
owner_goal_lines = block_after("Как цель сформулировал Reviewer:")
desc_lines = block_after("Описание текущей карточки:")

criteria_raw = block_after("Критерии приёмки:")
criteria = []
for raw in criteria_raw:
    m = re.match(r"^(\d+)\.\s+(.*)$", raw, re.S)
    if not m:
        raise SystemExit("критерий без номера: %r" % raw[:80])
    criteria.append(m.group(2))

# Заголовок карточки — в строке «Карточка: <id> — <title> (<n> из <m>)».
# Суффикс прогресса добавляет prompts._header, в саму карточку он не входит.
header = next(line for line in lines if line.startswith("Карточка: "))
header = re.sub(r" \(\d+ из \d+\)$", "", header)
card_id, _, title = header[len("Карточка: "):].partition(" — ")

proposal = {
    "type": "mission_proposal",
    "project_id": "b0e180ca47d84696866cc3f7f6e14415",
    "mission_id": "5ecb772260bd4556adf7131ab85684fd",
    "step_id": "step-1-7de294ec729f4706",
    "goal": goal_lines[0],
    "cards": [{
        "id": card_id,
        "title": title,
        "description": desc_lines[0],
        "criteria": criteria,
        "code_change": False,
    }],
}

out = HERE / "replay-proposal.json"
out.write_text(json.dumps(proposal, ensure_ascii=False, indent=2), encoding="utf-8")
print("goal_chars=%d owner_goal_chars=%d desc_chars=%d criteria=%d code_change=%s"
      % (len(proposal["goal"]), len(owner_goal_lines[0]), len(proposal["cards"][0]["description"]),
         len(criteria), proposal["cards"][0]["code_change"]))
print("goal_same_as_owner_goal=%s" % (proposal["goal"] == owner_goal_lines[0]))
print("card_id=%r" % card_id)
print("title=%r" % title)
