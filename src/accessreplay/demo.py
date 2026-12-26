from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from .db import Connection, execute, initial, now
from .models import Ask, Check, Command, Definition, Review, Target

EXAMPLE = Path(__file__).with_name("examples") / "studio.json"
DEMO = "meridian_demo"


def seed(db: Connection) -> None:
    config = Definition.model_validate_json(EXAMPLE.read_bytes())
    stamp = now(db)
    initial(db, DEMO, config, stamp - timedelta(hours=24))

    def send(actor: str, cmd: Command, minutes_ago: int) -> int:
        entry = execute(
            db, DEMO, actor, cmd, uuid4(), seed_time=stamp - timedelta(minutes=minutes_ago)
        )
        return int(entry["seq"])

    def request(
        actor: str, resource: str, action: str, duration: int, ago: int, reason: str
    ) -> int:
        cmd = Ask.model_validate(
            {
                "kind": "request",
                "resource": resource,
                "action": action,
                "minutes": duration,
                "reason": reason,
            }
        )
        return send(actor, cmd, ago)

    def review(ticket: int, expected: int, actor: str, ago: int, approve: bool = True) -> int:
        return send(
            actor,
            Review(
                kind="review",
                ticket=ticket,
                expected=expected,
                approve=approve,
                lane="security" if actor == "mira" else "reviewer",
                reason="План изменений проверен" if approve else "Нет согласованного окна работ",
            ),
            ago,
        )

    def check(who: str, resource: str, action: str, ago: int) -> None:
        target = Target.model_validate({"subject": who, "resource": resource, "action": action})
        send(who, Check(kind="check", target=target), ago)

    for hour in range(23, 3, -1):
        for i in range(4 + (hour * 7) % 11):
            person = config.people[(hour + i * 3) % len(config.people)]
            asset = config.resources[(hour * 2 + i) % len(config.resources)]
            check(person.id, asset.id, asset.actions[i % len(asset.actions)], hour * 60 - i * 3)

    old = request("nina", "billing", "deploy", 30, 170, "Выпуск исправления расчёта скидок")
    rev = review(old, old, "timur", 164)
    review(old, rev, "mira", 160)
    check("nina", "billing", "deploy", 150)
    check("nina", "billing", "deploy", 125)
    denied = request("leo", "catalog", "write", 30, 110, "Актуализация описаний товаров")
    review(denied, denied, "vera", 104, False)
    check("ada", "orders", "export", 65)
    data = request("max", "warehouse", "export", 90, 25, "Сверка статистики за прошлый месяц")
    review(data, data, "vera", 19)
    check("max", "warehouse", "export", 18)
    open_id = request("nina", "billing", "deploy", 45, 15, "Выпуск обновления платёжного сервиса")
    review(open_id, open_id, "timur", 12)
    check("nina", "billing", "deploy", 11)
    request("leo", "logs", "export", 20, 8, "Разбор задержек в сервисе доставки")
    request("vera", "orders", "export", 60, 4, "Сверка количества выполненных заказов")
    check("vera", "orders", "read", 2)
