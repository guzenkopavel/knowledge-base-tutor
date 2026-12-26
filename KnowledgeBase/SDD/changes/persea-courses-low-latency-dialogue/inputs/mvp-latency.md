# MVP · задержка на W92

Срез закрытых блоков 0–9 Matrix3 R1. Из 2016 запланированных ходов начаты 27 R1 и 3 исторических хода Matrix2, ещё 1986 вне среза. В R1 19 исходов ok и 8 unknown. Исторические A/D2 не смешаны с D3. Есть 13 полных пар R1, пригодных по C4 — 4. Для D3 пригодны 8/13, из них ≤2500 мс 1/8. Для A в R1 пригодны 5/14, ≤2500 мс 0/5. Приёмка требует полного охвата и порогов p50 ≤2500, p95 ≤4000 мс по каждой внешней группе. Этот срез приёмку не закрывает.

## Индивидуальные измерения

Номер означает позицию в зарегистрированном порядке, идентификаторы не выводятся. Первые три строки относятся к Matrix2, остальные к R1. р/л — роль/личная беседа, к/г — кафе/гостиница. Все времена в мс. Браузерные интервалы идут по часам браузера. Этапы содержат максимумы permission, dispatch permission, Courses authorize, completion HTTP и dispatch → provider PCM. Последний интервал измерен по часам Voice. Этапы разных процессов не складываются. Прочерк означает отсутствие доказательства.

