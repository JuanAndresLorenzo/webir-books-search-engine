import { useState } from 'react'

const API_URL = import.meta.env.VITE_API_URL ?? 'http://localhost:8000'
const RESULT_LIMIT = 10

function BookDetails({ metadata }) {
  const details = [
    metadata.authors?.join(', '),
    metadata.year,
    metadata.rating_count && `${metadata.rating_count.toLocaleString('es-UY')} reseñas`,
  ].filter(Boolean)
  return details.length > 0 && <p className="author">{details.join(' · ')}</p>
}

export default function App() {
  const [query, setQuery] = useState('')
  const [results, setResults] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)

  async function handleSubmit(e) {
    e.preventDefault()
    if (!query.trim()) return

    setLoading(true)
    setError(null)
    try {
      const res = await fetch(`${API_URL}/search`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query, limit: RESULT_LIMIT }),
      })
      if (!res.ok) throw new Error(`Error ${res.status}`)
      const data = await res.json()
      setResults(data.results)
    } catch (err) {
      setError(`No se pudo realizar la búsqueda: ${err.message}`)
      setResults(null)
    } finally {
      setLoading(false)
    }
  }

  return (
    <main className="container">
      <h1>Búsqueda semántica de libros</h1>

      <form className="search-bar" onSubmit={handleSubmit}>
        <input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Ej: a wizard at a school of magic"
          autoFocus
        />
        <button type="submit" disabled={loading || !query.trim()}>
          {loading ? 'Buscando…' : 'Buscar'}
        </button>
      </form>

      {error && <p className="error">{error}</p>}

      {results && results.length === 0 && <p className="empty">No se encontraron resultados.</p>}

      {results && results.length > 0 && (
        <ol className="results">
          {results.map((r) => (
            <li key={r.id} className="result">
              {r.metadata.cover_url && (
                <img className="cover" src={r.metadata.cover_url} alt="" loading="lazy" />
              )}
              <div className="result-body">
                <div className="result-header">
                  <h2>{r.metadata.title ?? `Documento ${r.id}`}</h2>
                  <span className="score" title="Similitud coseno">
                    {r.score.toFixed(3)}
                  </span>
                </div>
                <BookDetails metadata={r.metadata} />
                {r.metadata.genres?.length > 0 && (
                  <ul className="genres">
                    {r.metadata.genres.map((g) => <li key={g}>{g}</li>)}
                  </ul>
                )}
                <p className="text">{r.text}</p>
              </div>
            </li>
          ))}
        </ol>
      )}
    </main>
  )
}
