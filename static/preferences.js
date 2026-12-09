const storageKey = 'epub-reader-preferences'
const accents = new Set(['green', 'blue', 'violet', 'amber'])

export function readPreferences() {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey)) || {}
    return {
      voice: typeof saved.voice === 'string' ? saved.voice : '',
      accent: accents.has(saved.accent) ? saved.accent : 'green',
    }
  } catch {
    return {voice: '', accent: 'green'}
  }
}

function applyAccent() {
  document.documentElement.dataset.accent = readPreferences().accent
}

applyAccent()
window.addEventListener('storage', event => {
  if (event.key === storageKey || event.key === null) applyAccent()
})

const dialog = document.querySelector('#preferences')
if (dialog) {
  const form = document.querySelector('#preferences-form')
  const voice = document.querySelector('#default-voice')
  const status = document.querySelector('#preferences-status')

  document.querySelector('#preferences-open').addEventListener('click', () => {
    form.reset()
    const saved = readPreferences()
    if (Array.from(voice.options).some(option => option.value === saved.voice)) voice.value = saved.voice
    form.elements.accent.value = saved.accent
    status.textContent = ''
    dialog.showModal()
  })

  document.querySelector('#preferences-cancel').addEventListener('click', () => dialog.close())
  form.addEventListener('submit', event => {
    event.preventDefault()
    try {
      localStorage.setItem(storageKey, JSON.stringify({voice: voice.value, accent: form.elements.accent.value}))
      applyAccent()
      dialog.close()
    } catch {
      status.textContent = 'This browser could not save your preferences.'
    }
  })
}