| № | Пара | Версия | Голос | Вид/урок | Исход/семантика/акустика | submit→reply / reply→speak / speak→browserPCM / submit→sound / C4 | Этапы |
| ---: | ---: | --- | --- | --- | --- | --- | --- |
| 1 | 1 | A | L | р/к | ok/unavailable/verified | 6693.6 / 3704.7 / 5951.5 / 16411.3 / - | 710.0 / - / 7.1 / 1557.3 / - |
| 2 | 1 | D2 | L | р/к | ok/unavailable/verified | 6071.1 / 208.4 / 5674.2 / 12001.8 / - | 1881.6 / - / 4.0 / 2365.2 / - |
| 3 | 2 | D2 | L | р/г | ok/unavailable/verified | 4635.8 / 225.1 / 1464.5 / 6381.3 / - | 520.5 / - / 20.5 / 759.1 / - |
| 4 | 2 | A | L | р/г | ok/unavailable/verified | 1641.0 / 375.2 / 1100.1 / 3161.1 / - | 117.0 / - / 1.1 / 1354.0 / - |
| 5 | 3 | D3 | G | р/к | unknown/unavailable/unknown | 2602.9 / 223.5 / 5977.7 / 8860.6 / - | 2677.1 / 594.7 / 9.4 / 1465.0 / 1681.5 |
| 6 | 3 | A | G | р/к | unknown/unavailable/unknown | 1856.1 / 521.1 / 1785.6 / 4213.2 / - | 174.1 / 13.4 / 1.6 / 1316.3 / 1570.5 |
| 7 | 4 | A | G | р/г | unknown/unavailable/unknown | 1610.9 / 764.7 / 1429.5 / 3860.7 / - | 317.3 / 52.9 / 1.4 / 1087.4 / 1021.7 |
| 8 | 4 | D3 | G | р/г | unknown/empty/unknown | 2836.4 / 57.4 / 1084.2 / 4028.9 / - | 150.2 / 13.4 / 2.1 / 1666.5 / 895.0 |
| 9 | 5 | A | F | р/к | ok/unavailable/verified | 2522.7 / 464.9 / 1040.5 / 4076.7 / - | 165.2 / 29.4 / 1.9 / 1894.0 / 714.7 |
| 10 | 5 | D3 | F | р/к | ok/empty/verified | 3151.6 / 70.7 / 871.9 / 4147.4 / 4147.4 | 157.0 / 17.9 / 1.7 / 966.6 / 656.8 |
| 11 | 6 | D3 | F | р/г | ok/empty/verified | 1943.4 / 48.5 / 978.0 / 3013.9 / 3013.9 | 143.6 / 9.8 / 2.5 / 838.3 / 803.7 |
| 12 | 6 | A | F | р/г | ok/unavailable/verified | 2039.2 / 437.9 / 839.3 / 3361.3 / - | 152.7 / 17.4 / 1.6 / 1687.0 / 640.8 |
| 13 | 7 | D3 | X | р/к | ok/empty/verified | 2978.7 / 47.3 / 2260.2 / 5326.5 / 5356.5 | 130.3 / 13.3 / 2.5 / 1663.5 / 2094.9 |
| 14 | 7 | A | X | р/к | ok/unavailable/verified | 1591.9 / 701.1 / 1390.7 / 3732.0 / - | 329.8 / 36.4 / 1.3 / 1139.8 / 984.7 |
| 15 | 8 | A | X | р/г | ok/unavailable/verified | 1381.0 / 268.9 / 1014.1 / 2707.6 / - | 140.2 / 12.2 / 0.9 / 1130.0 / 845.7 |
| 16 | 8 | D3 | X | р/г | ok/empty/verified | 2173.0 / 49.8 / 1344.5 / 3610.3 / 3660.2 | 124.3 / 10.8 / 1.8 / 948.2 / 1189.7 |
| 17 | 9 | A | L | л/к | ok/ready/verified | 2506.8 / 500.0 / 1166.7 / 4214.7 / 4224.7 | 167.0 / - / 1.9 / 1482.5 / - |
| 18 | 9 | D3 | L | л/к | ok/ready/verified | 3091.7 / 62.4 / 962.3 / 4158.3 / 4168.3 | 132.9 / - / 1.8 / 1749.0 / - |
| 19 | 10 | D3 | L | л/г | ok/ready/verified | 2036.1 / 75.4 / 1386.3 / 3541.3 / 3541.3 | 196.0 / - / 2.7 / 1068.1 / - |
| 20 | 10 | A | L | л/г | ok/ready/verified | 1857.5 / 387.9 / 1067.0 / 3356.8 / 3356.8 | 136.5 / - / 0.9 / 944.8 / - |
| 21 | 11 | D3 | G | л/к | unknown/ready/unknown | 1969.2 / 65.4 / 1361.5 / 3448.3 / - | 149.5 / 24.0 / 3.8 / 1232.6 / 1150.7 |
| 22 | 11 | A | G | л/к | unknown/ready/unknown | 2078.5 / 448.3 / 1307.5 / 3889.4 / - | 179.9 / 26.3 / 1.4 / 1318.2 / 1068.3 |
| 23 | 12 | A | G | л/г | unknown/ready/unknown | 1876.7 / 336.5 / 1970.8 / 4234.2 / - | 139.2 / 26.5 / 0.7 / 761.8 / 1769.3 |
| 24 | 12 | D3 | G | л/г | unknown/ready/unknown | 1988.7 / 67.3 / 1066.9 / 3175.2 / - | 138.1 / 21.3 / 2.2 / 696.4 / 862.4 |
| 25 | 13 | A | F | л/к | ok/ready/verified | 2237.8 / 410.8 / 897.4 / 3591.7 / 3591.7 | 159.2 / 31.5 / 0.7 / 1084.9 / 663.9 |
| 26 | 13 | D3 | F | л/к | ok/ready/verified | 1450.5 / 64.6 / 935.2 / 2495.2 / 2495.2 | 122.6 / 23.9 / 6.9 / 734.2 / 737.8 |
| 27 | 14 | D3 | F | л/г | ok/unavailable/verified | 3616.6 / 84.2 / 1730.8 / 5476.7 / - | 152.7 / 23.6 / 2.4 / 1437.7 / 1510.9 |
| 28 | 14 | A | F | л/г | ok/ready/verified | 2097.0 / 369.5 / 862.0 / 3371.1 / 3371.1 | 142.7 / 27.5 / 0.9 / 1162.1 / 647.5 |
| 29 | 15 | D3 | X | л/к | ok/ready/verified | 2245.5 / 56.8 / 1808.1 / 4150.1 / 4192.3 | 132.8 / 21.7 / 3.0 / 671.7 / 1591.1 |
| 30 | 15 | A | X | л/к | ok/ready/verified | 2826.2 / 396.2 / 1290.4 / 4552.7 / 4592.6 | 189.3 / 38.1 / 0.9 / 1940.5 / 1028.6 |

G — Gemini, F — Fish Audio, X — Grok, L — локальный голос. sound означает техническое начало. C4 требует полного курсора, совпадения смысла, готовой памяти, допустимого семантического состояния, подтверждённой акустики и корректного порядка часов. У восьми G акустика unknown, C4 не зачтён. Ещё шесть строк R1 с подтверждённой акустикой имеют semantic unavailable. Исторические три строки имеют semantic unavailable.

## Сводка R1

Значения имеют вид n: p50 / p95. p95 рассчитан по ближайшему рангу. В малых группах значения описательные. План каждой группы — 36 ходов. Число ≤2500 показано среди пригодных C4 и относительно плана. Остальные ходы остаются неизвестными или вне среза.

