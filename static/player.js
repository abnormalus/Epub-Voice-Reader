import {bufferWindow, offsetPosition} from './navigation.js'
import {readPreferences} from './preferences.js'
import {readRecentPosition, saveRecentPosition} from './device.js'

const bookId = Number(document.querySelector('#reader').dataset.bookId)
const api = `/api/books/${bookId}`
const csrf = document.querySelector('meta[name="csrf-token"]')?.content
const securityHeaders = csrf ? {'X-CSRF-Token': csrf} : {}
const resumeDevice = new URLSearchParams(location.search).get('resume') === 'device'
function readerFetch(url, options) {
  return fetch(url, options).then(response => {
    if (response.status === 401) {
      location.reload()
      throw new Error('Sign-in required.')
    }
    return response
  })
}

const progressKey = `epub-reader-progress:${api}`
const bookmarkStatus = document.querySelector('#bookmark-status')
const bookmarkList = document.querySelector('#bookmarks')
const bookmarkAdd = document.querySelector('#bookmark-add')
const audio = document.querySelector('audio')
const playToggle = document.querySelector('#start')
const seek = document.querySelector('#seek')
const elapsed = document.querySelector('#elapsed')
const durationLabel = document.querySelector('#duration')
const buffer = document.querySelector('#buffer')
const status = document.querySelector('#status')
const connection = document.querySelector('#connection')
const voice = document.querySelector('#voice')
const chapter = document.querySelector('#chapter')
// The window is measured in audio seconds, independent of generation speed.
const ahead = 300
const behind = 120
let request, jumpRequest
let retry
const clips = new Map()
let book, current = 0, resume = 0, filling = false, started = false
let lastSaved = 0, pendingProgress, autoplay = true, activeVoice
const restartBook = document.querySelector('#restart-book')
const restartChapter = document.querySelector('#restart-chapter')
const back = document.querySelector('#back')
const forward = document.querySelector('#forward')

function updateTransport() {
  back.disabled = forward.disabled = !started || Boolean(jumpRequest)
  const playing = !audio.paused && !audio.ended
  playToggle.classList.toggle('is-playing', playing)
  playToggle.setAttribute('aria-label', playing ? 'Pause' : 'Play')
  playToggle.title = playing ? 'Pause' : 'Play'
}

