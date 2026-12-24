#!/usr/bin/env python3
"""Собирает ответ по шаблону из промпта: подставляет реальные id текущего шага."""
import json
import re
import sys

src, dst = sys.argv[1], sys.argv[2]
text = open(src, encoding="utf-8-sig").read()
block = text[text.index("{"):text.rindex("}") + 1]
tmpl = json.loads(block)

mission_id = tmpl["mission_id"]
step_id = tmpl["step_id"]
project_id = tmpl["project_id"]

goal = "Добавить фиктивный виджет A2"
cards = [
    {
        "id": "card-1",
        "title": "Фиктивная карточка A2",
        "description": "Фиктивное описание карточки для проверки полного цикла.",
        "criteria": ["Фиктивный критерий 1.", "Фиктивный критерий 2."],
        "code_change": False,
    }
]


def fill(value):
    """Заменяет заглушки <<ЗАПОЛНИ: …>> из шаблона."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if isinstance(item, (dict, list)):
                out[key] = fill(item)
            elif isinstance(item, str) and "<<ЗАПОЛНИ" in item:
                out[key] = {
                    "type": "mission_proposal",
                    "project_id": project_id,
                    "mission_id": mission_id,
                    "step_id": step_id,
                    "goal": goal,
                }.get(key, "заполнено")
            else:
                out[key] = item
        return out
    if isinstance(value, list):
        return [fill(item) for item in value]
    return value


answer = fill(tmpl)
answer["cards"] = cards
assert "<<ЗАПОЛНИ" not in json.dumps(answer, ensure_ascii=False), "осталась заглушка"
assert answer["mission_id"] == mission_id and answer["step_id"] == step_id
open(dst, "w", encoding="utf-8").write(json.dumps(answer, ensure_ascii=False, indent=2))
print("ANSWER_WRITTEN", dst)
print("mission_id", mission_id)
print("step_id", step_id)
