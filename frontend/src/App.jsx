import BookForm from './BookForm'
import { useEffect, useState } from 'react'

const API_URL = import.meta.env.VITE_API_URL ?? 'http://localhost:8000'
const RESULT_LIMIT = 30
// Límites de resguardo mientras se carga /year-range (o si falla)
const FALLBACK_YEAR_BOUNDS = { min: 1500, max: new Date().getFullYear() }

function clampYear(value, lo, hi) {
  if (value === '') return ''
  return String(Math.min(hi, Math.max(lo, Math.round(Number(value)))))
}

function BookDetails({ metadata }) {
  const details = [
    metadata.authors?.join(', '),
    metadata.year,
    metadata.rating && <span className="rating">★ {metadata.rating.toFixed(1)}</span>,
    metadata.rating_count && `${metadata.rating_count.toLocaleString('es-UY')} reseñas`,
  ].filter(Boolean)
  if (details.length === 0) return null
  return (
    <p className="author">
      {details.map((item, i) => (
        <span key={i}>
          {i > 0 && ' · '}
          {item}
        </span>
      ))}
    </p>
  )
}

export default function App() {
  const [showBookForm, setShowBookForm] = useState(false)
  const [filterVersion, setFilterVersion] = useState(0)
  const [query, setQuery] = useState('')
  const [results, setResults] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)

  const [allGenres, setAllGenres] = useState([])
  const [yearBounds, setYearBounds] = useState(FALLBACK_YEAR_BOUNDS)
  const [selectedGenres, setSelectedGenres] = useState([])
  const [minYear, setMinYear] = useState('')
  const [maxYear, setMaxYear] = useState('')
  const [minRating, setMinRating] = useState('0')

  useEffect(() => {
    fetch(`${API_URL}/genres`)
      .then((res) => (res.ok ? res.json() : Promise.reject(new Error(`Error ${res.status}`))))
      .then((data) => setAllGenres(data.genres))
      .catch(() => setAllGenres([]))

    fetch(`${API_URL}/year-range`)
      .then((res) => (res.ok ? res.json() : Promise.reject(new Error(`Error ${res.status}`))))
      .then((data) => {
        if (data.min_year && data.max_year) setYearBounds({ min: data.min_year, max: data.max_year })
      })
      .catch(() => {})
  }, [filterVersion])

  function toggleGenre(name) {
    setSelectedGenres((prev) =>
      prev.includes(name) ? prev.filter((g) => g !== name) : [...prev, name]
    )
  }

  function commitYearRange() {
    let lo = clampYear(minYear, yearBounds.min, yearBounds.max)
    let hi = clampYear(maxYear, yearBounds.min, yearBounds.max)
    if (lo !== '' && hi !== '' && Number(lo) > Number(hi)) {
      ;[lo, hi] = [hi, lo]
    }
    setMinYear(lo)
    setMaxYear(hi)
  }

  async function handleSubmit(e) {
    e.preventDefault()
    if (!query.trim()) return

    const body = { query, limit: RESULT_LIMIT }
    if (selectedGenres.length > 0) body.genres = selectedGenres
    if (minYear) body.min_year = Number(minYear)
    if (maxYear) body.max_year = Number(maxYear)
    if (Number(minRating) > 0) body.min_rating = Number(minRating)

    setLoading(true)
    setError(null)
    try {
      const res = await fetch(`${API_URL}/search`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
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

      <button className="add-book-toggle" type="button" aria-expanded={showBookForm} onClick={() => setShowBookForm(v => !v)}>{showBookForm ? 'Cerrar formulario' : 'Agregar libro'}</button>
      <div hidden={!showBookForm}><BookForm apiUrl={API_URL} onSaved={() => setFilterVersion(v => v + 1)} /></div>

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

      <div className="filters">
        {allGenres.length > 0 && (
          <ul className="genre-filter">
            {allGenres.map(({ name, count }) => (
              <li key={name}>
                <button
                  type="button"
                  className={selectedGenres.includes(name) ? 'genre-chip active' : 'genre-chip'}
                  onClick={() => toggleGenre(name)}
                  title={`${count.toLocaleString('es-UY')} libros`}
                >
                  {name}
                </button>
              </li>
            ))}
          </ul>
        )}

        <div className="range-filters">
          <div className="filter-group">
            <span className="filter-label">Año</span>
            <div className="year-range">
              <input
                type="number"
                inputMode="numeric"
                min={yearBounds.min}
                max={yearBounds.max}
                value={minYear}
                onChange={(e) => setMinYear(e.target.value)}
                onBlur={commitYearRange}
                placeholder={String(yearBounds.min)}
              />
              <span className="year-dash">–</span>
              <input
                type="number"
                inputMode="numeric"
                min={yearBounds.min}
                max={yearBounds.max}
                value={maxYear}
                onChange={(e) => setMaxYear(e.target.value)}
                onBlur={commitYearRange}
                placeholder={String(yearBounds.max)}
              />
            </div>
          </div>

          <div className="filter-group">
            <span className="filter-label">Rating mínimo</span>
            <div className="rating-range">
              <input
                type="range"
                min="0"
                max="5"
                step="0.5"
                value={minRating}
                onChange={(e) => setMinRating(e.target.value)}
              />
              <span className="rating-value">
                {Number(minRating) > 0 ? `★ ${Number(minRating).toFixed(1)}+` : 'cualquiera'}
              </span>
            </div>
          </div>
        </div>
      </div>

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

