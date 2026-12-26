export type Turn = {
  id: number;
  signal: AbortSignal;
};

export class TurnGate {
  private nextId = 0;
  private current?: { id: number; controller: AbortController };

  begin(): Turn {
    const previous = this.current;
    const id = ++this.nextId;
    const controller = new AbortController();
    this.current = { id, controller };
    previous?.controller.abort();
    return { id, signal: controller.signal };
  }

  // Only the addressed output may release the active turn. Detach before
  // aborting: an abort listener can synchronously start the next output.
  cancel(expected = this.current?.id): number {
    const current = this.current;
    if (!current || expected !== current.id) return 0;
    this.current = undefined;
    current.controller.abort();
    return current.id;
  }

  isActive(id: number): boolean {
    return this.current?.id === id && !this.current.controller.signal.aborted;
  }
}

export function splitSentences(text: string): string[] {
  const result: string[] = [];
  let start = 0;

  for (let index = 0; index < text.length; index += 1) {
    const character = text[index];
    const next = text[index + 1];
    const previous = text[index - 1];

    const sentencePunctuation = character === '!' || character === '?' || character === '…';
    const decimalSafePeriod =
      character === '.' &&
      !((previous && /\d/.test(previous)) && (next && /\d/.test(next)));

    if (!sentencePunctuation && !decimalSafePeriod) continue;
    if (next && !/\s/.test(next)) continue;

    const sentence = text.slice(start, index + 1).trim();
    if (sentence) result.push(sentence);
    start = index + 1;
  }

  const remainder = text.slice(start).trim();
  if (remainder) result.push(remainder);

  return result;
}

// Keep a trailing period until the next character distinguishes a boundary from
// a decimal or abbreviation. Subsequent requests group sentences for prosody.
export class SpeechGroups {
  private buffer = '';
  private size = 0;
  private first = true;

  push(delta: string): string[] {
    this.buffer += delta.slice(0, 4000 - this.size);
    this.size += Math.min(delta.length, 4000 - this.size);
    const groups: string[] = [];
    while (this.buffer) {
      let cut = 0;
      for (const match of this.buffer.matchAll(/[.!?…]+[»”"')\]]*(?=\s)/g)) {
        const end = match.index! + match[0].length;
        if (match[0] === '.' && /(?:\b[A-Z]|(?<!\p{L})[А-ЯЁ]|(?<!\p{L})(?:г|ул|им|т|д|е|п|см|рис|руб|напр|т\.д|т\.п))\.$/iu.test(this.buffer.slice(0, end))) continue;
        if (this.first || end >= 160) { cut = end; break; }
      }
      if (!cut && this.buffer.length > 300) {
        const breaks = [...this.buffer.slice(0, 300).matchAll(/\s+/g)];
        cut = breaks.at(-1)?.index ?? 0;
      }
      if (!cut) break;
      const group = this.buffer.slice(0, cut).trim();
      this.buffer = this.buffer.slice(cut).trimStart();
      if (group) { groups.push(group); this.first = false; }
    }
    return groups;
  }

  finish(): string[] {
    const last = this.buffer.trim();
    this.buffer = '';
    return last ? [last] : [];
  }
}
