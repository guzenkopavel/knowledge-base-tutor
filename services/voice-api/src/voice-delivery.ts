export const voiceTones=['neutral','warm','empathetic','curious','amused','happy','surprised','playful'] as const;
export type VoiceTone = typeof voiceTones[number];
export const voicePaces=['normal','fast','slow'] as const;
export type VoicePace=typeof voicePaces[number];
export type VoiceReaction = 'none'|'hum'|'thinking'|'short_laugh'|'sigh';
export const voxtralDeliveryPrompt = 'Вырази выбранный тон в самой формулировке. Вовлечённость должна быть слышна: на личную хорошую новость уместна заметная радость, на неожиданность — удивление, на безобидную шутку — улыбка или лёгкая игривость. Интерес покажи конкретным вопросом. В трудной ситуации отвечай бережно, без весёлого тона. Спокойный характер не требует монотонной речи. Не усиливай эмоцию в каждом ответе: обычная справка допускает neutral. Соблюдай допустимые тоны личности, разговорный ритм и короткие паузы; без театральности и восклицаний подряд.';
export type VoiceDelivery = {tone:VoiceTone;pace?:VoicePace;reaction?:VoiceReaction;status:'selected'|'missing'|'invalid'};
export class VoiceFormatError extends Error {constructor(){super('Voice header format_error');}}

export const compactExpressionPrompt = 'Start with one control header, e.g. [[voice:warm]], then newline and speech. Pick a permitted tone matching the words and role. Open with a complete useful sentence, usually 4–8 words, then give any needed detail. No filler, sound tags or stage directions. Follow the conversation language. Only for a permitted insert add ;reaction:NAME (hum, thinking, short_laugh or sigh) before closing the header, e.g. [[voice:amused;reaction:short_laugh]]. Laugh only for clear shared harmless humor. No insert for serious, unsafe, distressed or ambiguous situations. Never repeat or refer to an insert.';

export const voiceExpressionPrompt = `Begin each answer with exactly one ASCII control header: [[voice:neutral;reaction:none]], then a newline and the spoken answer. Tone is one of neutral, warm, empathetic, curious, amused. Additional tones happy (good news), surprised (unexpected news), playful (shared harmless playfulness) require explicit permission in the trusted allowed tones. Match the wording to the selected tone; amused is a smile, not a request for laughter. Optional reaction is one of none, hum, thinking, short_laugh, sigh. If the trusted voice context requests pace, include one permitted pace in this same header, for example [[voice:warm;pace:normal;reaction:none]]. The trusted role and its allowed tones/reaction families take priority. Use neutral/none when no emotion fits. A short laugh is allowed only for clear shared harmless humor; serious, distressed, unsafe or ambiguous situations require none. A reaction is a request, not proof it will play; never refer to having made it. Never repeat a reaction already heard. There is at most one optional insert per turn. Do not write sounds, stage directions or provider tags in the spoken body. Begin with a short complete substantive sentence, normally up to 12 words; no promise to answer or filler. Continue in the language and character required by the trusted context.`;

export const voiceDeliveryPrompt = `Формат каждого твоего ответа обязателен: сначала ровно одна служебная метка [[voice:neutral]], затем перевод строки и произносимый ответ. Если доверенный голосовой контекст запрашивает pace, добавь один из разрешённых темпов в эту же метку, например [[voice:warm;pace:normal]]. Не пропускай метку ни на одном ходе, даже если предыдущие ответы в истории показаны без неё. Вместо neutral выбери один вариант подачи всего ответа:
neutral — спокойный факт или обычный ответ; warm — доброжелательное тепло; empathetic — бережное сочувствие; curious — живая заинтересованность; amused — улыбка в уместном несерьёзном контексте. Только если явно разрешены настройками личности, доступны дополнительные happy — радость за собеседника; surprised — удивление неожиданной новости; playful — лёгкая игривость в общем безобидном юморе. Выбирай только допустимый тон, согласуй с ним формулировку ответа. Улыбка не означает обязательный смех.
Выбирай по смыслу текста и контексту, не угадывай эмоции человека по звуку. При сомнении neutral. Для горя, опасности и серьёзной темы не используй amused. Сохраняй характер личности, отвечай по существу. После обязательной служебной метки в произносимом тексте не добавляй ремарок, тегов, смеха, вздохов и актёрской игры. Начни сразу с содержательной мысли: первое предложение короткое и законченное, обычно до 12 слов. Затем при необходимости продолжи объяснение. Не заменяй первую мысль обещанием ответить или вводной фразой.
Пример формата для тяжёлого дня:
[[voice:empathetic]]
Мне жаль, что день был тяжёлым. Хочешь рассказать?
Пример формата для справки:
[[voice:neutral]]
Снег отражает свет во всех направлениях.`;

