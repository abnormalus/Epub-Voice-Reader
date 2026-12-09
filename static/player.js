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
const target = 300
let request
let retry
const clips = new Map()
let book, current = 0, resume = 0, filling = false, started = false
let lastSaved = 0, pendingProgress

function bufferedSeconds() {
  let seconds = 0
  for (const [index, clip] of clips) {
    if (index >= current) seconds += clip.duration
  }
  return Math.max(0, seconds - audio.currentTime)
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
  const seconds = Math.floor(bufferedSeconds())
  buffer.textContent = `Buffered ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')} · Target 5:00`
}

async function fill() {
  if (filling || retry || !navigator.onLine || !started || bufferedSeconds() >= target) return
  filling = true
  const controller = new AbortController()
  request = controller
  try {
    while (!controller.signal.aborted && bufferedSeconds() < target) {
      let next = current
      while (clips.has(next)) next++
      if (next >= book.clips) break
      const response = await fetch(`${api}/audio/${voice.value}/${next}`, {
        signal: AbortSignal.any([controller.signal, AbortSignal.timeout(60000)])
      })
      if (!response.ok) throw new Error('Could not generate audio.')
      const duration = Number(response.headers.get('X-Audio-Duration'))
      if (!(duration > 0)) throw new Error('Missing audio duration.')
      const blob = await response.blob()
      if (controller.signal.aborted) break
      clips.set(next, {duration, url: URL.createObjectURL(blob)})
      connection.textContent = ''
      showBuffer()
      if (next === current && !audio.getAttribute('src')) {
        audio.src = clips.get(current).url
        if (resume > 0) {
          audio.onloadedmetadata = () => {
            audio.onloadedmetadata = null
            audio.currentTime = Math.min(resume, audio.duration)
            resume = 0
          }
        }
        audio.hidden = false
        status.textContent = ''
        audio.play().catch(() => { status.textContent = 'Press Play to listen.' })
      }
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

function changePosition(index, second = 0) {
  request?.abort()
  clearTimeout(retry)
  retry = undefined
  for (const clip of clips.values()) URL.revokeObjectURL(clip.url)
  clips.clear()
  audio.onloadedmetadata = null
  audio.removeAttribute('src')
  audio.load()
  current = index
  resume = second
  syncChapter()
  save(true)
  showBuffer()
  if (started) {
    status.textContent = 'Preparing audio…'
    fill()
  }
}

voice.addEventListener('change', () => changePosition(current))
chapter.addEventListener('change', () => changePosition(Number(chapter.value)))

audio.addEventListener('ended', () => {
  if (current + 1 >= book.clips) {
    save()
    status.textContent = 'End of book.'
    return
  }
  URL.revokeObjectURL(clips.get(current).url)
  clips.delete(current)
  current++
  syncChapter()
  const next = clips.get(current)
  if (next) {
    audio.src = next.url
    audio.play().catch(() => { status.textContent = 'Press Play to listen.' })
  } else {
    audio.removeAttribute('src')
    audio.load()
    status.textContent = 'Preparing the next passage…'
  }
  save(true, 0)
  showBuffer()
  fill()
})
audio.addEventListener('timeupdate', () => {
  showBuffer()
  // Refill in batches so hovering around the target does not trigger constant fetches.
  if (bufferedSeconds() < target - 10) fill()
  if (Date.now() - lastSaved > 2000) {
    save()
    lastSaved = Date.now()
  }
})
audio.addEventListener('pause', save)
window.addEventListener('pagehide', save)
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

start.addEventListener('click', () => {
  started = true
  start.hidden = true
  status.textContent = 'Preparing audio…'
  fill()
})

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
  chapter.replaceChildren(...book.chapters.map(item => new Option(item.title, item.clip)))
  syncChapter()
  voice.disabled = false
  chapter.disabled = false
  bookmarkAdd.disabled = false
  showBookmarks()
  document.querySelector('#title').textContent = book.title
  start.textContent = current > 0 || resume > 0 ? 'Resume listening' : 'Start listening'
  start.disabled = false
  showBuffer()
} catch (error) {
  status.textContent = error.message
}
