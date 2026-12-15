// UTF-16 code units, as used by Zod and the browser. Mirrored by voice_input.limits.
export const MAX_UTTERANCE_CHARS = 65_536;
export const MAX_VOICE_MESSAGE_BYTES = 1_048_576;
export const MAX_PENDING_INPUT_CHARS = 131_072;
export const MAX_LLM_CONTEXT_CHARS = 196_608;
export const INPUT_TOO_LONG = 'Реплика слишком длинная для одного запроса. Разделите рассказ на несколько частей: обрезанный текст не отправлен.';