function formatTime(seconds) {
  const whole = Math.floor(seconds)
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`
}

function updateTimeline() {
  const duration = Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : 0
  seek.disabled = !duration
  seek.max = duration || 1
  seek.value = duration ? audio.currentTime : 0
  seek.setAttribute('aria-valuetext', `${formatTime(Number(seek.value))} of ${formatTime(duration)}`)
  elapsed.textContent = formatTime(Number(seek.value))
  durationLabel.textContent = formatTime(duration)
}

function playAudio() {
  autoplay = true
  audio.play().then(() => { status.textContent = '' }).catch(() => {
    autoplay = false
    status.textContent = 'Press Play to resume listening.'
    updateTransport()
  })
}

function playbackWindow() {
  const second = resume || (audio.getAttribute('src') === clips.get(current)?.url ? audio.currentTime : 0)
  return bufferWindow(clips, current, second, behind, ahead)
}

function bufferedSeconds() {
  return playbackWindow().forward
}

function currentPosition() {
  return {clip: current, second: resume || audio.currentTime, voice: voice.value}
}

// Keep failed saves pending so a reconnect can sync the newest local position.
function syncProgress() {
  if (!pendingProgress || !navigator.onLine) return
  const progress = pendingProgress
  readerFetch(`${api}/progress`, {
    method: 'POST',
    headers: {'Content-Type': 'application/json', ...securityHeaders},
    body: JSON.stringify(progress),
    keepalive: true,
  }).then(response => {
    if (response.ok && pendingProgress === progress) pendingProgress = undefined
  }).catch(() => {})
}

function save(force = false, second) {
  if (force !== true && !clips.has(current)) return
  const position = currentPosition()
  if (second !== undefined) position.second = second
  pendingProgress = {...position, updated: Date.now()}
  if (started) saveRecentPosition(bookId, book.key, pendingProgress)
  try {
    localStorage.setItem(progressKey, JSON.stringify(pendingProgress))
  } catch {
    // The device cookie and server save can still work with storage disabled.
  }
  syncProgress()
}

function showBookmarks() {
  bookmarkList.replaceChildren()
  for (const bookmark of book.bookmarks) {
    const item = document.createElement('li')
    const jump = document.createElement('button')
    jump.type = 'button'
    jump.textContent = bookmark.label
    jump.addEventListener('click', () => {
      voice.value = bookmark.voice
      changePosition(bookmark.clip, bookmark.second)
    })
    const remove = document.createElement('button')
    remove.type = 'button'
    remove.textContent = 'Delete'
    remove.setAttribute('aria-label', `Delete bookmark ${bookmark.label}`)
    remove.addEventListener('click', async () => {
      remove.disabled = true
      try {
        const response = await readerFetch(`${api}/bookmarks/${bookmark.id}`, {method: 'DELETE', headers: securityHeaders})
        if (!response.ok && response.status !== 404) throw new Error()
        book.bookmarks = book.bookmarks.filter(item => item.id !== bookmark.id)
        showBookmarks()
        bookmarkStatus.textContent = 'Bookmark deleted.'
      } catch {
        bookmarkStatus.textContent = 'Could not delete the bookmark. Try again when connected.'
        remove.disabled = false
      }
    })
    item.append(jump, remove)
    bookmarkList.append(item)
  }
}

document.querySelector('#bookmark-form').addEventListener('submit', async event => {
  event.preventDefault()
  const name = document.querySelector('#bookmark-name')
  const label = name.value.trim() || chapter.selectedOptions[0].textContent
  bookmarkAdd.disabled = true
  try {
    const response = await readerFetch(`${api}/bookmarks`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json', ...securityHeaders},
      body: JSON.stringify({...currentPosition(), label: label.slice(0, 120)}),
    })
    if (!response.ok) throw new Error()
    book.bookmarks.unshift(await response.json())
    showBookmarks()
    name.value = ''
    bookmarkStatus.textContent = 'Bookmark saved.'
  } catch {
    bookmarkStatus.textContent = 'Could not save the bookmark. Try again when connected.'
  } finally {
    bookmarkAdd.disabled = false
  }
})

function showBuffer() {
  const seconds = Math.min(ahead, Math.floor(bufferedSeconds()))
  document.querySelector('#buffer-meter').value = seconds
  buffer.textContent = `${formatTime(seconds)} buffered ahead`
}

function discard(index) {
  URL.revokeObjectURL(clips.get(index).url)
  clips.delete(index)
}

function pruneBuffer() {
  const {first, last} = playbackWindow()
  for (const index of clips.keys()) {
    if (index < first || index > last) discard(index)
  }
}

async function loadClip(index, signal) {
  if (clips.has(index)) return clips.get(index)
  if (!navigator.onLine) throw new Error('This part has not been buffered. Reconnect to jump there.')
  const response = await readerFetch(`${api}/audio/${activeVoice}/${index}`, {
    signal: AbortSignal.any([signal, AbortSignal.timeout(60000)])
  })
  if (!response.ok) throw new Error('Could not generate audio.')
  const duration = Number(response.headers.get('X-Audio-Duration'))
  if (!(duration > 0)) throw new Error('Missing audio duration.')
  const blob = await response.blob()
  signal.throwIfAborted()
  if (!clips.has(index)) clips.set(index, {duration, url: URL.createObjectURL(blob)})
  return clips.get(index)
}

function playCurrent() {
  const clip = clips.get(current)
  if (!clip) return false
  audio.onloadedmetadata = () => {
    audio.onloadedmetadata = null
    if (resume > 0) audio.currentTime = Math.min(resume, audio.duration)
    resume = 0
    updateTimeline()
    if (autoplay) playAudio()
  }
  audio.src = clip.url
  status.textContent = ''
  return true
}

// Fetch one clip at a time and stop once the forward buffer reaches its target.
async function fill() {
  if (filling || jumpRequest || retry || !navigator.onLine || !started || bufferedSeconds() >= ahead) return
  filling = true
  const controller = new AbortController()
  request = controller
  try {
    while (!controller.signal.aborted && bufferedSeconds() < ahead) {
      let next = current
      while (clips.has(next)) next++
      if (next >= book.clips) break
      await loadClip(next, controller.signal)
      connection.textContent = ''
      showBuffer()
      if (next === current && !audio.getAttribute('src')) playCurrent()
    }
  } catch (error) {
    if (controller.signal.aborted) return
    connection.textContent = 'Cannot reach narration. Buffered audio is still available. Retrying…'
    retry = setTimeout(() => { retry = undefined; fill() }, 5000)
  } finally {
    filling = false
    if (controller.signal.aborted) fill()
  }
}

function syncChapter() {
  chapter.value = String(book.chapters.findLast(item => item.clip <= current).clip)
}

// Cancel work tied to the old position before changing the clip or voice.
function changePosition(index, second = 0, preserveBuffer = false) {
  request?.abort()
  jumpRequest?.abort()
  jumpRequest = undefined
  clearTimeout(retry)
  retry = undefined
  const sameVoice = activeVoice === voice.value
  activeVoice = voice.value
  if (!sameVoice || (!preserveBuffer && !clips.has(index))) {
    for (const index of clips.keys()) discard(index)
  }
  audio.onloadedmetadata = null
  audio.removeAttribute('src')
  audio.load()
  current = index
  resume = second
  pruneBuffer()
  syncChapter()
  save(true, second)
  showBuffer()
  updateTransport()
  if (started && !playCurrent()) status.textContent = 'Preparing audio…'
  fill()
}

async function jump(offset) {
  if (jumpRequest) return
  const controller = new AbortController()
  const position = currentPosition()
  const wasPlaying = !audio.paused
  jumpRequest = controller
  request?.abort()
  updateTransport()
  audio.pause()
  try {
    const destination = await offsetPosition(position, offset, book.clips, async index => {
      return (await loadClip(index, controller.signal)).duration
    })
    controller.signal.throwIfAborted()
    autoplay = wasPlaying
    changePosition(destination.clip, destination.second, true)
  } catch (error) {
    if (controller.signal.aborted) return
    status.textContent = error.message
    if (wasPlaying) playAudio()
  } finally {
    if (jumpRequest === controller) {
      jumpRequest = undefined
      updateTransport()
      fill()
    }
  }
}

const findStatus = document.querySelector('#find-status')
const findResults = document.querySelector('#find-results')
const findSubmit = document.querySelector('#find-submit')

document.querySelector('#find-form').addEventListener('submit', async event => {
  event.preventDefault()
  const query = document.querySelector('#find-query').value.trim()
  if (!query || findSubmit.disabled) return
  findSubmit.disabled = true
  findResults.replaceChildren()
  findStatus.textContent = 'Searching ahead…'
  const from = current + (currentPosition().second > 0 ? 1 : 0)
  const params = new URLSearchParams({q: query, from})
  try {
    const response = await readerFetch(`${api}/find?${params}`, {signal: AbortSignal.timeout(15000)})
    if (!response.ok) throw new Error()
    const {results} = await response.json()
    findStatus.textContent = results.length
      ? `${results.length} ${results.length === 1 ? 'match' : 'matches'} ahead.`
      : 'No matches ahead from that position.'
    for (const result of results) {
      const item = document.createElement('li')
      const button = document.createElement('button')
      button.type = 'button'
      button.textContent = `Jump to ${result.title}`
      button.addEventListener('click', () => {
        changePosition(result.clip)
        if (!started) beginListening()
        findStatus.textContent = `Moved to ${result.title}.`
        playToggle.focus()
      })
      item.append(button)
      if (result.excerpt) {
        const excerpt = document.createElement('p')
        excerpt.textContent = result.excerpt
        item.prepend(excerpt)
      }
      findResults.append(item)
    }
  } catch {
    findStatus.textContent = 'Could not search the book. Try again when connected.'
  } finally {
    findSubmit.disabled = false
  }
})

voice.addEventListener('change', () => changePosition(current))
chapter.addEventListener('change', () => changePosition(Number(chapter.value)))
restartBook.addEventListener('click', () => changePosition(0))
restartChapter.addEventListener('click', () => changePosition(Number(chapter.value)))
back.addEventListener('click', () => jump(-30))
forward.addEventListener('click', () => jump(30))

audio.addEventListener('ended', () => {
  if (current + 1 >= book.clips) {
    save()
    updateTransport()
    status.textContent = 'End of book.'
    return
  }
  current++
  resume = 0
  autoplay = true
  pruneBuffer()
  syncChapter()
  if (!playCurrent()) {
    audio.removeAttribute('src')
    audio.load()
    status.textContent = 'Preparing the next passage…'
  }
  save(true, 0)
  showBuffer()
  fill()
})
audio.addEventListener('timeupdate', () => {
  updateTimeline()
  if (!jumpRequest) pruneBuffer()
  showBuffer()
  // Refill in batches so hovering around the target does not trigger constant fetches.
  if (bufferedSeconds() < ahead - 10) fill()
  if (Date.now() - lastSaved > 2000) {
    save()
    lastSaved = Date.now()
  }
})
audio.addEventListener('play', () => {
  updateTransport()
  save()
})
audio.addEventListener('pause', () => {
  updateTransport()
  save()
})
audio.addEventListener('emptied', updateTimeline)
seek.addEventListener('input', () => {
  if (!seek.disabled) audio.currentTime = Number(seek.value)
})
seek.addEventListener('change', () => save())
window.addEventListener('pagehide', save)
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'hidden') save()
})
window.addEventListener('offline', () => {
  connection.textContent = 'Offline. Playing from the buffer while audio is available.'
})
window.addEventListener('online', () => {
  connection.textContent = ''
  clearTimeout(retry)
  retry = undefined
  syncProgress()
  fill()
})

function beginListening() {
  started = true
  autoplay = true
  updateTransport()
  status.textContent = 'Preparing audio…'
  fill()
}

playToggle.addEventListener('click', () => {
  if (!started) beginListening()
  else if (!audio.paused && !audio.ended) {
    autoplay = false
    audio.pause()
  } else if (audio.readyState > 0 && audio.getAttribute('src')) {
    playAudio()
  } else {
    autoplay = true
    fill()
  }
})

try {
  const response = await readerFetch(api)
  if (!response.ok) throw new Error('Could not open the book.')
  book = await response.json()
  let local
  try {
    local = JSON.parse(localStorage.getItem(progressKey))
  } catch {
    local = null
  }
  const last = readRecentPosition(bookId, book.key)
  const device = last &&
    Number.isInteger(last.clip) && last.clip >= 0 && last.clip < book.clips &&
    Number.isFinite(last.second) && last.second >= 0 && last.second <= 600 ? last : null
  const ownPosition = (device?.updated || 0) > (local?.updated || 0) ? device : local
  const localIsNewer = (ownPosition?.updated || 0) > (book.progress?.updated || 0)
  const saved = (resumeDevice && device) || (localIsNewer && ownPosition) || book.progress || {}
  if (saved === ownPosition && localIsNewer) {
    pendingProgress = ownPosition
    syncProgress()
  }
  current = Math.min(saved.clip || 0, book.clips - 1)
  resume = saved.second || 0
  const groups = new Map()
  for (const item of book.voices) {
    if (!groups.has(item.group)) {
      const group = document.createElement('optgroup')
      group.label = item.group
      groups.set(item.group, group)
    }
    groups.get(item.group).append(new Option(item.label, item.id))
  }
  voice.replaceChildren(...groups.values())
  const preferred = [saved.voice, readPreferences().voice, book.defaultVoice]
    .find(candidate => book.voices.some(item => item.id === candidate))
  if (preferred) voice.value = preferred
  activeVoice = voice.value
  chapter.replaceChildren(...book.chapters.map(item => new Option(item.title, item.clip)))
  syncChapter()
  voice.disabled = false
  chapter.disabled = false
  bookmarkAdd.disabled = false
  findSubmit.disabled = false
  showBookmarks()
  document.querySelector('#title').textContent = book.title
  playToggle.disabled = false
  restartBook.disabled = false
  restartChapter.disabled = false
  showBuffer()
  if ((resumeDevice && device) || saved.clip > 0 || saved.second > 0) beginListening()
} catch (error) {
  status.textContent = error.message
}
