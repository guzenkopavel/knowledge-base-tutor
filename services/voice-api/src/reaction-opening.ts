// A hesitant sound can arrive as its own streaming group before the actual lead-in.
const hesitation = /^(?:м+(?:[-‑–]м+)*|хм+|эм+)(?:[.,!?…]+\s*|$)/iu;

export function isOpeningHesitation(text: string) {
  const phrase = text.trim();
  return hesitation.exec(phrase)?.[0] === phrase;
}

/** Return the untouched suffix, or undefined when the clip is not a standalone lead-in. */
export function afterReactionOpening(text: string, clip: string): string | undefined {
  const words = clip.toLowerCase().match(/[\p{L}\p{N}]+/gu);
  if (!words || clip.trimStart().startsWith('(')) return;
  // Only ну is optional; every word of the remaining opening must still match.
  const core = words[0] === 'ну' && words.length > 1 ? words.slice(1) : words;
  const prefix = core[0] === 'ну' ? '' : '(?:ну[\\s,‑–—-]+)?';
  const phrase = core.map(word => word.replace(/[её]/g, '[её]')).join('[\\s,‑–—-]+');
  const opening = new RegExp('^' + prefix + phrase + '(?:\\s*[.,!?…:;–—]+[.,!?…:;–—\\s]*|\\s*$)', 'iu');
  const start = text.trimStart();
  for (const candidate of [start, start.replace(hesitation, '')]) {
    const match = opening.exec(candidate);
    if (match) return candidate.slice(match[0].length);
  }
}
