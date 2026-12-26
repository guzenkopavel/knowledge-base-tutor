import { readFileSync } from "node:fs"
import { firstExample } from "../../apps/courses-web/tests/latency-memory-voice-logic.ts"

const text = JSON.parse(readFileSync(0, "utf8"))
if (typeof text !== "string" || text.length > 10000) process.exit(2)
const sentence = text.match(/(?:^|\s)([A-Z][A-Za-z ,\x27-]{8,115}[.!?])(?=\s|$)/)?.[1]
const weather = /\b(weather|rain|raining|rainy|sun|sunny|wind|windy|cloud|cloudy|snow|snowing|cold|warm|hot|temperature|today|tomorrow)\b/i
let accepted = false
try { firstExample(text); accepted = true } catch {}
console.log(JSON.stringify({ accepted, sentenceMatched: !!sentence,
  weatherTokenMatched: !!sentence && weather.test(sentence),
  wordCount: (text.match(/[A-Za-z]+(?:[\x27-][A-Za-z]+)*/g) ?? []).length,
  broaderWeatherHint: /\b(sky|breeze|sunshine|overcast|drizzle)\b/i.test(text) }))
