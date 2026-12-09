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

// Keep whole clips that intersect the rolling window.
export function bufferWindow(clips, current, second, behind, ahead) {
  let first = current
  let backward = second
  while (backward < behind && clips.has(first - 1)) {
    backward += clips.get(--first).duration
  }
  let last = current - 1
  let forward = -second
  while (forward < ahead && clips.has(last + 1)) {
    forward += clips.get(++last).duration
  }
  return {first, last, forward: Math.max(0, forward)}
}
