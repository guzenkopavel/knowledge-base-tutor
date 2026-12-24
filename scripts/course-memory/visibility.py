"""Live measurement from the learner's Memory ACK to the first validated context."""

from reverse import check_visibility, connect, demo, hold_index, release_index, sql

if __name__ == "__main__":
    with connect("memory") as db:
        c = demo.contact("probe-P1")
        demo.post(c, "1", "Я играю на скрипке. Объясняй на русском, давай один пример")
        assert demo.contains(
            demo.read(demo.contact("before"), "Мой инструмент?"), "скрипке"
        )
        hold = sql.Identifier("hold_" + demo.uid)
        hold_index(db, hold)
        try:
            demo.post(
                demo.contact("probe-P3"),
                "3",
                "Я оговорился, играю на альте, а не на скрипке. Вместо одного примера давай два коротких",
                on_ack=lambda start, source: check_visibility(db, start, source),
            )
        finally:
            release_index(db, hold)