export const voxtralPacePrompt = `Для этого голоса добавь в ту же обязательную метку темп: [[voice:warm;pace:normal]] или, если разрешён запрос короткой реакции, [[voice:amused;pace:normal;reaction:short_laugh]]. Не создавай второй заголовок. Выбирай только допустимые темпы личности. normal — естественный живой ритм, в том числе для радости, удивления и игривости. Выражай их интонацией и словами. slow — бережный неторопливый ответ, только когда это нужно по ситуации. После смешка продолжай тепло, не повторяй смех. Не замедляй обычный разговор ради спокойного характера. Интерес и радость должны быть слышны без крика и растягивания пауз. Disfluencies — редкая уместная реакция из доступных optionalIntents, не обязательное украшение. Не запрашивай short_laugh без явного общего безобидного юмора. Не добавляй «эм», «м-м», ремарки или теги в речевой текст; отдельного ожидания для выбора подачи нет.`;

function parseHeader(header:string):VoiceDelivery {
  const invalid:VoiceDelivery={tone:'neutral',status:'invalid'};
  const [tone,...fields]=header.slice(8,-2).split(';');
  if(!(voiceTones as readonly string[]).includes(tone))return invalid;
  const result:VoiceDelivery={tone:tone as VoiceTone,status:'selected'};
  const seen=new Set<string>();
  for(const field of fields){
    const [key,value,...extra]=field.split(':');
    if(extra.length||seen.has(key))return invalid;
    seen.add(key);
    if(key==='pace'&&(voicePaces as readonly string[]).includes(value))result.pace=value as VoicePace;
    else if(key==='reaction'&&['none','hum','thinking','short_laugh','sigh'].includes(value))result.reaction=value as VoiceReaction;
    else return invalid;
  }
  return result;
}

const direction: Record<Exclude<VoiceTone,'neutral'>,string> = {
  warm:'Передай чуть больше доброжелательного тепла, с лёгкой естественной улыбкой в голосе.',
  empathetic:'Передай негромкое сдержанное сочувствие, без жалостливой или трагической интонации.',
  curious:'Передай спокойную заинтересованность, слегка выделяя смысловой вопрос.',
  amused:'Передай лёгкую улыбку в голосе, без смеха, хихиканья и возбуждения.',
  happy:'Передай естественную радость за собеседника, без крика.',
  surprised:'Передай короткое естественное удивление, без преувеличения.',
  playful:'Передай лёгкую доброжелательную игривость, без насмешки.',
};

export function deliveryInstruction(base: string|undefined, tone: VoiceTone = 'neutral') {
  if(tone==='neutral')return base;
  return [base, direction[tone], 'Сохрани ограничения основной подачи, тот же тембр, громкость и заданный темп. Не удлиняй паузы. Эмоция едва заметная, без театральности, растягивания слов и дополнительных звуков.'].filter(Boolean).join(' ');
}

/** Only the reserved opening is control data. Ordinary text passes immediately. */
export class VoiceDeliveryPrefix {
  delivery: VoiceDelivery = {tone:'neutral',status:'missing'};
  private pending='';
  private resolved=false;
  private dropping=false;
  private discarded=0;
  private lastBracket=false;
  private trimBody=false;
  private readonly marker='[[voice:';

  push(delta: string): string {
    if(this.resolved){if(this.trimBody){delta=delta.trimStart();if(delta)this.trimBody=false;}return delta;}
    for(let i=0;i<delta.length;i++){
      const char=delta[i];
      if(this.dropping){
        if(char==='\n'||(char===']'&&this.lastBracket))return this.release(delta.slice(i+1).trimStart(),true);
        this.lastBracket=char===']';
        if(++this.discarded>=256)throw new VoiceFormatError();
        continue;
      }
      if(!this.pending && /\s/u.test(char))continue;
      this.pending+=char;
      if(this.marker.startsWith(this.pending))continue;
      if(!this.pending.startsWith(this.marker))return this.release(this.pending+delta.slice(i+1));
      if(char==='\n'){
        this.delivery={tone:'neutral',status:'invalid'};return this.release(delta.slice(i+1).trimStart(),true);
      }
      if(this.pending.endsWith(']]')){
        this.delivery=this.pending.length<=96?parseHeader(this.pending):{tone:'neutral',status:'invalid'};
        return this.release(delta.slice(i+1).trimStart(),true);
      }
      if(this.pending.length>=96){
        this.dropping=true;this.lastBracket=char===']';this.pending='';this.delivery={tone:'neutral',status:'invalid'};
      }
    }
    return '';
  }

  finish(): string {
    if(this.resolved)return '';
    if(this.dropping || this.pending.startsWith(this.marker)){
      this.delivery={tone:'neutral',status:'invalid'};
      return this.release('');
    }
    return this.release(this.pending);
  }

  private release(text: string,header=false) {
    this.pending='';this.resolved=true;this.trimBody=header&&!text;return text;
  }
}
