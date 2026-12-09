import {bufferWindow, offsetPosition} from './navigation.js'

const api = `/api/books/${document.querySelector('#reader').dataset.bookId}`
const progressKey = `epub-reader-progress:${api}`
const bookmarkStatus = document.querySelector('#bookmark-status')
const bookmarkList = document.querySelector('#bookmarks')
const bookmarkAdd = document.querySelector('#bookmark-add')
const audio = document.querySelector('audio')
const start = document.querySelector('#start')
const buffer = document.querySelector('#buffer')
const status = document.querySelector('#status')
const connection = document.querySelector('#connection')
const voice = document.querySelector('#voice')
const chapter = document.querySelector('#chapter')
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

function syncProgress() {
  if (!pendingProgress || !navigator.onLine) return
  const progress = pendingProgress
  fetch(`${api}/progress`, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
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
  localStorage.setItem(progressKey, JSON.stringify(pendingProgress))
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
        const response = await fetch(`${api}/bookmarks/${bookmark.id}`, {method: 'DELETE'})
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
    const response = await fetch(`${api}/bookmarks`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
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
  buffer.textContent = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')} buffered ahead`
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
  const response = await fetch(`${api}/audio/${activeVoice}/${index}`, {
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
    if (autoplay) audio.play().catch(() => { status.textContent = 'Press Play to resume listening.' })
  }
  audio.src = clip.url
  audio.hidden = false
  status.textContent = ''
  return true
}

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
    if (wasPlaying) audio.play().catch(() => {})
  } finally {
    if (jumpRequest === controller) {
      jumpRequest = undefined
      updateTransport()
      fill()
    }
  }
}

voice.addEventListener('change', () => changePosition(current))
chapter.addEventListener('change', () => changePosition(Number(chapter.value)))
restartBook.addEventListener('click', () => changePosition(0))
restartChapter.addEventListener('click', () => changePosition(Number(chapter.value)))
back.addEventListener('click', () => jump(-30))
forward.addEventListener('click', () => jump(30))

audio.addEventListener('ended', () => {
  if (current + 1 >= book.clips) {
    save()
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
  if (!jumpRequest) pruneBuffer()
  showBuffer()
  // Refill in batches so hovering around the target does not trigger constant fetches.
  if (bufferedSeconds() < ahead - 10) fill()
  if (Date.now() - lastSaved > 2000) {
    save()
    lastSaved = Date.now()
  }
})
audio.addEventListener('pause', save)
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
  start.hidden = true
  updateTransport()
  status.textContent = 'Preparing audio…'
  fill()
}

start.addEventListener('click', beginListening)

try {
  const response = await fetch(api)
  if (!response.ok) throw new Error('Could not open the book.')
  book = await response.json()
  const local = JSON.parse(localStorage.getItem(progressKey) || '{}')
  const saved = (local.updated || 0) > (book.progress?.updated || 0) ? local : book.progress || {}
  if (saved === local) {
    pendingProgress = local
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
  const preferred = saved.voice || book.defaultVoice
  if (book.voices.some(item => item.id === preferred)) voice.value = preferred
  activeVoice = voice.value
  chapter.replaceChildren(...book.chapters.map(item => new Option(item.title, item.clip)))
  syncChapter()
  voice.disabled = false
  chapter.disabled = false
  bookmarkAdd.disabled = false
  showBookmarks()
  document.querySelector('#title').textContent = book.title
  start.textContent = current > 0 || resume > 0 ? 'Resume listening' : 'Start listening'
  start.disabled = false
  restartBook.disabled = false
  restartChapter.disabled = false
  showBuffer()
  if (saved.clip > 0 || saved.second > 0) beginListening()
} catch (error) {
  status.textContent = error.message
}
