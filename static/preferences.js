import {readDevicePreferences, saveDevicePreferences} from './device.js'

const storageKey = 'epub-reader-preferences'
const accents = new Set(['green', 'blue', 'violet', 'amber'])

export function readPreferences() {
  try {
    let saved = readDevicePreferences()
    if (!saved) {
      saved = JSON.parse(localStorage.getItem(storageKey))
      if (saved) saveDevicePreferences(saved)
    }
    saved = saved || {}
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
window.addEventListener('focus', applyAccent)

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
  document.querySelector('#export-batch-voice').addEventListener('click', () => {
    const settings = new Blob([JSON.stringify({voice: voice.value})], {type: 'application/json'})
    const url = URL.createObjectURL(settings)
    const download = document.createElement('a')
    download.href = url
    download.download = 'epub-reader-batch.json'
    download.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  })
  form.addEventListener('submit', event => {
    event.preventDefault()
    try {
      const preferences = {voice: voice.value, accent: form.elements.accent.value}
      if (!saveDevicePreferences(preferences)) {
        status.textContent = 'Enable cookies for this site to save your preferences.'
        return
      }
      applyAccent()
      dialog.close()
    } catch {
      status.textContent = 'This browser could not save your preferences.'
    }
  })
}
