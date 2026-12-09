const mode = document.querySelector('#host-mode')
const httpsFields = document.querySelector('#https-fields')
if (mode && httpsFields) {
  mode.addEventListener('change', () => {
    httpsFields.hidden = mode.value !== 'public'
  })
}
