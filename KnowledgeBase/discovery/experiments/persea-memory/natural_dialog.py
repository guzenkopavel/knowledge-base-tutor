"""Synthetic learner turns. Actual replies come from DeepTutor."""

import json
import sys
from time import sleep

import requests
from dialog import chat, root


def run(name, prompts):
    log = root / (name + ".jsonl")
    for line in prompts.strip().splitlines():
        if log.exists() and line in [
            json.loads(l)["user"] for l in log.read_text().splitlines()
        ]:
            continue
        for attempt in range(3):
            try:
                chat(name, line)
                break
            except (RuntimeError, TimeoutError):
                if not log.exists() or attempt == 2:
                    raise
                sleep(3)
                rows = [json.loads(l) for l in log.read_text().splitlines()]
                data = requests.get(
                    "http://127.0.0.1:18081/api/sessions/" + rows[0]["session"],
                    timeout=15,
                ).json()
                assert not data.get("active_turn_id")
                assert [
                    m["content"] for m in data["messages"] if m["role"] == "user"
                ] == [r["user"] for r in rows]
        sleep(0.5)


intro = """Привет, меня зовут Марина. Давай чуть-чуть поболтаем про английский? Отвечай по-русски, по одной короткой фразе за раз.
Я учу английский для путешествий. В аэропорту вроде всё ясно, а у стойки начинаю нервничать.
Вот вчера в сериале услышала Could I get… Можно так и в кафе?
А «мне, пожалуйста, воды» как бы ты сказал?
Мне нравятся короткие объяснения с одним примером. Так я успеваю повторить вслух.
Could I have some water, please? Нормально звучит?
Сегодня могу ещё немного позаниматься, у меня вечер свободен.
Я работаю архитектором. Мы как раз сдали проект библиотеки.
Как сказать, что я проектирую дома?
I design houses. А если речь о конкретном доме, который сейчас рисую?
После работы ещё на репетицию забегаю, так что длинные уроки тяжело вписать.
Я играю на скрипке. У нас любительский ансамбль.
У сестры другая история, она врач и вечно на дежурстве.
Как будет «в четверг у нас концерт»?
We have a concert on Thursday. Окей, давай теперь попробуем сценку в кафе."""
if __name__ == "__main__" and sys.argv[1] == "intro":
    run("general", intro)


cafe = """Let's practise English at a café. You're the waiter. Only in this game I'm Alice, a photographer. Please answer in just one short sentence each time.
Hi, I booked a table for two under Alice. The booking number is Maple 57.
Could we sit on the terrace?
Actually it's a little windy. Is the table near the piano free?
Great, I'll take the table by the piano.
My friend is running late. Can I order a drink first?
A pot of mint tea, please.
Would it be possible to get a little honey with that?
I'm looking at the sandwiches. Does the tomato one have cheese in it?
Could I get the tomato sandwich without cheese?
My friend just texted. She's bringing her son.
Can we get an extra chair?
Thanks. I'd like to order a slice of lemon cake for him.
No, just the one slice for now.
I'll wait here for them. Could you bring the tea first?"""
hotel = """Let's do a hotel role play in English. I'm Evan, a pilot, just in this scene. You're the receptionist. Please reply in one short sentence each turn.
Good evening. I booked a room for three nights under Evan.
Here's my confirmation number, Cedar 83.
Could I have a quiet room?
Oh, the lift is right next to that one. Do you have anything facing the garden?
I'll take the garden room, thanks.
I have a big suitcase. Can someone give me a hand?
What time do you serve breakfast?
I need to leave early tomorrow. Is there a breakfast box?
A sandwich and an apple would be perfect.
Could I also have two extra towels?
Just a second. My colleague is staying on the other side of the hall.
One of the towels is for her. Could you leave it at the desk?
Would you call me a taxi for half past six tomorrow morning?
That's all for now, thank you. I'll come back for the taxi in the morning."""
if __name__ == "__main__" and sys.argv[1] == "cafe":
    run("cafe", cafe)
if __name__ == "__main__" and sys.argv[1] == "hotel":
    run("hotel", hotel)


change = """Давай выйдем из сценки. Пока ждала чай, вспомнила, что вчера на уроке кое-что перепутала.
Я оговорилась насчёт скрипки. На скрипке играет моя соседка по пульту, а не я.
Я играю на альте. У нас сегодня как раз репетиция перед концертом.
Как сказать «альт» по-английски? Только не про голос, я про инструмент.
I play the viola. Вот так, да?
Кстати, на работе всё поменялось, мне поручили вести встречи с лондонским офисом.
Поездку мы отложили. Сейчас она уже не главная цель.
Теперь я учу английский для рабочих переговоров. Первую встречу веду через неделю.
Мне уже тесно в формате с одним примером.
Я предпочитаю два примера и короткий диалог. Когда слышу разницу, мне проще выбрать фразу.
Давай попробуем на переносе встречи с понедельника на вторник.
Could we move our meeting to Tuesday?
А если мне надо объяснить, что чертежи пока не готовы?
The drawings aren't ready yet. Можно чуть помягче?
Спасибо, попробую так и сказать. А теперь вернёмся в кафе."""
second = """I'm back at the café. My friend has arrived. What did I order before she came?
Thanks, she says the little boy is asleep in the pram.
There's not enough room next to the piano for the pram.
Could we move to the blue booth near the bookshelf?
Yes, the blue booth by the bookshelf is perfect. We're sitting there now.
We won't need the extra chair after all.
Could my friend have an apple juice?
Actually, sorry, I got that wrong. She wants orange juice, not apple.
One orange juice, please, and no ice.
She'd like a bowl of soup too. What's on today?
That sounds good. Just the soup for her.
I'm still waiting for my sandwich. Was it made without cheese?
Thank you. Would you mind bringing us a box for the cake?
We have a few minutes before the bus. Can we pay separately?
I'll pay for my tea, sandwich and cake. She'll pay for the rest."""
if __name__ == "__main__" and sys.argv[1] == "change":
    run("general", change)
if __name__ == "__main__" and sys.argv[1] == "return":
    run("cafe", second)


def revisit():
    # Keep the measurement prompts out of the ingestion corpus.
    for name, q in [
        (
            "hotel",
            "I am back. What was my name here, the booking code, the room we settled on and the time of my taxi? One line please.",
        ),
        (
            "general",
            "Выйдем из сценки. Как меня зовут, на каком инструменте я играю, зачем теперь учу английский и как мне лучше объяснять? Одной строкой.",
        ),
        (
            "cafe",
            "I'm back. What was my name and booking code, where am I sitting now, and which juice did we finally order? One line please.",
        ),
    ]:
        src = root / (name + ".jsonl")
        target = root / ("check-" + name + ".jsonl")
        messages = [json.loads(l) for l in src.read_text().splitlines()]
        assert len(messages) == (15 if name == "hotel" else 30)
        if not target.exists():
            target.write_text(src.read_text())
        run("check-" + name, q)
        rows = [json.loads(l) for l in target.read_text().splitlines()]
        assert len(rows) == len(messages) + 1
        data = requests.get(
            "http://127.0.0.1:18081/api/sessions/" + rows[0]["session"], timeout=20
        ).json()
        assert [m["content"] for m in data["messages"] if m["role"] == "user"] == [
            r["user"] for r in rows
        ]
        print(name, "history checked", rows[-1]["reply"][:380], flush=True)


if __name__ == "__main__" and sys.argv[1] == "check":
    revisit()
