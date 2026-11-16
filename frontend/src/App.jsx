import BookForm from './BookForm'
import { useEffect, useRef, useState } from 'react'

const API_URL = import.meta.env.VITE_API_URL ?? 'http://localhost:8000'
const RESULT_LIMIT = 30
// Límites de resguardo mientras se carga /year-range (o si falla)
const FALLBACK_YEAR_BOUNDS = { min: 1500, max: new Date().getFullYear() }
// Cantidad de géneros visibles (ordenados por cantidad de libros)
const VISIBLE_GENRES = 10
// Sinopsis más largas se recortan
const LONG_TEXT_CHARS = 320
// Espera antes de volver a buscar al cambiar un filtro
const FILTER_DEBOUNCE_MS = 250

function clampYear(value, lo, hi) {
  if (value === '') return ''
  return String(Math.min(hi, Math.max(lo, Math.round(Number(value)))))
}

function BookDetails({ metadata }) {
  const details = [
    metadata.authors?.join(', '),
    metadata.year,
    metadata.rating && <span className="rating">★ {metadata.rating.toFixed(1)}</span>,
    metadata.rating_count && `${metadata.rating_count.toLocaleString('en-US')} reviews`,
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

function Synopsis({ text }) {
  const [expanded, setExpanded] = useState(false)
  if (!text) return null
  const isLong = text.length > LONG_TEXT_CHARS
  return (
    <>
      <p className={isLong && !expanded ? 'text clamped' : 'text'}>{text}</p>
      {isLong && (
        <button type="button" className="link-button" onClick={() => setExpanded((v) => !v)}>
          {expanded ? 'Show less' : 'Show more'}
        </button>
      )}
    </>
  )
}

export default function App() {
  const [showBookForm, setShowBookForm] = useState(false)
  const [filterVersion, setFilterVersion] = useState(0)
  const [query, setQuery] = useState('')
  const [submittedQuery, setSubmittedQuery] = useState('')
  const [results, setResults] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)

  const [allGenres, setAllGenres] = useState([])
  const [showAllGenres, setShowAllGenres] = useState(false)
  const [yearBounds, setYearBounds] = useState(FALLBACK_YEAR_BOUNDS)
  const [selectedGenres, setSelectedGenres] = useState([])
  const [minYear, setMinYear] = useState('')
  const [maxYear, setMaxYear] = useState('')
  const [appliedYears, setAppliedYears] = useState({ min: '', max: '' })
  const [minRating, setMinRating] = useState('0')

  const requestId = useRef(0)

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

  async function runSearch(q) {
    const body = { query: q, limit: RESULT_LIMIT }
    if (selectedGenres.length > 0) body.genres = selectedGenres
    if (appliedYears.min) body.min_year = Number(appliedYears.min)
    if (appliedYears.max) body.max_year = Number(appliedYears.max)
    if (Number(minRating) > 0) body.min_rating = Number(minRating)

    const id = ++requestId.current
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
      if (id === requestId.current) setResults(data.results)
    } catch (err) {
      if (id === requestId.current) {
        setError(`Search failed: ${err.message}`)
        setResults(null)
      }
    } finally {
      if (id === requestId.current) setLoading(false)
    }
  }

  // Al cambiar un filtro, buscar automaticamente si ya hubo una búsqueda
  useEffect(() => {
    if (!submittedQuery) return
    const timer = setTimeout(() => runSearch(submittedQuery), FILTER_DEBOUNCE_MS)
    return () => clearTimeout(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedGenres, appliedYears, minRating])

  function handleSubmit(e) {
    e.preventDefault()
    const q = query.trim()
    if (!q) return
    setSubmittedQuery(q)
    runSearch(q)
  }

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
    if (lo !== appliedYears.min || hi !== appliedYears.max) setAppliedYears({ min: lo, max: hi })
  }

  const hasFilters =
    selectedGenres.length > 0 || appliedYears.min !== '' || appliedYears.max !== '' || Number(minRating) > 0

  function clearFilters() {
    setSelectedGenres([])
    setMinYear('')
    setMaxYear('')
    setAppliedYears({ min: '', max: '' })
    setMinRating('0')
  }

  const visibleGenres = showAllGenres
    ? allGenres
    : allGenres.filter((g, i) => i < VISIBLE_GENRES || selectedGenres.includes(g.name))
  const hiddenGenreCount = allGenres.length - visibleGenres.length

  return (
    <main className="container">
      <header className="page-header">
        <h1>Semantic book search</h1>
        <button
          className="add-book-toggle"
          type="button"
          aria-expanded={showBookForm}
          onClick={() => setShowBookForm((v) => !v)}
        >
          {showBookForm ? 'Close' : '+ Add book'}
        </button>
      </header>

      <div hidden={!showBookForm}>
        <BookForm apiUrl={API_URL} onSaved={() => setFilterVersion((v) => v + 1)} />
      </div>

      <form className="search-bar" onSubmit={handleSubmit}>
        <input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="e.g. a wizard at a school of magic"
          autoFocus
        />
        <button type="submit" disabled={loading || !query.trim()}>
          {loading ? 'Searching…' : 'Search'}
        </button>
      </form>

      <div className="filters">
        {allGenres.length > 0 && (
          <ul className="genre-filter">
            {visibleGenres.map(({ name, count }) => (
              <li key={name}>
                <button
                  type="button"
                  className={selectedGenres.includes(name) ? 'genre-chip active' : 'genre-chip'}
                  onClick={() => toggleGenre(name)}
                  title={`${count.toLocaleString('en-US')} books`}
                >
                  {name}
                </button>
              </li>
            ))}
            {(hiddenGenreCount > 0 || showAllGenres) && (
              <li>
                <button type="button" className="link-button" onClick={() => setShowAllGenres((v) => !v)}>
                  {showAllGenres ? 'Show less' : `+${hiddenGenreCount} more`}
                </button>
              </li>
            )}
          </ul>
        )}

        <div className="range-filters">
          <div className="filter-group">
            <span className="filter-label">Year</span>
            <div className="year-range">
              <input
                type="number"
                inputMode="numeric"
                min={yearBounds.min}
                max={yearBounds.max}
                value={minYear}
                onChange={(e) => setMinYear(e.target.value)}
                onBlur={commitYearRange}
                onKeyDown={(e) => e.key === 'Enter' && commitYearRange()}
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
                onKeyDown={(e) => e.key === 'Enter' && commitYearRange()}
                placeholder={String(yearBounds.max)}
              />
            </div>
          </div>

          <div className="filter-group">
            <span className="filter-label">Minimum rating</span>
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
                {Number(minRating) > 0 ? `★ ${Number(minRating).toFixed(1)}+` : 'any'}
              </span>
            </div>
          </div>

          {hasFilters && (
            <button type="button" className="link-button clear-filters" onClick={clearFilters}>
              Clear filters
            </button>
          )}
        </div>
      </div>

      {error && <p className="error">{error}</p>}

      {results && results.length === 0 && <p className="empty">No results found.</p>}

      {results && results.length > 0 && (
        <ol className="results">
          {results.map((r) => (
            <li key={r.id} className="result">
              {r.metadata.cover_url && (
                <img className="cover" src={r.metadata.cover_url} alt="" loading="lazy" />
              )}
              <div className="result-body">
                <div className="result-header">
                  <h2>{r.metadata.title ?? `Document ${r.id}`}</h2>
                  <span className="score" title="Cosine similarity">
                    {r.score.toFixed(3)}
                  </span>
                </div>
                <BookDetails metadata={r.metadata} />
                {r.metadata.genres?.length > 0 && (
                  <ul className="genres">
                    {r.metadata.genres.map((g) => <li key={g}>{g}</li>)}
                  </ul>
                )}
                <Synopsis text={r.text} />
              </div>
            </li>
          ))}
        </ol>
      )}
    </main>
  )
}
