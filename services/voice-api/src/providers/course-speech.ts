import { voiceMark } from '../course-timing.ts'
import { readConfig } from '../config.ts'
import { ttsProvider } from './tts.ts'
import type { Ceiling, Dispatch, PilotLedger } from './pilot-ledger.ts'
import type { SpeechChunk } from './types.ts'

export type Cloud = 'G' | 'X' | 'F'
export type Phrase = {
  text: string
  language: 'en' | 'ru'
  signal: AbortSignal
  authorize: () => Promise<void>
  onAudio: (chunk: SpeechChunk) => Promise<void>
}
export type CourseStream = (phrase: Phrase) => Promise<void>
export type PilotSettings = {
  openrouter?: string
  xai?: string
  fishVoice?: string
  googleRoute: 'google-vertex/global' | 'google-ai-studio'
  profiles: Partial<Record<Cloud, Ceiling>>
}
export const models = {
  G: 'google/gemini-3.8-flash-lite-tts',
  X: 'grok-voice-tts',
  F: 'fish-audio/s3-pro:free',
} as const

export function courseSpeech(settings: PilotSettings, ledger: PilotLedger, network: typeof fetch = fetch) {
  const configs = new Map<string, ReturnType<typeof readConfig>>()
  for (const code of ['G', 'X', 'F'] as const) {
    if (!settings.profiles[code]) continue
    if (code === 'X' ? !settings.xai : !settings.openrouter) throw Error('Missing pilot access')
    if (code === 'F' && !settings.fishVoice) throw Error('Missing approved catalog voice')
    for (const language of ['en', 'ru']) {
      const config = readConfig(
        code === 'X'
          ? {
              TTS_PROVIDER: 'grok',
              XAI_API_KEY: settings.xai,
              GROK_TTS_VOICE: 'carina',
              GROK_TTS_LANGUAGE: language,
              GROK_TTS_SPEED: '1',
              GROK_TTS_LATENCY: '1',
            }
          : {
              TTS_PROVIDER: 'openrouter',
              OPENROUTER_API_KEY: settings.openrouter,
              OPENROUTER_TTS_MODEL: models[code],
              OPENROUTER_TTS_VOICE: code === 'G' ? 'Sulafat' : settings.fishVoice,
              OPENROUTER_TTS_INSTRUCTION:
                'Read only the supplied text verbatim in ' +
                (language === 'ru' ? 'Russian' : 'English') +
                '. Use a calm, clear A1 teaching pace. Do not add or translate words.',
            },
      )
      configs.set(code + language, Object.freeze(config))
    }
  }
  return (code: Cloud, owner: string, next: () => Dispatch): CourseStream =>
    async (phrase) => {
      const { signal, language, authorize, onAudio } = phrase
      const text = phrase.text.trim()
      const config = configs.get(code + language)
      if (!config || !text || /[<>\[\]]/u.test(text)) throw Error('Unsupported pilot input')
      const url = code === 'X' ? 'https://api.x.ai/v1/tts' : 'https://openrouter.ai/api/v1/audio/speech'
      const start = performance.now()
      let dispatch: Dispatch | undefined
      let first: number | null = null
      let status = 0,
        rate = 0,
        samples = 0
      let used = false,
        admitted = false
      const fetcher: typeof fetch = async (target, init) => {
        if (
          used ||
          target !== url ||
          init?.method !== 'POST' ||
          typeof init.body !== 'string' ||
          !init.signal
        )
          throw Error('Unexpected speech dispatch')
        used = true
        const body = JSON.parse(init.body)
        const expected = code === 'G' ? settings.googleRoute : 'fish-audio'
        if (
          code === 'X'
            ? body.text !== text || body.language !== language || body.voice_id !== 'carina'
            : body.input !== text ||
              body.model !== models[code] ||
              body.provider?.allow_fallbacks !== false ||
              body.provider.only?.length !== 1 ||
              body.provider.only[0] !== expected
        )
          throw Error('Speech mismatch')
        init.signal.throwIfAborted()
        const key = next()
        const charge = ledger.reserve(key, code, settings.profiles[code]!, Buffer.byteLength(init.body))
        dispatch = key
        try {
          const check = performance.now()
          await authorize()
          voiceMark('dispatch_permission', check)
          signal.throwIfAborted()
          init.signal.throwIfAborted()
          charge.dispatch()
          admitted = true
        } catch (error) {
          charge.release()
          throw error
        }
        let response: Response | undefined
        try {
          const sent = performance.now()
          voiceMark('dispatch')
          response = await network(url, { ...init, redirect: 'error' })
          voiceMark('headers', sent)
          status = response.status
          return response
        } finally {
          charge.unknown(response)
        }
      }
      const provider = ttsProvider(config, { fetcher, googleRoute: settings.googleRoute })
      let ended = false
      const session = await provider.openSpeech({
        key: provider.key!,
        model: provider.model,
        url: provider.url,
        voice: provider.voice,
        language,
        owner,
        signal,
        firstAudioRetryMs: 0,
        trace: (event, detail) => {
          if (event === 'tts.budget' && detail?.phase === 'dispatch' && typeof detail.durationMs === 'number')
            voiceMark('slot', performance.now() - Math.max(0, detail.durationMs))
          if (event === 'tts.budget' && detail?.phase === 'release') voiceMark('release')
          if (event === 'tts.first_pcm') voiceMark('provider_pcm')
        },
        onAudio: async (chunk) => {
          first ??= Math.round(performance.now() - start)
          rate = chunk.sampleRate
          samples += Buffer.byteLength(chunk.pcm, 'base64') / 2
          await onAudio(chunk)
        },
        onSegmentEnd: () => {
          ended = true
        },
      })
      try {
        session.append(text)
        await session.finish()
        signal.throwIfAborted()
        if (!ended || !used) throw Error('Incomplete synthesis')
      } catch (error) {
        if (dispatch) {
          const outcome = signal.aborted
            ? 'cancelled'
            : !admitted
              ? 'denied'
              : error instanceof Error && error.name === 'TimeoutError'
                ? 'timeout'
                : status === 401 || status === 403
                  ? 'access'
                  : status === 402
                    ? 'payment'
                    : status === 429
                      ? 'quota'
                      : status >= 400
                        ? 'provider'
                        : error instanceof Error && /PCM|audio format/i.test(error.message)
                          ? 'format'
                          : 'network'
          ledger.record(
            dispatch,
            outcome,
            [...text].length,
            first,
            Math.round(performance.now() - start),
            rate,
            samples,
          )
        }
        throw error
      } finally {
        session.close()
      }
      if (dispatch)
        ledger.record(
          dispatch,
          'ok',
          [...text].length,
          first,
          Math.round(performance.now() - start),
          rate,
          samples,
        )
    }
}