| Версия | Голос | Вид | Начато / план | sound | C4 | ≤2500 / C4 / план |
| --- | --- | --- | ---: | --- | --- | --- |
| A | F | personal | 2/36 | 2: 3481.4 / 3591.7 | 2: 3481.4 / 3591.7 | 0/2/36 |
| A | F | role | 2/36 | 2: 3719.0 / 4076.7 | 0: — | — |
| A | G | personal | 2/36 | 2: 4061.8 / 4234.2 | 0: — | — |
| A | G | role | 2/36 | 2: 4037.0 / 4213.2 | 0: — | — |
| A | L | personal | 2/36 | 2: 3785.7 / 4214.7 | 2: 3790.7 / 4224.7 | 0/2/36 |
| A | L | role | 1/36 | 1: 3161.1 / 3161.1 | 0: — | — |
| A | X | personal | 1/36 | 1: 4552.7 / 4552.7 | 1: 4592.6 / 4592.6 | 0/1/36 |
| A | X | role | 2/36 | 2: 3219.8 / 3732.0 | 0: — | — |
| D3 | F | personal | 2/36 | 2: 3985.9 / 5476.7 | 1: 2495.2 / 2495.2 | 1/1/36 |
| D3 | F | role | 2/36 | 2: 3580.6 / 4147.4 | 2: 3580.6 / 4147.4 | 0/2/36 |
| D3 | G | personal | 2/36 | 2: 3311.7 / 3448.3 | 0: — | — |
| D3 | G | role | 2/36 | 2: 6444.7 / 8860.6 | 0: — | — |
| D3 | L | personal | 2/36 | 2: 3849.8 / 4158.3 | 2: 3854.8 / 4168.3 | 0/2/36 |
| D3 | X | personal | 1/36 | 1: 4150.1 / 4150.1 | 1: 4192.3 / 4192.3 | 0/1/36 |
| D3 | X | role | 2/36 | 2: 4468.4 / 5326.5 | 2: 4508.3 / 5356.5 | 0/2/36 |

## Парные разницы D3 − A

Диагностика sound доступна для всех 13 пар. Для C4 сравнимы только четыре пары. Отрицательное значение означает более быстрый D3. Пары D2 с D3 не объединяются.

| Пара | Голос | Вид/урок | Δsound | ΔC4 |
| ---: | --- | --- | ---: | ---: |
| 3 | G | role/cafe | 4647.3 | - |
| 4 | G | role/hotel | 168.2 | - |
| 5 | F | role/cafe | 70.7 | - |
| 6 | F | role/hotel | -347.4 | - |
| 7 | X | role/cafe | 1594.5 | - |
| 8 | X | role/hotel | 902.7 | - |
| 9 | L | personal/cafe | -56.4 | -56.4 |
| 10 | L | personal/hotel | 184.5 | 184.5 |
| 11 | G | personal/cafe | -441.1 | - |
| 12 | G | personal/hotel | -1059.0 | - |
| 13 | F | personal/cafe | -1096.5 | -1096.5 |
| 14 | F | personal/hotel | 2105.6 | - |
| 15 | X | personal/cafe | -402.5 | -400.3 |

| Голос | Δsound | ΔC4 |
| --- | --- | --- |
| G | 4: -136.5 / 4647.3 | 0: — |
| F | 4: -138.4 / 2105.6 | 1: -1096.5 / -1096.5 |
| X | 3: 902.7 / 1594.5 | 1: -400.3 / -400.3 |
| L | 2: 64.1 / 184.5 | 2: 64.1 / 184.5 |

## Узкое место и сверка

По 13 ходам D3 браузерные submit → reply имеют p50/p95 2245,5/3616,6 мс, reply → speak 64,6/223,5, speak → browserPCM 1344,5/5977,7. Для 11 внешних D3 серверные permission (максимум на ход) 143,6/2677,1, dispatch permission 21,3/594,7, Courses authorize 2,5/9,4, completion HTTP 966,6/1666,5, dispatch → provider PCM 1150,7/2094,9 мс. Узкие места наблюдаются в ожидании ответа и первого звука, отдельный выброс permission у G в роли кафе достиг 2677,1 мс. Разные часы не дают установить единую причинную долю. У пакета D3 reply → speak меньше во всех 13 парах. Пакет содержит несколько изменений, а COURSES_TURN_DISPATCH_REUSE действует до reply. Изолированный вклад флага этим сравнением не установлен. Эффект C4 неоднороден. Сохранить флаг выключенным по умолчанию и проверить безопасный выигрыш локальным повтором синхронной доставки, порядка и отката.

