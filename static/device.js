// These cookies identify preferences and the last position in this browser only.
const preferenceCookie = 'epub_reader_preferences'
const positionCookie = 'epub_reader_recent'
const recentLimit = 6
const maxAge = 60 * 60 * 24 * 365

function readCookie(name) {
  const prefix = `${name}=`
  const cookie = document.cookie.split(';').map(value => value.trim())
    .find(value => value.startsWith(prefix))
  try {
    return cookie ? JSON.parse(decodeURIComponent(cookie.slice(prefix.length))) : null
  } catch {
    return null
  }
}

function writeCookie(name, value) {
  const encoded = encodeURIComponent(JSON.stringify(value))
  const secure = location.protocol === 'https:' ? '; Secure' : ''
  document.cookie = `${name}=${encoded}; Path=/; Max-Age=${maxAge}; SameSite=Lax${secure}`
  return document.cookie.split(';').some(cookie => cookie.trim() === `${name}=${encoded}`)
}

export function readDevicePreferences() {
  return readCookie(preferenceCookie)
}

export function saveDevicePreferences(preferences) {
  return writeCookie(preferenceCookie, preferences)
}

function recentPositions() {
  const saved = readCookie(positionCookie)
  return Array.isArray(saved)
    ? saved.filter(item => item && Number.isInteger(item.bookId)).slice(0, recentLimit)
    : []
}

export function readRecentPosition(bookId, bookKey) {
  return recentPositions().find(item => item.bookId === bookId && item.bookKey === bookKey)
}

export function saveRecentPosition(bookId, bookKey, position) {
  const {clip, second, voice, updated} = position
  const recent = recentPositions().filter(item => item.bookId !== bookId)
  recent.unshift({bookId, bookKey, clip, second: Math.round(second * 100) / 100, voice, updated})
  writeCookie(positionCookie, recent.slice(0, recentLimit))
}
