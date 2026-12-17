"""Декларативный движок правил. Без eval и без отраслевых веток.

Предикат — JSON:
  {"all": [ ... ]} | {"any": [ ... ]} | {"not": {...}}
  {"tech": "completed"}
  {"intent": "refuse"}
  {"slot": "has_product", "op": "eq", "value": true}
  {"slot": "offers.price_per_t", "op": "present"}
  {"collection_count": "offers", "op": "gte", "value": 1}

Путь slot со списком посередине: условие истинно, если ХОТЯ БЫ один элемент
удовлетворяет сравнению. Это семантика «есть позиция с ценой», не «все позиции».

Правило пишет ровно одну ось. Смешивать оси в одном правиле нельзя.
"""

from __future__ import annotations

from typing import Any

OPS = {
    "present",
    "empty",
    "eq",
    "neq",
    "gt",
    "gte",
    "lt",
    "lte",
    "in",
    "contains",
}


class RuleError(ValueError):
    pass


def _missing(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _compare(current: Any, op: str, expected: Any) -> bool:
    if op not in OPS:
        raise RuleError(f"неизвестная операция: {op}")
    if op == "present":
        return not _missing(current)
    if op == "empty":
        return _missing(current)
    if op == "eq":
        return current == expected
    if op == "neq":
        return current != expected
    if op == "in":
        return current in (expected or [])
    if op == "contains":
        return expected in current if current is not None else False
    if _missing(current):
        return False
    if op == "gt":
        return current > expected
    if op == "gte":
        return current >= expected
    if op == "lt":
        return current < expected
    if op == "lte":
        return current <= expected
    raise RuleError(op)


def _dig(data: dict, path: str) -> Any:
    """Возвращает значение или список значений, если на пути встретился список."""
    node: Any = data
    many = False
    bag: list[Any] = []
    for part in path.split("."):
        if many:
            next_bag: list[Any] = []
            for item in bag:
                if isinstance(item, dict) and part in item:
                    nxt = item[part]
                    if isinstance(nxt, list):
                        next_bag.extend(nxt)
                    else:
                        next_bag.append(nxt)
            bag = next_bag
            continue
        if isinstance(node, list):
            many = True
            bag = []
            for item in node:
                if isinstance(item, dict) and part in item:
                    nxt = item[part]
                    if isinstance(nxt, list):
                        bag.extend(nxt)
                    else:
                        bag.append(nxt)
            continue
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return bag if many else node


def match(pred: dict, ctx: dict) -> bool:
    if not isinstance(pred, dict) or not pred:
        raise RuleError("пустой предикат")
    if "all" in pred:
        return all(match(p, ctx) for p in pred["all"])
    if "any" in pred:
        return any(match(p, ctx) for p in pred["any"])
    if "not" in pred:
        return not match(pred["not"], ctx)
    if "tech" in pred:
        return ctx.get("tech_status") == pred["tech"]
    if "intent" in pred:
        return pred["intent"] in (ctx.get("intents") or [])
    if "slot" in pred:
        found = _dig(ctx.get("data") or {}, pred["slot"])
        op = pred.get("op", "present")
        if isinstance(found, list):
            return any(_compare(item, op, pred.get("value")) for item in found)
        return _compare(found, op, pred.get("value"))
    if "collection_count" in pred:
        items = (ctx.get("data") or {}).get(pred["collection_count"]) or []
        count = len(items) if isinstance(items, list) else 0
        return _compare(count, pred.get("op", "gte"), pred.get("value", 1))
    raise RuleError(f"неизвестный предикат: {sorted(pred)}")


def _apply_group(rules: list[dict], ctx: dict, field: str) -> dict | None:
    for rule in rules:
        if field not in rule.get("then", {}):
            raise RuleError(f"правило {rule.get('id')} обязано писать только {field}")
        extra = set(rule["then"]) - {field}
        if extra:
            raise RuleError(f"правило {rule.get('id')} пишет чужие оси: {extra}")
        if match(rule["if"], ctx):
            return {"rule_id": rule.get("id"), field: rule["then"][field]}
    return None


def apply_axes(config: dict, ctx: dict) -> dict:
    """Три независимые группы. Техническую ось правила не трогают."""
    funnel = config["funnel"]
    out: dict[str, Any] = {}
    business = _apply_group(funnel.get("business_rules") or [], ctx, "business_stage")
    refusal = _apply_group(funnel.get("refusal_rules") or [], ctx, "refusal_code")
    nxt = _apply_group(funnel.get("next_action_rules") or [], ctx, "next_action")
    for piece in (business, refusal, nxt):
        if piece:
            out.update(piece)
    return out


if __name__ == "__main__":
    cfg = {
        "funnel": {
            "business_rules": [
                {
                    "id": "r-product",
                    "if": {"slot": "has_product", "op": "eq", "value": True},
                    "then": {"business_stage": "has_product_pricing"},
                },
                {
                    "id": "r-none",
                    "if": {"slot": "has_product", "op": "eq", "value": False},
                    "then": {"business_stage": "no_product"},
                },
            ],
            "refusal_rules": [
                {
                    "id": "dnc",
                    "if": {"intent": "do_not_call"},
                    "then": {"refusal_code": "do_not_call"},
                }
            ],
            "next_action_rules": [
                {
                    "id": "stop",
                    "if": {"intent": "do_not_call"},
                    "then": {"next_action": "stop"},
                },
                {
                    "id": "handoff",
                    "if": {
                        "all": [
                            {"slot": "has_product", "op": "eq", "value": True},
                            {"slot": "offers.price_per_t", "op": "present"},
                        ]
                    },
                    "then": {"next_action": "handoff_human"},
                },
            ],
        }
    }
    ctx = {
        "tech_status": "completed",
        "intents": ["sell"],
        "data": {
            "has_product": True,
            "offers": [
                {"item_id": "1", "culture": "пшеница", "price_per_t": None},
                {"item_id": "2", "culture": "ячмень", "price_per_t": 15000},
            ],
        },
    }
    got = apply_axes(cfg, ctx)
    assert got["business_stage"] == "has_product_pricing", got
    assert got["next_action"] == "handoff_human", got
    assert "refusal_code" not in got, got
    ctx["intents"] = ["do_not_call"]
    ctx["data"]["has_product"] = False
    got = apply_axes(cfg, ctx)
    assert got["business_stage"] == "no_product"
    assert got["refusal_code"] == "do_not_call"
    assert got["next_action"] == "stop"
    print("rules ok")