Дерево рабочего кода совпало с R1 9a9699363f56f083bd47c922d22a256fefa2733d362eb3d311925056496285b7, контроль A — 100ac0c4c567613a56ddcbad1a045f021945ea7a6fdbf4f0f96172898919ed80. Все 31 связанных исходника совпали. Проверка tail_progress.collect подтвердила привязки и цепочку закрытия. SQLite открыт только для чтения без WAL/SHM. Границы сверены с dispatch и billing_window. Сумма — общая учтённая верхняя граница, включая неизвестные расходы.

| Окно | Through | мкUSD |
| --- | ---: | ---: |
| W82 | 8420 | 2456572 |
| W83 | 8422 | 2456633 |
| W84 | 8428 | 2457257 |
| W85 | 8471 | 2470558 |
| W86 | 8493 | 2470987 |
| W87 | 8513 | 2471416 |
| W88 | 8537 | 2472319 |
| W89 | 8560 | 2473201 |
| W90 | 8583 | 2473617 |
| W91 | 8607 | 2474041 |
| W92 | 8632 | 2480331 |

W82 → W92: +23 759 мкUSD, итог 2,480331 USD, остаток до 10 USD 7,519669 USD. Приращения маршрутов G 8, F 8, X 6, tutor 55, memory 135, grader 0. Это числа запросов, счета отдельных провайдеров неизвестны.

## Повторение

Из корня проекта выполнить код. Вывод содержит только позиции, времена и агрегаты. Проверки источников и пробелов выполнены отдельно.

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD/scripts/course-pilot:$PWD/scripts/course-matrix-report" .venv/bin/python -B - <<'PY'
from pathlib import Path
import json,sqlite3,math
import tail_progress as t
from progress_snapshot import spans_for
from live_metrics import finite
p=Path.home()/".local/share/persea-tts-pilot/ll5/matrix3-r1"
d=t.collect(p,"93ac6cddd8926692a9d3c1cf803ac701bc098e9a2dcfd254926925bf40660755")
tail,plan,by,order,hist,rows,windows,active=d
assert len(windows)==10 and active is None
assert {s for b in tail["blocks"][:10] for s in b["slots"]}=={r["slot"] for r in rows}
allrows=hist+rows
sources=[p.parent/"matrix2"]*len(hist)+[p]*len(rows)
traces=set();voices=set();tt=[]
for r,src in zip(allrows,sources):
 env=json.loads((src/"results"/(r["slot"]+".json")).read_text())
 raw=json.loads(env["stdout"]);tr=raw.get("trace") or {};tt.append(tr)
 if tr.get("message"): traces.add(tr["message"])
 if tr.get("call") and tr.get("turn"): voices.add((tr["call"],tr["turn"]))
course1,voice1,_=spans_for(p.parent/"matrix2/spans.jsonl",traces,voices)
course2,voice2,_=spans_for(p/"spans.jsonl",traces,voices)
index={s:i+1 for i,s in enumerate(order)}
pairs={}
def delta(m,x,y):
 return (m[y]-m[x]) if finite(m.get(x)) and finite(m.get(y)) and m[y]>=m[x] else None
def fmt(x): return "-" if x is None else f"{x:.1f}"
out=[]
for r,tr,src in sorted(zip(allrows,tt,sources),key=lambda z:index[z[0]["slot"]]):
 c,v=(course1,voice1) if src.name=="matrix2" else (course2,voice2)
 m=r["marks"];v=v[(tr.get("call"),tr.get("turn"))];c=c[tr.get("message")]
 stages={s:[d for stage,_,d in v if stage==s] for s in ("permission","dispatch_permission")}
 stages.update({s:[d for stage,d,ok in c if stage==s and ok] for s in ("authorize","completion_http")})
 dis=[off for stage,off,_ in v if stage=="dispatch"];pcm=[off for stage,off,_ in v if stage=="provider_pcm"]
 prov=(min(pcm)-dis[0]) if len(dis)==1 and pcm and min(pcm)>=dis[0] else None
 ver=("D2" if src.name=="matrix2" else "D3") if r["version"]=="D" else "A"
 pair=pairs.setdefault(r["pair"],len(pairs)+1);c4=t.eligible_c4(r)
 vals=[delta(m,"submit","reply"),delta(m,"reply","speak"),delta(m,"speak","browserPCM"),delta(m,"submit","sound"),delta(m,"submit","content") if c4 else None]
 stagevals=[max(stages["permission"],default=None),max(stages["dispatch_permission"],default=None),max(stages["authorize"],default=None),max(stages["completion_http"],default=None),prov]
 out.append(dict(i=index[r["slot"]],pair=pair,ver=ver,p=r["profile"],k=r["kind"],l=r["lesson"],o=r["outcome"],s=r["semanticState"],a=r["acoustic"],c4=c4,vals=vals,stage=stagevals))
