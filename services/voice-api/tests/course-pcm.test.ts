import { test } from 'node:test'
import assert from 'node:assert/strict'
import { CoursePcm } from '../src/providers/course-pcm.ts'

test('5000 samples, hold until confirmed EOF, 24k bypass', async () => {
  const sizes: number[] = []
  const stream = new CoursePcm(async (buf, last) => {
    sizes.push(((last ? -1 : 1) * buf.length) / 2)
  })
  await stream.write(Buffer.alloc(4800), 24000)
  assert.deepEqual(sizes, [])
  await stream.write(Buffer.alloc(5200), 24000)
  assert.deepEqual(sizes, [2400, 2400])
  await stream.finish()
  assert.deepEqual(sizes, [2400, 2400, -200])
  await assert.rejects(stream.finish())
})
test('44.1k mono has one continuous phase, rejects aliases and preserves DC', async () => {
  const convert = async (input: Buffer, step: number) => {
    const chunks: Buffer[] = []
    const stream = new CoursePcm(async (buf) => {
      chunks.push(buf)
    })
    for (let i = 0; i < input.length; i += step) await stream.write(input.subarray(i, i + step), 44100)
    await stream.finish()
    return Buffer.concat(chunks)
  }
  const input = Buffer.alloc(88200)
  for (let i = 0; i < 44100; i++) input.writeInt16LE(5000 + 9000 * (i % 2 ? 1 : -1), 2 * i)
  const result = await convert(input, 438)
  assert.equal(result.length, 48000)
  assert.deepEqual(await convert(input, 88200), result)
  for (let i = 100; i < 23900; i++) assert.ok(Math.abs(result.readInt16LE(i * 2) - 5000) < 3)
})
test('no final packet on rate change, invalid bytes or missing EOF', async () => {
  const stream = new CoursePcm(async () => assert.fail())
  await assert.rejects(stream.write(Buffer.alloc(2), 48000))
  await assert.rejects(stream.write(Buffer.alloc(3), 24000))
  await stream.write(Buffer.alloc(4800), 24000)
  await assert.rejects(stream.write(Buffer.alloc(2), 44100))
})
