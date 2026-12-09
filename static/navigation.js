// Move along the narration timeline, using each clip's actual audio length.
export async function offsetPosition(position, offset, count, durationFor) {
  let {clip, second} = position
  second += offset
  while (second < 0 && clip > 0) {
    second += await durationFor(--clip)
  }
  second = Math.max(0, second)
  while (true) {
    const duration = await durationFor(clip)
    if (second < duration || clip === count - 1) {
      return {clip, second: Math.min(second, duration)}
    }
    second -= duration
    clip++
  }
}