print("ROWS")
for r in out:
 print(f'| {r["i"]} | {r["pair"]} | {r["ver"]} | {r["p"]} | {r["k"][0]}/{r["l"][0]} | {r["o"]}/{r["s"]}/{r["a"]} | '+ " | ".join(fmt(x) for x in r["vals"]+r["stage"])+" |")
print("GROUPS")
def stats(vals):
 vals=sorted(x for x in vals if x is not None);n=len(vals)
 return (n,round((vals[(n-1)//2]+vals[n//2])/2,1),round(vals[math.ceil(.95*n)-1],1)) if n else (0,None,None)
for key in sorted({(r["ver"],r["p"],r["k"]) for r in out if r["i"]>3}):
 rs=[r for r in out if r["i"]>3 and (r["ver"],r["p"],r["k"])==key]
 vals=[r["vals"][4] for r in rs if r["c4"]]
 print(key,"n",len(rs),"C4",stats(vals),"<=2500",sum(x<=2500 for x in vals))
print("PAIRS")
for n in sorted({r["pair"] for r in out}):
 rs=[r for r in out if r["pair"]==n];a=[r for r in rs if r["ver"]=="A"];d=[r for r in rs if r["ver"]=="D3"]
 if a and d:
  aa,dd=a[0],d[0]
  dif=[round(y-x,1) if x is not None and y is not None else None for x,y in zip(aa["vals"],dd["vals"])]
  print(n,aa["p"],aa["k"],aa["l"],dif)
print("WINDOWS",[(w["snapshot"]["through"],w["snapshot"]["spent"]) for w in windows])
dbpath=(p/"cost.sqlite").resolve()
assert not Path(str(dbpath)+"-wal").exists() and not Path(str(dbpath)+"-shm").exists()
db=sqlite3.connect(dbpath.as_uri()+"?mode=ro&immutable=1",uri=True);db.execute("PRAGMA query_only=ON")
for i,w in enumerate([tail["opening"]]+[x["snapshot"] for x in windows]):
 counts=dict(db.execute("SELECT route,count(*) FROM dispatch WHERE rowid<=? AND state!='unsent' GROUP BY route",(w["last"],)).fetchall())
 bad=db.execute("SELECT count(*) FROM dispatch WHERE rowid<=? AND state IN ('reserved','dispatched')",(w["last"],)).fetchone()[0]
 billing=db.execute("SELECT count(*) FROM billing_window WHERE through_id=? AND router_micro+xai_bound=? AND covered=?",(w["through"],w["spent"],sum(w["counts"].values()))).fetchone()[0]
 assert counts=={k:v for k,v in w["counts"].items() if v} and bad==0 and billing==1,(i,bad,billing)
print("LEDGER",len(windows)+1,"boundaries matched")
print("ROUTES delta",{k:windows[-1]["snapshot"]["counts"].get(k,0)-tail["opening"]["counts"].get(k,0) for k in set(tail["opening"]["counts"])|set(windows[-1]["snapshot"]["counts"])})
from latency_block import tree_hash, ROOT, LL
from matrix_provision import FOLDERS
import hashlib
runtime=json.loads((p/"runtime-manifest.json").read_text())
assert tree_hash(ROOT,FOLDERS)==runtime["sourceTree"]
assert tree_hash(LL/"baseline-parity",FOLDERS)==runtime["parityTree"]
assert all(hashlib.sha256((ROOT/rel).read_bytes()).hexdigest()==h for rel,h in runtime["sourceHashes"].items())
print("SOURCE MATCH",len(runtime["sourceHashes"]))
print("D3 AND EXTERNAL STATS")
for label,rs in [("D3",[r for r in out if r["ver"]=="D3"]),("D3 external",[r for r in out if r["ver"]=="D3" and r["p"]!="L"])]:
 print(label,[stats([r["vals"][i] for r in rs]) for i in range(5)],[stats([r["stage"][i] for r in rs]) for i in range(5)])
print("STATS")
for k in range(5): print("stage",k,stats([r["stage"][k] for r in out]))
for k in range(5): print("browser",k,stats([r["vals"][k] for r in out]))

PY
```

Проверки документа из корня

```sh
.venv/bin/python -B workflow/check_sdd.py KnowledgeBase/SDD/changes/persea-courses-low-latency-dialogue
git diff --check
```
