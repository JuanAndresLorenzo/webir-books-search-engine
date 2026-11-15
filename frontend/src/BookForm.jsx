import { useState } from 'react'

const empty = { title: '', description: '', authors: '', genres: '', year: '', rating: '', rating_count: '', cover_url: '' }
export default function BookForm({ apiUrl, onSaved }) {
  const [values, setValues] = useState(empty)
  const [id, setId] = useState(() => `manual:${crypto.randomUUID()}`)
  const [saving, setSaving] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  async function submit(event) {
    event.preventDefault()
    if (saving) return
    if (!values.title.trim() || !values.description.trim()) {
      setError('El título y la sinopsis son obligatorios.')
      return
    }
    const metadata = { title: values.title.trim() }
    for (const key of ['authors', 'genres']) {
      const list = [...new Set(values[key].split(',').map(v => v.trim()).filter(Boolean))]
      if (list.length) metadata[key] = list
    }
    for (const key of ['year', 'rating', 'rating_count']) {
      if (values[key] !== '') metadata[key] = Number(values[key])
    }
    if (values.cover_url.trim()) {
      try {
        const url = new URL(values.cover_url.trim())
        if (!['http:', 'https:'].includes(url.protocol)) throw new Error()
        metadata.cover_url = url.href
      } catch {
        setError('La portada debe ser una URL HTTP o HTTPS válida.')
        return
      }
    }
    setSaving(true)
    setError('')
    setMessage('')
    try {
      const response = await fetch(`${apiUrl}/index`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id, text: values.description.trim(), metadata }),
      })
      if (!response.ok) throw new Error(`Error ${response.status}`)
      setValues(empty)
      setId(`manual:${crypto.randomUUID()}`)
      setMessage('Libro guardado correctamente.')
      onSaved()
    } catch (err) {
      setError(`No se pudo guardar el libro: ${err.message}. Podés reintentar sin perder los datos.`)
    } finally { setSaving(false) }
  }
  const fields = [
    ['title', 'Título', 'text'], ['authors', 'Autores (separados por comas)', 'text'],
    ['genres', 'Géneros (separados por comas)', 'text'], ['year', 'Año', 'number'],
    ['rating', 'Rating', 'number'], ['rating_count', 'Cantidad de reseñas', 'number'],
    ['cover_url', 'URL de portada', 'url'],
  ]
  return <form className="book-form" onSubmit={submit}>
    <h2>Agregar libro</h2>
    <fieldset disabled={saving}>
      {fields.map(([key, label, type]) => <label key={key}>{label}{key === 'title' && ' *'}
        <input type={type} value={values[key]} required={key === 'title'}
          min={key === 'year' ? 1000 : type === 'number' ? 0 : undefined}
          max={key === 'year' ? new Date().getFullYear() : key === 'rating' ? 5 : undefined}
          step={key === 'rating' ? 'any' : type === 'number' ? 1 : undefined}
          onChange={e => setValues(v => ({ ...v, [key]: e.target.value }))} />
      </label>)}
      <label>Sinopsis *<textarea required rows={6} value={values.description}
        onChange={e => setValues(v => ({ ...v, description: e.target.value }))} /></label>
      <button type="submit">{saving ? 'Guardando…' : 'Guardar libro'}</button>
    </fieldset>
    {error && <p className="error" role="alert">{error}</p>}
    {message && <p role="status">{message}</p>}
  </form>
}
