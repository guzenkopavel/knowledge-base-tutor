export type Point = { time: number; position: number }

// The source is a piecewise linear motion in model seconds and metres.
export function motionAt(points: Point[], time: number): { position: number; distance: number } {
  if (!points.length) return { position: 0, distance: 0 }
  let distance = 0
  for (let i = 1; i < points.length; i++) {
    const a = points[i - 1], b = points[i]
    const fraction = Math.max(0, Math.min(1, (time - a.time) / (b.time - a.time)))
    if (time <= b.time) return {
      position: a.position + (b.position - a.position) * fraction,
      distance: distance + Math.abs(b.position - a.position) * fraction,
    }
    distance += Math.abs(b.position - a.position)
  }
  return { position: points[points.length - 1].position, distance }
}

export function distancePoints(points: Point[]): Point[] {
  let distance = 0
  return points.map((p, i) => {
    if (i) distance += Math.abs(p.position - points[i - 1].position)
    return { time: p.time, position: distance }
  })
}

export function validMotion(points: Point[]): boolean {
  return points.length >= 2 && points.every((p, i) =>
    Number.isFinite(p.time) && Number.isFinite(p.position) && p.time >= 0 &&
    (!i || p.time > points[i - 1].time))
}

export function stepTime(points: Point[], time: number, direction: -1 | 1): number {
  if (direction === 1) return points.find(p => p.time > time)?.time ?? points.at(-1)?.time ?? 0
  return [...points].reverse().find(p => p.time < time)?.time ?? points[0]?.time ?? 0
}
