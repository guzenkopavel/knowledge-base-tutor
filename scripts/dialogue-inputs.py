"""Generate only synthetic controls. Usage: python3 scripts/dialogue-inputs.py [directory]."""
import json, subprocess, sys, wave, hashlib
from pathlib import Path

# '|' separates two pieces of the same turn. Tags are expected behavior, never model input.
stories = [
 [
 ("ru","direct","Привет, как проходит день?"),
 ("ru","optional","Я сегодня первый раз сам испёк хлеб! Как думаешь, чем его дополнить?"),
 ("mixed","optional","Как по-английски сказать | I made it from scratch?"),
 ("en","direct","Let's meet at ten thirty. Can you repeat the time?"),
 ("ru","optional","Сначала я хотел поехать в | Казань, хотя нет, в Самару. Что взять в дорогу?"),
 ("mixed","optional","Объясни простыми словами | What is a pull request?"),
 ("en","quiet","I had a hard day. Can we just talk?"),
 ("ru","optional","Расскажи, как лучше запоминать новые слова.")
 ],
 [
 ("en","direct","Hi, can you hear me?"),
 ("mixed","optional","Как правильно произносится | continuous integration?"),
 ("ru","optional","Слушай, я сдал экзамен, который так долго готовил! Что скажешь?"),
 ("en","optional","Which is better for learning, reading or listening?"),
 ("ru","quiet","У меня сегодня пропал кот. С чего начать поиски?"),
 ("en","optional","I looked for my phone with its own flashlight. Funny, right?"),
 ("mixed","direct","Переведи на русский | I changed my mind."),
 ("ru","optional","Я хотел уточнить | в чём отличие облака от обычного сервера?")
 ],
 [
 ("ru","direct","Здравствуйте | подскажите, как вас зовут?"),
 ("en","optional","I was going to say Monday, sorry, | I meant Tuesday. What day did I pick?"),
 ("ru","optional","У меня сегодня смешная история. Кот уснул в коробке от своей новой кровати. Что думаешь?"),
 ("mixed","optional","Что значит выражение | to hit the road?"),
 ("en","quiet","I miss my family. Could you say something kind?"),
 ("mixed","direct","Как по-русски | See you tomorrow?"),
 ("ru","optional","В субботу мы решили пройти пешком от вокзала к старому мосту. Дорога сначала шла через центр, потом вывела нас в маленький парк. Там ещё оставались лужи после дождя, а на скамейке сидел человек с большим белым псом. Мы спросили, можно ли пройти вдоль реки. Он ответил, что лучше обойти стройку через площадь. | Я сначала подумал, что он ошибся, но за углом действительно висела табличка с указателем. Мы повернули налево, прошли через площадь, заглянули в книжный и купили карту. На карте было видно, что у моста есть два выхода. Мы выбрали тот, что ведёт к набережной. Там нашли уютную кофейню с видом на реку и заказали чай. Какой напиток мы заказали в конце прогулки?"),
 ("en","optional","Could you suggest a name for our little travel blog?")
 ]]
# Disjoint from the paired comparison. Routing is verified from the server,
# never inferred from the expected route or the model that won the race.
calibration = [
    [('ru','direct',s) for s in (
        'Привет, как дела?', 'У меня всё хорошо.', 'Как ты?',
        'У меня есть вопрос.', 'Можешь мне помочь?', 'Спасибо большое.')],
    [('ru','optional',s) for s in (
        'Подскажи одно название для книжного клуба.',
        'Как назвать маленькую кофейню у моря?',
        'Какой цвет подойдёт для вывески?',
        'Придумай короткий девиз для неё.',
        'Какой десерт поставить в меню?',
        'Как по-английски сказать доброе утро?')],
]
def run(out, scenarios=stories):
    out.mkdir(exist_ok=True,parents=True)
    records=[]
    for group,story in enumerate(scenarios):
        for index,(lang,tag,phrase) in enumerate(story):
            key=f"{group+1}-{index+1}"
            audio=b""
            for part in phrase.split('|'):
                if audio: audio+=bytes(24000)
                voice='Milena' if any('а'<=c<='я' for c in part.lower()) else 'Samantha'
                aiff=out/'source.aiff'
                subprocess.run(['say','-v',voice,'-r','150','-o',str(aiff),part.strip()],check=True)
                audio+=subprocess.check_output(['ffmpeg','-loglevel','error','-i',str(aiff),'-af',
                    'areverse,silenceremove=start_periods=1:start_threshold=-48dB:start_duration=0.01,areverse',
                    '-ar','24000','-ac','1','-f','s16le','-'])
                aiff.unlink()
            assert len(audio)>12000
            with wave.open(str(out/(key+'.wav')),'wb') as f:
                f.setparams((1,2,24000,0,'NONE','NONE'))
                f.writeframes(audio)
            records.append(dict(id=key,language=lang,reaction=tag,words=phrase.replace('|',''),
                endSample=len(audio)//2,sha256=hashlib.sha256(audio).hexdigest()))
    (out/'controls.json').write_text(json.dumps(records,ensure_ascii=False,indent=2))
    print(len(records),'controls. Longest (s)',max(r['endSample'] for r in records)/24000)
if __name__=='__main__':
    if sys.argv[1:]==['--calibrate']:
        run(Path('output/playwright/dialogue/calibration'),calibration)
    else:
        run(Path(sys.argv[1] if len(sys.argv)>1 else 'output/playwright/dialogue'))
